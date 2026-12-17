# -*- coding: utf-8 -*-
"""Самопроверка стенда: все эндпоинты за один запуск.

Запуск (сервер уже должен работать в отдельном окне):
    python selfcheck.py

Ожидаемые ответы:
    GET  /health              200
    GET  /objects             200
    POST /objects             201  (создана запись)
    GET  /objects/{id}        200
    GET  /objects/{нет}       404  (правильный ответ, а не сбой)
    POST /reports             202  (задача поставлена в очередь)
    GET  /docs                200

Ошибки не прерывают прогон: видно сразу все проблемы.
"""
import os
import sys

import requests

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

BASE = os.getenv("API_BASE", "http://127.0.0.1:8000")   # адрес можно переопределить
TIMEOUT = 45
ok = failed = 0


def check(title, method, path, expect=(200,), **kw):
    """expect - какие коды ответа считаются успехом для этого эндпоинта."""
    global ok, failed
    try:
        r = requests.request(method, BASE + path, timeout=TIMEOUT, **kw)
    except Exception as exc:
        failed += 1
        print(f"FAIL  {title:<34} сервер не отвечает: "
              f"{type(exc).__name__}")
        return None
    if r.status_code in expect:
        ok += 1
        print(f"PASS  {title:<34} {r.status_code}  {r.text[:60]}")
        return r
    failed += 1
    print(f"FAIL  {title:<34} {r.status_code}  "
          f"ожидался {expect}  {r.text[:150]}")
    return None


print("=" * 78)
print("ПРОВЕРКА ЭНДПОИНТОВ")
print("=" * 78)

health = check("health", "GET", "/health")
check("список объектов", "GET", "/objects?limit=1")
check("фильтр по статусу", "GET", "/objects?limit=1&status=registered")
check("поиск по названию", "GET", "/objects?limit=1&q=test")
check("фильтр по типу", "GET", "/objects?limit=1&object_type=software")
check("фильтр по подразделению", "GET", "/objects?limit=1&department=ИТ")
check("глубокая страница", "GET", "/objects?limit=50&offset=0")

created = check("создание черновика", "POST", "/objects", expect=(201,), json={
    "title": "Проверка стенда, тестовая запись",
    "object_type": "software", "department": "Кафедра ИТ"})
if created is not None:
    oid = (created.json() or {}).get("id")
    if oid:
        check("карточка объекта", "GET", f"/objects/{oid}")

# 404 - правильный ответ для несуществующего объекта
check("несуществующий объект", "GET", "/objects/99999999", expect=(404,))

check("документация API", "GET", "/docs")

# 202 Accepted: отчёт не создаётся сразу, он ставится в очередь
check("отчёт json", "POST", "/reports", expect=(202,), json={
    "type": "objects", "format": "json", "limit": 10})
check("отчёт с фильтром", "POST", "/reports", expect=(202,), json={
    "type": "objects", "format": "json", "limit": 10,
    "object_type": "software"})

print("=" * 78)
if health is not None:
    try:
        print("Сборка сервера:", health.json().get("build", "не указана"))
    except Exception:
        pass
print(f"Итого: успешно {ok}, с ошибкой {failed}")
if failed == 0:
    print("Стенд в порядке: можно запускать python bench_e1.py")
else:
    print("Пришлите строки FAIL - в них указан ожидаемый и полученный код")
