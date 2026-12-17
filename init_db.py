# -*- coding: utf-8 -*-
"""Создание схемы БД из schema.sql.  Запуск:  python init_db.py

Три ограничения Supabase, из-за которых наивный вариант не работает:

1. Transaction pooler (порт 6543) НЕ поддерживает изменение сессионных
   параметров через SET: пулер обслуживает один сокет несколькими клиентами
   и при смене параметров закрывает соединение. Симптом - "server closed the
   connection" на следующем же операторе. Поэтому настройки ставятся только
   как SET LOCAL внутри транзакции.

2. Один запрос - один оператор. Строку из 36 команд пулер не разбирает:
   запрос зависает без ответа.

3. Подготовленные выражения между запросами не сохраняются, поэтому
   prepare_threshold=None.

Скрипт сам переподключается, если пулер оборвал сокет, и умеет работать
через session pooler (5432), если транзакционный режим недоступен.
"""
import sys
import time
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import psycopg
from dotenv import load_dotenv

from supabase_setup_url import pick

load_dotenv()

import os

BASE_URL = os.getenv("DATABASE_URL", "").strip()
if not BASE_URL:
    sys.exit("Не найден DATABASE_URL в файле .env")

SQL_TEXT = Path("schema.sql").read_text(encoding="utf-8")


def split_statements(text: str) -> list:
    """Делит SQL на отдельные операторы, не разрывая строки и тела функций."""
    statements = []
    buf = []
    in_single = in_double = False
    dollar_tag = ""
    i, n = 0, len(text)

    while i < n:
        ch = text[i]

        if dollar_tag:
            if text.startswith(dollar_tag, i):
                buf.append(dollar_tag)
                i += len(dollar_tag)
                dollar_tag = ""
                continue
            buf.append(ch)
            i += 1
            continue

        if in_single:
            buf.append(ch)
            if ch == "'":
                if i + 1 < n and text[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                in_single = False
            i += 1
            continue

        if in_double:
            buf.append(ch)
            if ch == '"':
                in_double = False
            i += 1
            continue

        if ch == "-" and i + 1 < n and text[i + 1] == "-":
            while i < n and text[i] != "\n":
                i += 1
            continue

        if ch == "'":
            in_single = True
            buf.append(ch)
            i += 1
            continue

        if ch == '"':
            in_double = True
            buf.append(ch)
            i += 1
            continue

        if ch == "$":
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            if j < n and text[j] == "$":
                dollar_tag = text[i:j + 1]
                buf.append(dollar_tag)
                i = j + 1
                continue

        if ch == ";":
            piece = "".join(buf).strip()
            if piece:
                statements.append(piece)
            buf = []
            i += 1
            continue

        buf.append(ch)
        i += 1

    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def connect(url: str):
    """Соединение в режиме без автокоммита: каждый оператор - своя транзакция."""
    return psycopg.connect(
        url,
        connect_timeout=20,
        autocommit=True,
        prepare_threshold=None,
    )


def label(stmt: str) -> str:
    return " ".join(stmt.split())[:56]


def open_connection():
    """Открывает соединение через session-режим (5432).

    DDL-команды - create extension, drop table - в transaction pooler не
    выполняются: Supavisor закрывает сокет. Поэтому схема создаётся через
    сессионное подключение, а приложение потом работает через 6543.
    """
    name, url = pick(BASE_URL)
    conn = connect(url)
    conn.execute("select 1")
    return conn, url


statements = split_statements(SQL_TEXT)
print(f"Операторов в schema.sql: {len(statements)}")
print("-" * 66)

conn, active_url = open_connection()

# pg_trgm: проверяем заранее, чтобы не ловить ошибку на каждом запуске
try:
    has_trgm = conn.execute(
        "select count(*) from pg_extension where extname = 'pg_trgm'"
    ).fetchone()[0] > 0
except Exception:
    has_trgm = True  # не смогли проверить - работаем как есть
    conn.rollback()

ok_count = skip_count = 0
started = time.time()


def run(stmt: str) -> None:
    """Один оператор. Соединение в автокоммите, никаких SET.

    Ранее здесь стояли set local lock_timeout/statement_timeout внутри
    транзакции - и соединение обрывалось ещё до выполнения DDL.
    Теперь параметры не трогаем: таймауты заданы на стороне Supabase.
    """
    conn.execute(stmt)


for num, stmt in enumerate(statements, 1):
    low = stmt.lower()

    if "pg_trgm" in low and ("extension" not in low) and not has_trgm:
        skip_count += 1
        print(f"  [{num:>2}/{len(statements)}] пропуск, нет pg_trgm: {label(stmt)}")
        continue

    for attempt in (1, 2):
        try:
            run(stmt)
            ok_count += 1
            print(f"  [{num:>2}/{len(statements)}] ok     {label(stmt)}")
            break
        except (psycopg.OperationalError, psycopg.InterfaceError) as exc:
            text_err = str(exc).strip().splitlines()[0]
            if "pg_trgm" in low:
                has_trgm = False
                skip_count += 1
                print(f"  [{num:>2}/{len(statements)}] пропуск pg_trgm: {text_err[:52]}")
                break
            if attempt == 1:
                print(f"  [{num:>2}/{len(statements)}] обрыв соединения, переподключаюсь")
                try:
                    conn.close()
                except Exception:
                    pass
                conn, active_url = open_connection()
                continue
            print(f"  [{num:>2}/{len(statements)}] ОШИБКА  {label(stmt)}")
            print(f"      {text_err[:150]}")
            print()
            print("Соединение обрывается на DDL. Обходной путь - создать схему")
            print("через SQL Editor в Supabase: откройте файл schema_no_trgm.sql,")
            print("скопируйте его целиком в SQL Editor и нажмите Run.")
            sys.exit(1)
        except psycopg.errors.DuplicateObject:
            skip_count += 1
            print(f"  [{num:>2}/{len(statements)}] есть   {label(stmt)}")
            break
        except psycopg.errors.InsufficientPrivilege as exc:
            skip_count += 1
            print(f"  [{num:>2}/{len(statements)}] нет прав: {label(stmt)}")
            print(f"      {str(exc).strip().splitlines()[0][:120]}")
            break
        except psycopg.Error as exc:
            text_err = str(exc).strip().splitlines()[0]
            if "pg_trgm" in low:
                skip_count += 1
                print(f"  [{num:>2}/{len(statements)}] пропуск pg_trgm: {text_err[:60]}")
                break
            print(f"  [{num:>2}/{len(statements)}] ОШИБКА  {label(stmt)}")
            print(f"      {text_err[:150]}")
            if "lock timeout" in text_err.lower():
                print("      База занята прошлым прерванным запуском.")
                print("      Подождите минуту и запустите init_db.py снова.")
            sys.exit(1)

rows = conn.execute(
    "select table_name from information_schema.tables "
    "where table_schema = 'public' order by table_name"
).fetchall()
conn.close()

print("-" * 66)
print(f"Выполнено за {time.time() - started:.1f} c | ok: {ok_count}, пропущено: {skip_count}")
print(f"Таблиц в базе: {len(rows)}")
for (t,) in rows:
    print("  -", t)

if len(rows) < 11:
    print("\nВНИМАНИЕ: таблиц меньше 11 - часть операторов не выполнилась.")
    sys.exit(1)

print("\nГотово. Дальше: python generate_data.py --objects 1000")
