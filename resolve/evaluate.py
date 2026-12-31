from uuid import uuid4

from resolve.classifier import Source, Topic, classify

DEV = {
    Topic.SALES: [
        "Создать сайт для кондитерской",
        "Нужен портал для школы",
        "Хотим приложение к июню",
        "Сколько стоит лендинг?",
    ],
    Topic.SUPPORT: [
        "CRM зависает при входе",
        "Ошибка авторизации в API",
        "Не открывается отчёт в Word",
        "Excel закрылся сам",
    ],
    Topic.OPERATIONS: [
        "Счёт 103 от 03.02.2026",
        "Invoice #88 total 18 EUR",
        "Счет № Д-75 на сумму 1400 ₽",
        "Поставщик Север, счёт 54",
    ],
    Topic.MANUAL: [
        "Excel",
        "Нужен сайт. Не работает вход в CRM",
        "Счёт 7 от 05/06/2026",
        "Что нового?",
    ],
}


def matrix() -> dict[Topic, dict[Topic, int]]:
    rows = {label: dict.fromkeys(Topic, 0) for label in Topic}
    for actual, texts in DEV.items():
        for text in texts:
            predicted = classify([Source(uuid4(), "message", text)]).route
            rows[actual][predicted] += 1
    return rows


if __name__ == "__main__":
    print("dev-1 · только правила · строки — разметка, столбцы — прогноз")
    print("".ljust(13), *(label.rjust(11) for label in Topic))
    for label, row in matrix().items():
        print(label.ljust(13), *(str(value).rjust(11) for value in row.values()))
