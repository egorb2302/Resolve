from uuid import UUID, uuid4

import sqlalchemy as sa

ARTICLES = (
    (
        "EX32",
        "Excel",
        "3.2",
        "Экспорт таблицы",
        "экспорт",
        "В меню «Файл» выберите «Старый мастер».",
        "Откройте «Данные» → «Выгрузить». Выберите XLSX и сохраните копию в доступную для записи папку.",
    ),
    (
        "EX31",
        "Excel",
        "3.1",
        "Экспорт таблицы",
        "экспорт",
        "Выберите «Быстрый экспорт».",
        "В меню «Файл» выберите «Сохранить копию» и укажите формат XLSX.",
    ),
    (
        "IM32",
        "Excel",
        "3.2",
        "Импорт таблицы",
        "импорт",
        "Запустите мастер чтения CSV.",
        "Откройте «Данные» → «Из файла». Для CSV проверьте разделитель в предпросмотре.",
    ),
    (
        "RP32",
        "Excel",
        "3.2",
        "Обновление отчёта",
        "отчёт",
        "Нажмите «Пересчитать лист».",
        "На вкладке «Отчёты» выберите период и нажмите «Обновить данные».",
    ),
    (
        "IT32",
        "Excel",
        "3.2",
        "Диагностика экспорта",
        "экспорт",
        "Проверьте старую очередь.",
        "Внутренняя памятка. Экспорт Excel после обновления проверяет дежурный инженер.",
    ),
    (
        "DR32",
        "Excel",
        "3.2",
        "Новый экспорт",
        "экспорт",
        "Испытайте пробный режим.",
        "Экспорт Excel через экспериментальный мастер ещё проходит проверку.",
    ),
    (
        "WD32",
        "Word",
        "3.2",
        "Экспорт документа",
        "экспорт",
        "Откройте меню печати.",
        "Выберите «Документ» → «Создать PDF» и проверьте предварительный просмотр.",
    ),
    (
        "WD31",
        "Word",
        "3.1",
        "Печать документа",
        "печать",
        "Нажмите «Печать сразу».",
        "Откройте «Файл» → «Печать» и проверьте выбранный принтер.",
    ),
    (
        "AC83",
        "1С",
        "8.3",
        "Отчёт за период",
        "отчёт",
        "Выберите квартал в карточке.",
        "В форме отчёта проверьте границы периода и нажмите «Сформировать».",
    ),
    (
        "AP20",
        "API",
        "2.0",
        "Авторизация приложения",
        "вход",
        "Откройте страницу интеграции.",
        "Проверьте срок действия доступа в настройках приложения. Не присылайте ключи в переписке.",
    ),
    (
        "CR32",
        "CRM",
        "3.2",
        "Вход в кабинет",
        "вход",
        "Перейдите по старой закладке.",
        "Откройте кабинет со стартовой страницы и выберите свою организацию.",
    ),
    (
        "CI32",
        "CRM",
        "3.2",
        "Импорт контактов",
        "импорт",
        "Укажите формат XLS.",
        "В разделе «Контакты» выберите «Импорт CSV» и проверьте сопоставление колонок.",
    ),
)


ENGLISH = {
    "EX32": (
        "Export a spreadsheet",
        "Choose Data > Export, select XLSX and save a copy to a writable folder.",
    ),
    "EX31": ("Export a spreadsheet", "Choose File > Save a copy and select XLSX."),
    "IM32": (
        "Import a spreadsheet",
        "Choose Data > From file and check the CSV delimiter in the preview.",
    ),
    "WD32": ("Export a document", "Choose Document > Create PDF and check the preview."),
    "CI32": ("Import contacts", "Choose Contacts > Import CSV and verify the columns."),
}


def seed(conn: sa.Connection, org: UUID, *, english: bool = False) -> None:
    articles = []
    versions = []
    chunks = []
    for code, product, release, title, keyword, old, current in ARTICLES:
        if english:
            if code not in ENGLISH:
                continue
            title, current = ENGLISH[code]
            old = "Retired instructions"
        article = uuid4()
        articles.append(dict(id=article, org=org, code=code, product=product, release=release))
        for edition, body in enumerate((old, current), 1):
            version = uuid4()
            status = "archived" if edition == 1 else "draft" if code == "DR32" else "published"
            audience = "internal" if code == "IT32" else "customer"
            versions.append(
                dict(
                    id=version,
                    org=org,
                    article=article,
                    edition=edition,
                    title=title,
                    audience=audience,
                    status=status,
                )
            )
            chunks.append(dict(id=uuid4(), org=org, version=version, keywords=keyword, body=body))
    conn.execute(
        sa.text(
            "INSERT INTO kb_articles (id, organization_id, code, product, release) VALUES (:id, :org, :code, :product, :release)"
        ),
        articles,
    )
    conn.execute(
        sa.text(
            "INSERT INTO article_versions (id, organization_id, article_id, edition, title, audience, status) VALUES (:id, :org, :article, :edition, :title, :audience, :status)"
        ),
        versions,
    )
    conn.execute(
        sa.text(
            "INSERT INTO chunks (id, organization_id, version_id, position, keywords, body) VALUES (:id, :org, :version, 1, :keywords, :body)"
        ),
        chunks,
    )
