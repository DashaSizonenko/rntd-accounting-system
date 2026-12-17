# -*- coding: utf-8 -*-
"""Загрузка тестового набора данных. Один файл, внешних модулей проекта не требует.

Файл называется fill_database.py, чтобы не путаться с прежними версиями
load_data.py и generate_data.py - работаем только с этим.

Запуск:  python load_data.py --objects 1000

Особенности, из-за которых понадобился отдельный скрипт:

1. Файл .env читается вручную - без python-dotenv и без промежуточных модулей.
   Ранее значение считывалось до загрузки .env, строка оказывалась пустой,
   и драйвер шёл на localhost.

2. Порт 6543 заменяется на 5432. Транзакционный пулер Supavisor не поддерживает
   COPY и TRUNCATE ... RESTART IDENTITY, а загрузка строится на них.

3. Нужен только psycopg:  pip install psycopg[binary]
"""
import argparse
import os
import random
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import psycopg


def read_env() -> dict:
    """Читает .env рядом со скриптом. Возвращает словарь ключ-значение."""
    env_path = Path(__file__).resolve().with_name(".env")
    if not env_path.exists():
        sys.exit(f"Файл .env не найден рядом со скриптом: {env_path}\n"
                 "Создайте его с одной строкой DATABASE_URL=postgresql://...")
    values = {}
    for raw in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


_env = read_env()
BASE_URL = _env.get("DATABASE_URL", "").strip()

if not BASE_URL:
    sys.exit("В файле .env нет строки DATABASE_URL=postgresql://...")

if "://" not in BASE_URL or "@" not in BASE_URL:
    sys.exit(f"DATABASE_URL записан неверно: {BASE_URL[:40]}...")

# Загрузка идёт через сессионное подключение: порт 5432 вместо 6543.
SETUP_URL = BASE_URL.replace(":6543", ":5432")
if ":5432" not in SETUP_URL:
    SETUP_URL = BASE_URL

VERSION = "загрузчик 7 (снимает лимит времени на запрос)"
print(f"Версия: {VERSION}")
print("Подключение: сессионный режим (порт 5432)")


class _Pool:
    """Минимальная замена psycopg_pool.ConnectionPool для одиночного скрипта."""

    def __init__(self, url: str):
        self.url = url
        self.timeouts_cleared = False

    def connection(self):
        """Соединение с отключённым лимитом времени на запрос.

        Supabase задаёт statement_timeout на уровне роли, и через пулер он
        срабатывает даже на мгновенных командах: DELETE пустой таблицы
        отменяется как "canceling statement due to statement timeout".
        Снимаем лимит на время сессии (порт 5432 это позволяет) и ставим
        свой - 10 минут: если запрос висит дольше, дело действительно в
        блокировке, и мы получим lock timeout с внятным текстом.
        """
        conn = psycopg.connect(self.url, connect_timeout=20,
                               autocommit=True, prepare_threshold=None)
        try:
            conn.execute("set statement_timeout = '600s'")
            conn.execute("set lock_timeout = '10s'")
            if not self.timeouts_cleared:
                print("Лимит времени на запрос: 600 c, ожидание блокировки: 10 c")
                self.timeouts_cleared = True
        except psycopg.Error as exc:
            print(f"Не удалось изменить лимиты: {str(exc).strip().splitlines()[0][:70]}")
        return conn


_pool = None


def get_pool() -> _Pool:
    global _pool
    if _pool is None:
        _pool = _Pool(SETUP_URL)
        try:
            with _pool.connection() as conn:
                conn.execute("select 1")
        except Exception as exc:
            sys.exit(f"Не удалось подключиться: {str(exc).strip().splitlines()[0]}\n"
                     f"Адрес: {SETUP_URL.split('@')[-1]}")
    return _pool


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
# Через Supavisor не работают: протокол COPY, режим pipeline (его использует
# cursor.executemany в psycopg 3.2) и смена сессионных параметров.
# Остаётся один надёжный способ - обычный INSERT с несколькими кортежами
# значений в одном запросе: (v1,v2),(v1,v2),...
BATCH_ROWS = 100    # строк в одном INSERT
# Порядок очистки: от зависимых таблиц к справочникам.
TRUNCATE_ORDER = ["status_history", "payment", "contract", "document",
                  "object_rights_holder", "object_author", "report",
                  "rntd_object", "rights_holder", "author", "app_user"]
SAFE_MODE = False   # поштучная вставка, если пакеты не проходят


def main(n_objects: int = 1000, seed: int = SEED, do_reset: bool = False,
         truncate_only: bool = False):
    rnd = random.Random(seed)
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
    print("Режим загрузки: пакетные INSERT")

    with pool.connection() as conn:
        with conn.cursor() as cur:
            # Очистка намеренно не выполняется. DELETE на пустых таблицах всё
            # равно требует блокировку, а её держат сессии от прерванных
            # запусков - запрос истекает по statement timeout пулера.
            # Для повторной загрузки выполните cleanup.sql в SQL Editor.
            if do_reset:
                cur.execute("truncate table " + ", ".join(TRUNCATE_ORDER) +
                            " restart identity cascade")
                print("Таблицы очищены: truncate ... restart identity cascade")
                if truncate_only:
                    print("Загрузка не выполнялась (--reset без --volume/--objects).")
                    return
            else:
                print("Очистка пропущена (--reset не указан, таблицы заполняются с нуля)")

            def copy(table, cols, rows):
                """Загрузка строк в таблицу.

                Используется INSERT с несколькими кортежами значений:
                insert into t (a, b) values (%s,%s),(%s,%s),...
                Это один обычный запрос - ни COPY, ни pipeline, которые
                Supavisor не пропускает. Печать по таблицам показывает,
                где именно остановилась загрузка.
                """
                rows = list(rows)
                if not rows:
                    return
                cols_sql = ", ".join(cols)
                one = "(" + ", ".join(["%s"] * len(cols)) + ")"

                if SAFE_MODE:
                    # крайний случай: по строке за запрос, медленно, но надёжно
                    for row in rows:
                        cur.execute(
                            f"insert into {table} ({cols_sql}) values {one}", row
                        )
                else:
                    def insert_chunk(chunk, size):
                        """Вставляет пакет; при тайм-ауте дробит его пополам."""
                        if not chunk:
                            return
                        values = ", ".join([one] * len(chunk))
                        params = [v for row in chunk for v in row]
                        try:
                            cur.execute(
                                f"insert into {table} ({cols_sql}) values {values}",
                                params,
                            )
                        except psycopg.errors.QueryCanceled:
                            if len(chunk) == 1:
                                raise
                            half = len(chunk) // 2
                            print(f"  ... пакет {len(chunk)} не прошёл, "
                                  f"делим на {half} и {len(chunk) - half}")
                            insert_chunk(chunk[:half], half // 2)
                            insert_chunk(chunk[half:], max(1, (len(chunk) - half) // 2))

                    for start in range(0, len(rows), BATCH_ROWS):
                        insert_chunk(rows[start:start + BATCH_ROWS], BATCH_ROWS)
                print(f"  {table:<22}{len(rows):>8}")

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
            # Только таблицы с колонкой id: у object_author и object_rights_holder
            # первичный ключ составной, последовательности там нет.
            for t in ["app_user", "author", "rights_holder", "rntd_object",
                      "document", "contract", "payment", "status_history", "report"]:
                try:
                    cur.execute(f"select setval(pg_get_serial_sequence('{t}', 'id'), "
                                f"coalesce((select max(id) from {t}), 1))")
                except psycopg.Error:
                    pass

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
    ap.add_argument("--objects", "--volume", dest="objects", type=int, default=None,
                    help="число объектов РНТД (100 / 1000 / 5000 / 10000); --volume — синоним. "
                         "Без флага --reset только очищает таблицы")
    ap.add_argument("--seed", type=int, default=SEED,
                    help="зерно генератора (по умолчанию 42 — воспроизводимый набор)")
    ap.add_argument("--reset", action="store_true",
                    help="очистить таблицы перед загрузкой (truncate ... restart identity)")
    a = ap.parse_args()
    # --reset без явного объёма — только очистка (шаг 1 Д.5а); с объёмом — очистка и загрузка
    trunc_only = a.reset and a.objects is None
    volume = a.objects if a.objects is not None else 1000
    try:
        main(volume, a.seed, a.reset, trunc_only)
    except (psycopg.OperationalError, psycopg.errors.QueryCanceled,
            psycopg.errors.InFailedSqlTransaction) as exc:
        first = str(exc).strip().splitlines()[0]
        print()
        print(f"Сбой: {first[:100]}")
        if SAFE_MODE:
            print("Повтор не поможет. Проверьте в Supabase Database -> Sessions,")
            print("нет ли зависших сессий, и запустите скрипт снова.")
            raise
        if "lock timeout" in first.lower():
            print()
            print("Блокировка не снимается 10 секунд - её держит другая сессия.")
            print("Выполните в SQL Editor и пришлите результат:")
            print("  select pid, state, now() - xact_start as dur, left(query, 50)")
            print("  from pg_stat_activity where datname = current_database()")
            print("  and pid <> pg_backend_pid();")
            raise
        if "statement timeout" in first.lower():
            print()
            print("Блокировка не снимается: её держит сессия от прерванного запуска.")
            print("Откройте cleanup.sql в SQL Editor и нажмите Run - это снимет")
            print("зависшие сессии, после чего запустите скрипт снова.")
            raise
        print("Повтор в поштучном режиме (медленнее, но устойчивее)...")
        print()
        SAFE_MODE = True
        main(volume, a.seed, a.reset, trunc_only)
