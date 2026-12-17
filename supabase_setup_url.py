# -*- coding: utf-8 -*-
"""Выбор строки подключения к Supabase для подготовительных скриптов.

Почему это отдельный модуль. Supabase предлагает три способа подключения,
и они не взаимозаменяемы:

  Transaction pooler, порт 6543  - для работы приложения: много коротких
        запросов от многих клиентов на одном сокете. НЕ поддерживает
        CREATE EXTENSION, TRUNCATE, COPY и смену сессионных параметров:
        Supavisor обрывает соединение. Симптом - "server closed the
        connection unexpectedly" на первой же DDL-команде.

  Session pooler, порт 5432      - выделяет соединение целиком на время
        сессии. DDL и COPY работают. Ходит по IPv4, поэтому годится для
        домашних сетей.

  Прямое подключение, 5432       - то же, что session pooler, но только по
        IPv6. На части провайдеров недоступно.

Поэтому схему и данные готовим через 5432, а приложение потом работает
через 6543. Если строка в .env задана на 6543, номер порта меняется
автоматически - править .env не нужно.
"""
import psycopg


def candidates(url: str) -> list:
    """Варианты строки подключения: сначала сессионные (5432), затем исходный."""
    url = (url or "").strip()
    out = []

    # Пустая строка - типичный признак того, что .env не прочитан. Без этой
    # проверки psycopg молча идёт на localhost и выдаёт непонятную ошибку.
    if not url:
        raise SystemExit(
            "DATABASE_URL пуст. Проверьте файл .env в папке проекта: он должен "
            "содержать строку DATABASE_URL=postgresql://..."
        )

    if "://" not in url or "@" not in url:
        raise SystemExit(
            f"DATABASE_URL задан неверно: {url[:40]}... Ожидается строка вида "
            "postgresql://postgres.xxxx:пароль@хост:порт/postgres"
        )

    scheme, rest = url.split("://", 1)
    creds, hostpath = rest.rsplit("@", 1)
    host, _, path = hostpath.partition("/")
    dbname, _, query = path.partition("?")
    tail = f"?{query}" if query else ""

    user = creds.split(":", 1)[0]

    if ":6543" in host:
        session_host = host.replace(":6543", ":5432")
        out.append(("session pooler 5432",
                    f"{scheme}://{creds}@{session_host}/{dbname}{tail}"))

    if user.startswith("postgres."):
        ref = user.split(".", 1)[1]
        out.append(("прямое подключение 5432",
                    f"{scheme}://{creds}@db.{ref}.supabase.co:5432/{dbname}{tail}"))

    if ":6543" in host:
        out.append(("transaction pooler 6543 (из .env)", url))
    else:
        out.append(("из .env", url))

    # убираем повторы, сохраняя порядок
    seen = set()
    unique = []
    for name, u in out:
        if u in seen:
            continue
        seen.add(u)
        unique.append((name, u))
    return unique


def probe(url: str, timeout: int = 10) -> bool:
    """Проверяет, что вариант действительно работает."""
    try:
        with psycopg.connect(url, connect_timeout=timeout,
                             prepare_threshold=None) as conn:
            conn.execute("select 1")
        return True
    except Exception:
        return False


def pick(url: str, verbose: bool = True):
    """Возвращает первый рабочий вариант: (название, строка подключения)."""
    errors = []
    for name, candidate in candidates(url):
        try:
            with psycopg.connect(candidate, connect_timeout=10,
                                 prepare_threshold=None) as conn:
                conn.execute("select 1")
            if verbose:
                print(f"Подготовительное подключение: {name}")
            return name, candidate
        except Exception as exc:
            errors.append((name, str(exc).strip().splitlines()[0][:80]))

    if verbose:
        print("Ни один вариант подключения не ответил:")
        for name, msg in errors:
            print(f"  {name}: {msg}")
    return "из .env", url
