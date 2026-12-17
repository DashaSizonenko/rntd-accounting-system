# -*- coding: utf-8 -*-
"""Генератор тестового набора данных (seed = 42).

Запуск:  python generate_data.py --objects 1000
Повторный запуск полностью пересоздаёт данные — это нужно для серии Э1.
"""
import argparse
import os
import random
import sys
import time
from datetime import date, datetime, timedelta

import psycopg

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from dotenv import load_dotenv

try:                       # модуль нужен только для автоподбора строки подключения
    from supabase_setup_url import pick
except ImportError:        # без него скрипт работает: адрес берётся из .env
    pick = None

# load_dotenv() обязателен ДО обращения к DATABASE_URL: без него переменная
# пустая, и psycopg пытается подключиться к localhost. Именно так и вышло
# при первом запуске - отсюда "connection to server at localhost failed".
load_dotenv()

# Загрузка данных идёт через сессионное подключение (5432): в transaction
# pooler не работают COPY и TRUNCATE ... RESTART IDENTITY.
# Переменная выставляется ДО импорта db.py - он читает DATABASE_URL при импорте.
_base_url = os.getenv("DATABASE_URL", "").strip()
if not _base_url:
    sys.exit(
        "Не найден DATABASE_URL в файле .env.\n"
        "Проверьте, что файл .env лежит в папке C:\\rntd-exp рядом со скриптами "
        "и содержит строку, начинающуюся с DATABASE_URL=postgresql://"
    )

# Строку подключения берём из .env как есть. Автоподбор (pick) предлагал прямое
# подключение db.<ref>.supabase.co - оно ходит только по IPv6 и на домашних сетях
# рвётся посреди передачи: COPY падал с "server closed the connection unexpectedly"
# на первой же таблице. Через пулер на 5432 такого обрыва нет.
_setup_name, _setup_url = "из .env", _base_url
os.environ["DATABASE_URL"] = _setup_url

from db import get_pool

SEED = 42
SURNAMES = ["Иванов", "Смирнов", "Кузнецов", "Попов", "Васильев", "Петров",
            "Соколов", "Михайлов", "Новиков", "Фёдоров", "Морозов", "Волков",
            "Алексеев", "Лебедев", "Семёнов", "Егоров", "Павлов", "Козлов",
            "Степанов", "Николаев", "Орлов", "Андреев", "Макаров", "Никитин",
            "Захаров", "Зайцев", "Соловьёв", "Борисов", "Яковлев", "Григорьев",
            "Романов", "Воробьёв", "Сергеев", "Кузьмин", "Фролов", "Александров",
            "Дмитриев", "Королёв", "Гусев", "Киселёв", "Ильин", "Максимов",
            "Поляков", "Сорокин", "Виноградов", "Ковалёв", "Белов", "Медведев",
            "Антонов", "Тарасов"]
NAMES = ["Александр", "Дмитрий", "Максим", "Сергей", "Андрей", "Алексей",
         "Артём", "Илья", "Кирилл", "Михаил", "Никита", "Матвей", "Роман",
         "Егор", "Арсений", "Иван", "Денис", "Евгений", "Даниил", "Тимофей",
         "Анна", "Мария", "Елена", "Ольга", "Наталья", "Ирина", "Татьяна",
         "Светлана", "Юлия", "Екатерина"]
PATRON = ["Александрович", "Дмитриевич", "Сергеевич", "Андреевич", "Алексеевич",
          "Михайлович", "Иванович", "Петрович", "Николаевич", "Викторович",
          "Александровна", "Дмитриевна", "Сергеевна", "Андреевна", "Алексеевна",
          "Михайловна", "Ивановна", "Петровна", "Николаевна", "Викторовна"]
DEPARTMENTS = ["Кафедра ИТ", "Кафедра РТС", "Кафедра ФМ", "НИЧ", "ОИС",
               "Кафедра ЭЭ", "Кафедра МиТ", "Научный отдел", "Кафедра ХТ",
               "Кафедра СА", "Лаборатория ИИ", "ЦКП"]
ADJ = ["Метод", "Устройство", "Алгоритм", "Модуль", "Комплекс", "Программа",
       "Система", "Стенд", "Способ", "Модель", "Библиотека", "Сервис"]
NOUN = ["обработки сигналов", "диагностики оборудования", "прогнозирования",
        "мониторинга", "оптимизации", "распознавания", "моделирования",
        "управления", "контроля качества", "сбора данных", "визуализации"]
NOUN2 = ["в реальном времени", "для энергетики", "для медицины",
         "для промышленности", "для телекоммуникаций", "на нейросетях",
         "для транспорта", "для экологии", "для образования"]
TYPES = (["software"] * 31 + ["invention"] * 28 + ["know_how"] * 18 +
         ["utility_model"] * 14 + ["database"] * 9)
STATUSES = (["registered"] * 72 + ["draft"] * 8 + ["archived"] * 7 +
            ["review"] * 7 + ["rejected"] * 6)
DOC_KINDS = ["certificate", "application", "act", "contract_copy", "other"]
HOLDER_KINDS = ["organization", "person"]


# COPY недоступен только в transaction pooler. При работе через 5432 он быстрее.
INSERT_MODE = True   # пакетные INSERT: COPY обрывается и на пулере, и на
                     # прямом IPv6-подключении (см. supabase_setup_url.py)


BATCH = 100          # начальный размер пачки; уменьшается сам при сбоях
RETRIES = 6          # попыток на очистку таблиц



TABLES = ["status_history", "payment", "contract", "document",
          "object_rights_holder", "object_author", "report",
          "rntd_object", "rights_holder", "author", "app_user"]


def clear_tables(pool):
    """Очистка таблиц через delete, а не truncate.

    TRUNCATE берёт блокировку AccessExclusive и ждёт, пока отпустят все, кто
    читает таблицу. Если такое соединение осталось от прерванного запуска или
    висит в пуле приложения, TRUNCATE ждёт бесконечно - снаружи это выглядит
    как "скрипт запустился и ничего не происходит".

    DELETE такой блокировки не требует, поэтому проходит даже при занятых
    таблицах. Порядок - от зависимых к основным.
    """
    with pool.connection(timeout=60) as conn:
        with conn.cursor() as cur:
            cur.execute("set statement_timeout = '600s'")
            for table in TABLES:
                cur.execute(f"delete from {table}")
                print(f"   очистка {table:<20} {cur.rowcount:>6}", flush=True)
    print("   очистка завершена", flush=True)


def main(n_objects: int = 1000):
    rnd = random.Random(SEED)
    n_user = 500
    n_author = round(n_objects * 0.48)
    n_holder = round(n_objects * 0.24)
    n_oa = round(n_objects * 0.72)
    n_orh = round(n_objects * 0.31)
    n_doc = round(n_objects * 1.24)
    n_contract = round(n_objects * 0.31)
    n_payment = round(n_objects * 0.86)
    n_hist = round(n_objects * 2.13)

    today = date(2026, 1, 15)
    pool = get_pool()
    if INSERT_MODE:
        print("Режим загрузки: пакетные INSERT")
    else:
        print("Режим загрузки: COPY (прямое подключение)")

    clear_tables(pool)

    if True:      # блок оставлен ради отступов: загрузка идёт отдельными
        if True:  # соединениями внутри copy(), у каждого своя транзакция

            def insert_chunk(table, cols, rows):
                """Одна пачка = один оператор insert со многими values."""
                one = "(" + ", ".join(["%s"] * len(cols)) + ")"
                sql = (f"insert into {table} ({', '.join(cols)}) values "
                       + ", ".join([one] * len(rows))
                       + " on conflict do nothing")
                params = [v for row in rows for v in row]
                with pool.connection() as conn2:
                    with conn2.cursor() as cur2:
                        # У пулера Supabase короткий statement_timeout: даже 25
                        # строк не успевают вставиться, запрос отменяется с
                        # "canceling statement due to statement timeout", а
                        # соединение при этом обрывается. Снимаем лимит на время
                        # загрузки - это подготовительный скрипт, ему нужна
                        # не скорость ответа, а гарантия записи.
                        cur2.execute("set statement_timeout = '600s'")
                        cur2.execute(sql, params)

            def copy(table, cols, rows):
                """Загрузка таблицы с самоподстройкой размера пачки.

                Крупный insert через облачный пулер обрывает соединение
                ("server closed the connection unexpectedly"): чем больше строк
                уходит одним пакетом, тем вернее разрыв. Поэтому при обрыве
                пачка делится пополам, и новый, меньший размер запоминается
                для всех последующих таблиц.

                Так набор загрузится даже на узком канале: скрипт сам спустится
                до размера, который проходит, и дальше будет работать им.
                """
                global BATCH
                start = 0
                while start < len(rows):
                    n = min(BATCH, len(rows) - start)
                    chunk = rows[start:start + n]
                    try:
                        insert_chunk(table, cols, chunk)
                        start += n
                        print(f"   {table:<20} {start:>6} / {len(rows)}",
                              flush=True)
                    except psycopg.OperationalError as exc:
                        if n == 1:
                            raise SystemExit(
                                f"{table}: строка {start} не загружена: {exc}")
                        BATCH = max(1, n // 2)
                        print(f"   {table}: обрыв на пачке из {n} строк, "
                              f"уменьшаю до {BATCH}")
                        time.sleep(0.3)

            # --- пользователи
            users = []
            for i in range(1, n_user + 1):
                users.append((
                    i,
                    f"user{i}@org.ru",
                    f"{rnd.choice(SURNAMES)} {rnd.choice(NAMES)} {rnd.choice(PATRON)}",
                    rnd.choices(["researcher", "manager", "accountant", "admin"],
                                [70, 15, 10, 5])[0],
                    rnd.choice(DEPARTMENTS),
                    datetime(2024, 1, 1) + timedelta(days=rnd.randint(0, 700)),
                ))
            copy("app_user", ["id", "email", "full_name", "role",
                              "department", "created_at"], users)

            # --- авторы
            authors = []
            for i in range(1, n_author + 1):
                authors.append((
                    i,
                    f"{rnd.choice(SURNAMES)} {rnd.choice(NAMES)} {rnd.choice(PATRON)}",
                    f"{rnd.randint(100, 199)}-{rnd.randint(100, 999)}-"
                    f"{rnd.randint(100, 999)} {rnd.randint(10, 99)}",
                    f"a{i}@org.ru",
                    "ФГБОУ ВО «Технический университет»",
                ))
            copy("author", ["id", "full_name", "snils_mask", "email",
                            "organization"], authors)

            # --- правообладатели
            holders = []
            for i in range(1, n_holder + 1):
                kind = rnd.choices(HOLDER_KINDS, [75, 25])[0]
                name = ("ФГБОУ ВО «Технический университет»" if kind == "organization"
                        else f"{rnd.choice(SURNAMES)} {rnd.choice(NAMES)} "
                             f"{rnd.choice(PATRON)}")
                holders.append((i, name, kind,
                                f"{rnd.randint(1000000000, 9999999999)}"))
            copy("rights_holder", ["id", "name", "kind", "inn_mask"], holders)

            # --- объекты
            objects, pods, prot_until = [], [], []
            for i in range(1, n_objects + 1):
                otype = rnd.choice(TYPES)
                status = rnd.choice(STATUSES)
                submitted = today - timedelta(days=rnd.randint(10, 2500))
                if status in ("draft", "review"):
                    reg_at = None
                else:
                    reg_at = submitted + timedelta(days=rnd.randint(20, 400))
                if reg_at and status == "registered":
                    pstate = rnd.choices(["valid", "expired", "pending"], [70, 25, 5])[0]
                elif status == "archived":
                    pstate = "expired"
                else:
                    pstate = "none"
                years = {"invention": 20, "utility_model": 10, "software": 10,
                         "database": 10, "know_how": 8}[otype]
                until = (reg_at + timedelta(days=365 * years)) if (reg_at and pstate != "none") else None
                title = (f"{rnd.choice(ADJ)} {rnd.choice(NOUN)} {rnd.choice(NOUN2)} "
                         f"№{i}")
                objects.append((
                    i, f"RU-{reg_at.year if reg_at else submitted.year}-{i:06d}",
                    otype, title, status, pstate, submitted, reg_at, until,
                    rnd.choice(DEPARTMENTS),
                    datetime.combine(submitted, datetime.min.time()),
                ))
            copy("rntd_object",
                 ["id", "reg_number", "object_type", "title", "status",
                  "protection_state", "submitted_at", "registered_at",
                  "protection_until", "department", "created_at"], objects)

            # --- связи авторства (0.72 на объект, без дублей пар)
            pairs, seen = [], set()
            while len(pairs) < n_oa:
                oid = rnd.randint(1, n_objects)
                aid = rnd.randint(1, max(1, n_author))
                if (oid, aid) in seen:
                    continue
                seen.add((oid, aid))
                pairs.append((oid, aid, rnd.randint(1, 6)))
            copy("object_author", ["object_id", "author_id", "author_order"], pairs)

            pairs2, seen2 = [], set()
            while len(pairs2) < n_orh:
                oid = rnd.randint(1, n_objects)
                hid = rnd.randint(1, max(1, n_holder))
                if (oid, hid) in seen2:
                    continue
                seen2.add((oid, hid))
                pairs2.append((oid, hid, 100))
            copy("object_rights_holder", ["object_id", "rights_holder_id",
                                          "share_percent"], pairs2)

            # --- документы
            docs = []
            for i in range(1, n_doc + 1):
                docs.append((i, rnd.randint(1, n_objects), rnd.choice(DOC_KINDS),
                             f"scan_{i:05d}.pdf", rnd.randint(120_000, 4_000_000),
                             datetime(2024, 1, 1) + timedelta(days=rnd.randint(0, 730))))
            copy("document", ["id", "object_id", "kind", "file_name",
                              "size_bytes", "uploaded_at"], docs)

            # --- договоры
            contracts = []
            for i in range(1, n_contract + 1):
                contracts.append((
                    i, f"Д-{2024 + i % 3}-{i:04d}", rnd.randint(1, n_objects),
                    rnd.choice(["license", "assignment", "research", "other"]),
                    round(rnd.uniform(80_000, 4_500_000), 2),
                    today - timedelta(days=rnd.randint(30, 1800)),
                    rnd.choices(["signed", "closed", "draft", "terminated"],
                                [55, 35, 5, 5])[0],
                ))
            copy("contract", ["id", "reg_number", "object_id", "kind", "amount",
                              "signed_at", "status"], contracts)

            # --- платежи
            payments = []
            for i in range(1, n_payment + 1):
                cid = rnd.randint(1, max(1, n_contract)) if rnd.random() < 0.8 else None
                payments.append((
                    i, cid, rnd.randint(1, n_objects),
                    rnd.choices(["income", "expense", "fee"], [55, 30, 15])[0],
                    round(rnd.uniform(5_000, 900_000), 2),
                    today - timedelta(days=rnd.randint(1, 1200)),
                    rnd.choice(["Поступление по договору", "Пошлина за регистрацию",
                                "Оплата услуг патентного поверенного",
                                "Расходы на прототипирование"]),
                ))
            copy("payment", ["id", "contract_id", "object_id", "kind", "amount",
                             "paid_at", "purpose"], payments)

            # --- история статусов
            chain = ["draft", "review", "registered"]
            hist = []
            for i in range(1, n_hist + 1):
                oid = rnd.randint(1, n_objects)
                step = rnd.randint(0, 2)
                hist.append((
                    i, oid, chain[step] if step else None,
                    chain[min(step + 1, 2)],
                    datetime(2024, 1, 1) + timedelta(
                        days=rnd.randint(0, 760), minutes=rnd.randint(0, 1440)),
                    rnd.randint(1, n_user),
                ))
            copy("status_history", ["id", "object_id", "status_from", "status_to",
                                    "changed_at", "changed_by"], hist)

            # --- выравниваем последовательности после явных id
            for t in ["app_user", "author", "rights_holder", "rntd_object",
                      "object_author", "object_rights_holder", "document",
                      "contract", "payment", "status_history", "report"]:
                cur.execute(f"select setval(pg_get_serial_sequence('{t}', 'id'), "
                            f"coalesce((select max(id) from {t}), 1))")

    counts = {
        "rntd_object": n_objects, "app_user": n_user, "author": n_author,
        "rights_holder": n_holder, "object_author": n_oa,
        "object_rights_holder": n_orh, "document": n_doc,
        "contract": n_contract, "payment": n_payment,
        "status_history": n_hist,
    }
    total = sum(counts.values())
    print(f"Объектов РНТД: {n_objects}")
    for k, v in counts.items():
        print(f"  {k:<22}{v:>8}")
    print(f"  {'ИТОГО строк':<22}{total:>8}")
    print("\nГотово.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--objects", type=int, default=1000,
                    help="число объектов РНТД (100 / 1000 / 5000 / 10000)")
    a = ap.parse_args()
    main(a.objects)
