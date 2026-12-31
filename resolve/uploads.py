import json
import os
import subprocess
import sys
import unicodedata
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from starlette.exceptions import HTTPException
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import Request

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 50
MAX_FILES = 3
MAX_TEXT = 20_000
MAX_WIRE = MAX_BYTES + 256 * 1024


class UnknownPageCount(HTTPException):
    def __init__(self) -> None:
        super().__init__(422, "Unable to verify PDF page count")


def normalize(value: str) -> str:
    return unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n")).strip()


@dataclass(frozen=True)
class Upload:
    filename: str
    media_type: str
    content: bytes

    @property
    def digest(self) -> str:
        return sha256(self.content).hexdigest()


@dataclass(frozen=True)
class Payload:
    text: str
    files: tuple[Upload, ...]

    def fingerprint(self) -> str:
        body = [self.text, [(file.filename, file.media_type, file.digest) for file in self.files]]
        return sha256(json.dumps(body, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class Parsed:
    pages: int
    text: str
    status: str


def parse(file: Upload) -> Parsed:
    if file.filename.lower().endswith(".txt"):
        try:
            text = file.content.decode("utf-8-sig")
        except UnicodeDecodeError:
            return Parsed(0, "", "invalid_text")
        if "\x00" in text or text.startswith("%PDF-"):
            return Parsed(0, "", "invalid_text")
        text = normalize(text)
        return Parsed(0, text, "parsed" if text else "no_text")
    if not file.filename.lower().endswith(".pdf"):
        return Parsed(0, "", "unsupported")
    if not file.content.startswith(b"%PDF-"):
        return Parsed(0, "", "invalid_pdf")
    pages = 0
    try:
        result = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).with_name("pdf_reader.py"))],
            input=file.content,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=6,
            check=True,
            env={
                k: v
                for k, v in os.environ.items()
                if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH"}
            },
        )
        header, _, output = result.stdout.partition(b"\n")
        pages = int(header)
        text, status = json.loads(output)
        if "\x00" in text:
            return Parsed(pages, "", "invalid_pdf")
        return Parsed(pages, normalize(text), status)
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
        header, newline, _ = (exc.stdout or b"").partition(b"\n")
        header = header.rstrip(b"\r")
        if not newline or not header.isdigit():
            raise UnknownPageCount() from None
        count = int(header)
        return Parsed(
            count, "", "timeout" if isinstance(exc, subprocess.TimeoutExpired) else "invalid_pdf"
        )
    except ValueError:
        if not pages:
            raise UnknownPageCount() from None
        return Parsed(pages, "", "invalid_pdf")


async def limited(request: Request) -> AsyncGenerator[bytes]:
    total = 0
    async for chunk in request.stream():
        for offset in range(0, len(chunk), 65536):
            block = chunk[offset : offset + 65536]
            total += len(block)
            if total > MAX_WIRE:
                raise HTTPException(413, "Request too large")
            yield block


def valid_text(text: str) -> bool:
    return (
        len(text) <= MAX_TEXT
        and "\x00" not in text
        and not any(0xD800 <= ord(c) <= 0xDFFF for c in text)
    )


class IntakeParser(MultiPartParser):
    finished = False

    def on_end(self) -> None:
        self.finished = True


async def multipart(request: Request) -> Payload:
    parser = IntakeParser(
        request.headers,
        limited(request),
        max_files=MAX_FILES,
        max_fields=1,
        max_part_size=MAX_TEXT * 4,
    )
    try:
        form = await parser.parse()
    except MultiPartException:
        raise HTTPException(400, "Invalid multipart data or too many files") from None
    finally:
        for name, part in parser.items:
            if name == "text" and isinstance(part, str) and valid_text(part):
                request.state.draft = part
    files = []
    total = 0
    try:
        if not parser.finished:
            raise HTTPException(400, "Incomplete multipart data")
        for field, part in form.multi_items():
            if field == "text" and isinstance(part, str):
                if not valid_text(part):
                    raise HTTPException(422, "Invalid message text")
            elif field == "files" and not isinstance(part, str):
                name = part.filename or ""
                if not name and part.size == 0:
                    continue
                if not name or len(name) > 255 or any(ord(c) < 32 for c in name):
                    raise HTTPException(422, "Invalid filename")
                content = await part.read()
                total += len(content)
                if total > MAX_BYTES:
                    raise HTTPException(413, "Files exceed 10 MiB")
                files.append(Upload(name, part.content_type or "", content))
            else:
                raise HTTPException(422, "Unexpected form field")
        return Payload(getattr(request.state, "draft", ""), tuple(files))
    finally:
        await form.close()


async def read_payload(request: Request) -> Payload:
    content_type = request.headers.get("content-type", "").split(";")[0].lower()
    if content_type == "multipart/form-data":
        return await multipart(request)
    if content_type != "application/json":
        raise HTTPException(415, "Expected JSON or multipart")
    raw = bytearray()
    async for chunk in limited(request):
        raw.extend(chunk)
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        raise HTTPException(422, "Invalid JSON") from None
    if (
        not isinstance(data, dict)
        or set(data) != {"text"}
        or not isinstance(data["text"], str)
        or not valid_text(data["text"])
    ):
        raise HTTPException(422, "Expected valid text")
    return Payload(data["text"], ())
