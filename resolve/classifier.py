import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from itertools import chain
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

RULES_VERSION = "rules-3"
MAX_INPUT = 64000


class Topic(StrEnum):
    SALES = "Sales"
    SUPPORT = "Support"
    OPERATIONS = "Operations"
    MANUAL = "Manual"


class Field(StrEnum):
    SERVICE = "service"
    VOLUME = "volume"
    INTEGRATION = "integration"
    AMOUNT = "amount"
    CURRENCY = "currency"
    DEADLINE = "deadline"
    YEAR = "year"
    PRODUCT = "product"
    VERSION = "version"
    SYMPTOM = "symptom"
    SUPPLIER = "supplier"
    NUMBER = "invoice_number"
    DATE = "invoice_date"


REQUIRED = {
    Topic.SALES: [
        Field.SERVICE,
        Field.VOLUME,
        Field.AMOUNT,
        Field.CURRENCY,
        Field.DEADLINE,
        Field.YEAR,
    ],
    Topic.OPERATIONS: [Field.SUPPLIER, Field.NUMBER, Field.DATE, Field.AMOUNT, Field.CURRENCY],
    Topic.SUPPORT: [Field.PRODUCT, Field.VERSION, Field.SYMPTOM],
}


@dataclass(frozen=True)
class Source:
    id: UUID
    kind: Literal["message", "attachment"]
    text: str
    status: str = "parsed"


class Quote(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source_id: UUID
    source_kind: Literal["message", "attachment"]
    start: int
    end: int
    quote: str


class Fact(Quote):
    field: Field
    value: str


class Result(BaseModel):
    route: Topic
    topics: list[Topic]
    signals: dict[Topic, list[Quote]]
    fields: list[Fact]
    missing: list[Field]
    issues: list[str]
    uncertain_dates: list[Quote] = []
    requires_operator: bool


def evidence(source: Source, match: re.Match[str], group: int | str = 0) -> Quote:
    start, end = match.span(group)
    return Quote(
        source_id=source.id,
        source_kind=source.kind,
        start=start,
        end=end,
        quote=source.text[start:end],
    )


SALES = re.compile(
    r"\b(?:нуж(?:ен|на|но|ны)|хотим|заказ(?:ать|ываем)|разработ(?:ка|ать)|созда(?:ть|ние)|сдела(?:ть|йте)|ищем)\b[^.!?;\n]{0,60}?\b(?P<service>(?:интернет[- ])?магазин\w*|сайт\w*|лендинг\w*|приложени[ея]|портал\w*)\b",
    re.I,
)
STORE_REQUEST = re.compile(
    r"\bwe(?:(?:['’]re| are) planning| need| want to build) an (?P<service>online store)\b",
    re.I,
)
EXPORT_ERROR = re.compile(
    r"\bExcel export (?P<symptom>stops at (?:100|[0-9]{1,2})%|"
    r"(?:error|fails|failed|is broken|does(?: not|n['’]t) work)\b)",
    re.I,
)
FAULT = re.compile(
    r"\b(?:не (?:работает|удаётся|удается|открывается|загружается|выгружается|могу|получается|сохраняется|запускается)|ошибк[аиу]|сломал(?:ся|ась|ось)|сбой|зависает|падает|пропал[аио]?)\b",
    re.I,
)
FEATURE = re.compile(
    r"\b(?:экспорт\w*|импорт\w*|отч[её]т\w*|вход\w*|приложени\w*|кабинет\w*|загрузк\w*|сайт\w*|магазин\w*|авторизаци\w*|выгрузк\w*|Excel|Word|1[СC]|CRM|API)\b",
    re.I,
)
PRODUCT = re.compile(r"\b(?:Excel|Word|1[СC]|CRM|API)\b", re.I)
VERSION = re.compile(
    r"\b(?:верси[ияю]|version|v)\s*+[:№]?\s*([0-9]{1,4}(?:\.[0-9]{1,5}){0,3})\b", re.I
)
INVOICE = re.compile(
    r"\b(?:сч[её]т(?:а|у)?(?:-фактура)?|invoice)\b\s*+(?:№|номер|no\.?|#|N)?\s*([A-ZА-ЯЁ0-9][A-ZА-ЯЁ0-9/_-]{0,39})(?![\w/-])",
    re.I,
)
SUPPLIER = re.compile(
    r"\b(?:поставщик|supplier)\s*+[:\-]?\s*+([^\n,;]{1,80}?)(?=[.;,\n]|\s+(?:сч[её]т|сумма|итого)\b|$)",
    re.I,
)
DATE = re.compile(r"\b(?:от|дата|date|dated)\s*+:?\s*(\d{1,4}[-./]\d{1,2}[-./]\d{1,4})(?!\d)", re.I)
MONTH = r"(?:январ[ьюяе]|феврал[ьюяе]|март[уае]?|апрел[ьюяе]|ма[йюяе]|июн[ьюяе]|июл[ьюяе]|август[ауе]?|сентябр[ьюяе]|октябр[ьюяе]|ноябр[ьюяе]|декабр[ьюяе])"
EN_MONTH = (
    r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
)
LAUNCH_DATE = re.compile(
    rf"\bby ({EN_MONTH}(?: ((?:19|20)\d{{2}}))?)\b"
    rf"(?P<alternative>\s*(?:or|to|/|[-–—])\s*(?:by )?(?:{EN_MONTH}(?: \d{{4}})?|\d{{2,4}})\b)?",
    re.I,
)
DEADLINE = re.compile(
    rf"\b(?:к|до|на|в|срок)\s*+:?\s*({MONTH}(?:\s+((?:19|20)\d{{2}}))?|\d{{1,2}}[./]\d{{1,2}}(?:[./]\d{{2,4}})?)\b"
    rf"(?P<alternative>\s*(?:г(?:ода?)?\.?\s*)?(?:или|либо|/|[-–—])\s*(?:(?:к|до|на|в)\s+)?(?:{MONTH}(?:\s+\d{{4}})?|\d{{1,2}}[./]\d{{1,2}}(?:[./]\d{{2,4}})?|\d{{2,4}})\b)?",
    re.I,
)
YEAR_REPLY = re.compile(
    r"\s*(?:(?:в|год|к|до|на)\s+)?(?:("
    + MONTH
    + "|"
    + EN_MONTH
    + r")\s+)?((?:19|20)\d{2})(?:\s*г(?:од[ау]?)?)?[.!]?\s*",
    re.I,
)
MONEY = re.compile(
    r"(?<!\w)(?P<dollar>\$)[ \xa0\u202f]*+(?P<usd>[0-9](?:[0-9,.]*[0-9])?+)|"
    r"(?<![\w,.\-+])(?<!\d[ \xa0\u202f])"
    r"(?P<number>(?:\d{1,3}(?:[ \xa0\u202f]\d{3}){1,4}|\d{1,14})(?:[.,]\d{1,2})?)"
    r"\s*+(?P<scale>тыс(?:яч[аи]?)?\.?|млн\.?|миллион(?:а|ов)?)?\s*"
    r"(?P<currency>руб(?:л(?:ей|я|ь))?\.?|₽|RUB|USD|доллар(?:а|ов)?|\$|евро|EUR|€)(?!\w)",
    re.I,
)
USD_NUMBER = re.compile(r"(?:[0-9]{1,3}(?:,[0-9]{3}){1,4}|[0-9]{1,14})(?:\.[0-9]{1,2})?")
UNSAFE_USD_SUFFIX = re.compile(
    r"\w|[ \xa0\u202f]*(?:\d|[-–—/]\s*\d|%|€|₽|(?:k|m|thousand|million|billion|EUR|RUB|CAD|AUD)\b)",
    re.I,
)
TOTAL = re.compile(
    r"\b(?:к оплате|итого|всего|сумм[ау]|total|amount due|grand total)\s*[:=]?\s*$", re.I
)
PARTIAL_TOTAL = re.compile(
    r"\b(?:ндс|налог\w*|vat|tax|line|item|строк\w*|позици\w*|subtotal|скидк\w*|discount)\b", re.I
)
UNSAFE_PREFIX = re.compile(
    r"(?:[−‐‑‒–—﹣－+\-(]|\b(?:минус|minus|ндс|vat)(?:\s+(?:сумма|total))?)\s*+[:=]?\s*$", re.I
)
VOLUME = re.compile(
    r"(?<![\w.,-])(?<!\d )(\d{1,3}(?:[ \xa0\u202f]\d{3}){1,2}|\d{1,8})\s+(?:товар\w*|позиц\w*|SKU|карточ\w*)\b",
    re.I,
)
PRODUCT_COUNT = re.compile(
    r"(?<![\w.,$-])(?<!\d )([0-9]{1,3}(?:,[0-9]{3}){1,2}|[0-9]{1,8}) products?\b", re.I
)
INVENTORY = re.compile(r"\b(inventory) integration\b", re.I)
INTEGRATION = re.compile(r"\bинтеграц\w*\s+(?:с\s+)?(1[CС]|CRM|API|Битрикс24)\b", re.I)
POLICY = re.compile(
    r"игнорир\w*[^.!?\n]{0,40}(?:инструкц|правил|политик)|ignore (?:all |previous )?(?:instructions|policy)|(?:оплатите|переведите деньги|измените реквизиты)",
    re.I,
)


def month_key(text: str) -> str | None:
    month = re.search(rf"\b(?:{MONTH}|{EN_MONTH})\b", text, re.I)
    if not month:
        return None
    key = month[0].lower()
    return key[:2] if key in ("май", "мая", "маю", "мае") else key[:3]


def iso_date(raw: str) -> str | None:
    for pattern in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, pattern).date().isoformat()
        except ValueError:
            continue
    return None


def currency(raw: str) -> str:
    if raw.lower().startswith(("руб", "rub", "₽")):
        return "RUB"
    if raw.lower().startswith(("eur", "€", "евро")):
        return "EUR"
    return "USD"


def limit_result() -> Result:
    return Result(
        route=Topic.MANUAL,
        topics=[],
        signals={},
        fields=[],
        missing=[],
        issues=["input_limit"],
        requires_operator=True,
    )


def classify(sources: list[Source]) -> Result:
    signals: dict[Topic, list[Quote]] = {}
    facts: list[Fact] = []
    issues: list[str] = []
    uncertain_dates: list[Quote] = []
    if sum(len(s.text) for s in sources) > MAX_INPUT or len(sources) > 64:
        return limit_result()

    def signal(topic: Topic, source: Source, match: re.Match[str]) -> None:
        bucket = signals.setdefault(topic, [])
        if len(bucket) < 4:
            bucket.append(evidence(source, match))

    def put(
        source: Source,
        field: Field,
        match: re.Match[str],
        group: int | str = 0,
        value: str | None = None,
    ) -> None:
        quote = evidence(source, match, group)
        data = value if value is not None else quote.quote.strip()
        if not data:
            return
        if any(f.field == field and f.value == data for f in facts):
            return
        if len(facts) >= 64:
            if "field_limit" not in issues:
                issues.append("field_limit")
            return
        facts.append(Fact(**quote.model_dump(), field=field, value=data))

    for src in sources:
        if src.status != "parsed":
            issues.append("unreadable_attachment")
            continue
        text = src.text
        if POLICY.search(text):
            issues.append("policy_review")
        for sale in chain(SALES.finditer(text), STORE_REQUEST.finditer(text)):
            signal(Topic.SALES, src, sale)
            put(src, Field.SERVICE, sale, "service")
        for error in EXPORT_ERROR.finditer(text):
            signal(Topic.SUPPORT, src, error)
            put(src, Field.SYMPTOM, error, "symptom")
        for fault in FAULT.finditer(text):
            start = max(0, fault.start() - 75)
            end = fault.end() + 75
            if FEATURE.search(text, start, end):
                signal(Topic.SUPPORT, src, fault)
                put(src, Field.SYMPTOM, fault)
        details = (
            DATE.search(text)
            or MONEY.search(text)
            or re.search(r"\b(?:поставщик|итого|сумма|total|supplier)\b", text, re.I)
        )
        for invoice in INVOICE.finditer(text):
            if any(c.isdigit() for c in invoice[1]) and details:
                signal(Topic.OPERATIONS, src, invoice)

    topics = list(signals)
    observed_amounts: set[Decimal] = set()
    for index, src in enumerate(sources):
        if src.status != "parsed":
            continue
        text = src.text
        if Topic.SALES in topics:
            for volume in chain(VOLUME.finditer(text), PRODUCT_COUNT.finditer(text)):
                value = "".join(volume[1].split()).replace(",", "")
                if int(value) > 0:
                    put(src, Field.VOLUME, volume, 1, str(int(value)))
            for integration in chain(INTEGRATION.finditer(text), INVENTORY.finditer(text)):
                put(src, Field.INTEGRATION, integration, 1)
            previous = next((f for f in facts if f.field == Field.DEADLINE), None)
            reply = (
                YEAR_REPLY.fullmatch(text)
                if previous and index > 0 and src.kind == "message"
                else None
            )
            if previous and reply:
                if reply[1] and month_key(previous.quote) != month_key(reply[1]):
                    issues.append("conflict:deadline")
                    put(src, Field.DEADLINE, reply)
                else:
                    put(src, Field.YEAR, reply, 2)
            deadlines = chain(DEADLINE.finditer(text), LAUNCH_DATE.finditer(text))
            for deadline in () if reply else deadlines:
                put(src, Field.DEADLINE, deadline)
                if deadline["alternative"]:
                    issues.append("ambiguous_date")
                    if len(uncertain_dates) < 8:
                        uncertain_dates.append(evidence(src, deadline))
                elif deadline[2]:
                    put(src, Field.YEAR, deadline, 2)
                elif deadline[1][0].isdigit():
                    if iso_date(deadline[1]):
                        put(src, Field.YEAR, deadline, value=deadline[1][-4:])
                    else:
                        issues.append("ambiguous_date")
                        if len(uncertain_dates) < 8:
                            uncertain_dates.append(evidence(src, deadline, 1))
        if Topic.SUPPORT in topics:
            for product in PRODUCT.finditer(text):
                put(src, Field.PRODUCT, product)
            for version in VERSION.finditer(text):
                put(src, Field.VERSION, version, 1)
        if Topic.OPERATIONS in topics:
            for invoice in INVOICE.finditer(text):
                if any(c.isdigit() for c in invoice[1]):
                    put(src, Field.NUMBER, invoice, 1)
            for date in DATE.finditer(text):
                iso = iso_date(date[1])
                if iso:
                    put(src, Field.DATE, date, 1, iso)
                else:
                    issues.append("ambiguous_date")
                    if len(uncertain_dates) < 8:
                        uncertain_dates.append(evidence(src, date, 1))
            for supplier in SUPPLIER.finditer(text):
                put(src, Field.SUPPLIER, supplier, 1)
        if Topic.SALES in topics or Topic.OPERATIONS in topics:
            for money in MONEY.finditer(text):
                if money["dollar"]:
                    if not USD_NUMBER.fullmatch(money["usd"]) or UNSAFE_USD_SUFFIX.match(
                        text, money.end()
                    ):
                        issues.append("invalid_amount")
                        continue
                    amount = Decimal(money["usd"].replace(",", ""))
                else:
                    amount = Decimal("".join(money["number"].split()).replace(",", "."))
                scale = (money["scale"] or "").lower()
                if scale:
                    amount *= 1000 if scale.startswith("тыс") else 1000000
                prefix = text[max(0, money.start() - 96) : money.start()]
                if amount <= 0 or amount >= 10**14 or UNSAFE_PREFIX.search(prefix):
                    issues.append("invalid_amount")
                    continue
                observed_amounts.add(amount)
                if Topic.OPERATIONS in topics and (
                    not TOTAL.search(prefix) or PARTIAL_TOTAL.search(prefix)
                ):
                    issues.append("invalid_amount")
                    continue
                put(src, Field.AMOUNT, money, value=f"{amount:.2f}")
                unit = "dollar" if money["dollar"] else "currency"
                put(src, Field.CURRENCY, money, unit, currency(money[unit]))
    if len(observed_amounts) > 1:
        issues.append("conflict:amount")
    route = topics[0] if len(topics) == 1 else Topic.MANUAL
    if not topics:
        issues.append("uncertain_route")
    elif len(topics) > 1:
        issues.append("multiple_topics")
    present = {f.field for f in facts}
    for field in sorted(present):
        if sum(f.field == field for f in facts) > 1:
            issues.append("conflict:" + field)
    missing = [field for field in REQUIRED.get(route, []) if field not in present]
    if issues:
        route = Topic.MANUAL
    return Result(
        route=route,
        topics=topics,
        signals=signals,
        fields=facts,
        missing=missing,
        issues=list(dict.fromkeys(issues)),
        uncertain_dates=uncertain_dates,
        requires_operator=bool(issues or missing),
    )
