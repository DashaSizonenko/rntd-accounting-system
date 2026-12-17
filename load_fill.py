# -*- coding: utf-8 -*-
"""Загрузка набора нужного объёма (адаптер над fill_database.py).

В методичке загрузка объёма выполняется вставкой файла fill_<vol>.sql в SQL
Editor. В среде без панели Supabase тот же результат даёт fill_database.py:
тот же генератор, то же зерно SEED = 42, те же правила распределения, полная
переочистка таблиц перед загрузкой.

Возвращает фактическое число объектов в таблице rntd_object.
"""
import sys

import psycopg


def _count() -> int:
    import db
    rows = db.fetch_all("select count(*) as n from rntd_object")
    return int(rows[0]["n"])


def clear_tables() -> None:
    """Полная переочистка всех таблиц стенда перед загрузкой набора.

    fill_database.py очистку намеренно пропускает (см. его комментарий), а для
    замеров объёмов она обязательна: иначе объём складывается с предыдущим.
    DELETE, а не TRUNCATE: TRUNCATE берёт AccessExclusive и ждёт отпускания
    читающих сессий, а DELETE такой блокировки не требует.
    """
    import fill_database
    pool = fill_database.get_pool()
    tables = ["status_history", "payment", "contract", "document",
              "object_rights_holder", "object_author", "report",
              "rntd_object", "rights_holder", "author", "app_user"]
    with pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("set statement_timeout = '600s'")
            for t in tables:
                cur.execute(f"delete from {t}")
            for t in tables:
                if t in ("report", "object_author", "object_rights_holder"):
                    continue
                cur.execute(
                    f"select setval(pg_get_serial_sequence('{t}', 'id'), 1, false)")
        conn.commit()
    print("   таблицы очищены", flush=True)


def load_volume(vol: int) -> int:
    """Пересоздать набор из vol объектов и вернуть, сколько лежит в базе."""
    import fill_database

    print(f"   загрузка набора: {vol} объектов (fill_database.py, SEED=42)",
          flush=True)
    try:
        clear_tables()
        fill_database.main(vol)
    except psycopg.OperationalError as exc:
        raise ConnectionError(str(exc)) from exc
    except SystemExit as exc:
        raise ConnectionError(str(exc)) from exc

    n = _count()
    print(f"   в базе объектов: {n}", flush=True)
    return n


if __name__ == "__main__":
    print(load_volume(int(sys.argv[1]) if len(sys.argv) > 1 else 100))
