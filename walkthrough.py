import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

API = "http://127.0.0.1:3720/api/v1"
local = build_opener(ProxyHandler({}))


def call(path: str, token: str = "", method: str = "GET", **body: str) -> Any:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(body).encode() if body else None
    with local.open(
        Request(API + path, data=data, method=method, headers=headers), timeout=10
    ) as response:
        return json.load(response)


def main() -> None:
    token = call("/demo/sessions", method="POST")["access_token"]
    info = call("/demo/session", token)
    print(f"Resolve · {info['company']} · синтетические данные")
    print("\nАнна · отправитель")
    for item in call("/cases", token):
        print(item["number"], item["status"])
    try:
        call("/crm?role=operator", token)
    except HTTPError as exc:
        if exc.code != 403:
            raise
        print("Подмена роли отклонена · HTTP 403")
    else:
        raise RuntimeError("Ожидался отказ в доступе")
    operator = next(a for a in info["accounts"] if a["name"] == "Ирина")
    call("/demo/account", token, "PUT", account_id=operator["id"])
    print("\nИрина · оператор")
    for item in call("/cases", token):
        print(f"{item['number']} · {item['team']} · {item['queue']}\n  {item['original']}")
    print("\nТестовая CRM")
    for record in call("/crm", token):
        amount = f" · {record['amount']} {record['currency']}" if record["amount"] else ""
        print(f"{record['reference']} · {record['summary']}{amount}")
    letter = call("/mailbox", token)[0]
    call(f"/mailbox/{letter['id']}/read", token, "PUT")
    print(f"\nВнутренняя почта · {letter['subject']} · прочитано")
    call("/demo/reset", token, "POST")
    try:
        call("/cases", token)
    except HTTPError as exc:
        if exc.code != 401:
            raise
        print("Сеанс сброшен · старый ключ отклонён · HTTP 401")
    else:
        raise RuntimeError("Старый ключ остался активным")


if __name__ == "__main__":
    try:
        main()
    except URLError as exc:
        raise SystemExit(f"Resolve недоступен. Проверь docker compose ps. {exc}") from None
