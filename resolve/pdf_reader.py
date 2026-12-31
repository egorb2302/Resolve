import json
import sys

import pypdfium2 as pdf


def read() -> None:
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024**2, 512 * 1024**2))
    data = sys.stdin.buffer.read()
    try:
        opened = pdf.PdfDocument(data)
    except pdf.PdfiumError:
        print(0)
        print(json.dumps(["", "invalid_pdf"]))
        return
    with opened as document:
        pages = len(document)
        print(pages, flush=True)
        if pages > 50:
            print(json.dumps(["", "too_many_pages"]))
            return
        text = []
        size = 0
        complete = pages > 0
        for index in range(pages):
            page = document[index]
            try:
                content = page.get_textpage()
                size += content.count_chars()
                if size > 1_000_000:
                    print(json.dumps(["", "text_limit"]))
                    return
                value = content.get_text_bounded(errors="strict")
                text.append(value)
                complete &= bool(value.strip())
            finally:
                page.close()
        print(json.dumps(["\n\n".join(text), "parsed" if complete else "no_text"]))


if __name__ == "__main__":
    read()
