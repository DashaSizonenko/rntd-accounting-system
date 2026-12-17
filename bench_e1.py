# -*- coding: utf-8 -*-
"""Серия Э1. Время отклика в зависимости от объёма реестра.

Запуск:  python bench_e1.py
Результат: results/e1.csv и таблица на экране.

Порядок работы: скрипт сам загружает набор каждого объёма и сразу замеряет.
Ни блокнота, ни панели Supabase, ни ожидания Enter - данные заливаются
из load_fill.py прямо в базу, строки создаёт generate_series, по сети
уходит около 10 КБ текста на объём.

Замеряются четыре операции чтения (список, карточка, поиск, задание
на отчёт) и создание черновика. Создание идёт последним: оно добавляет
записи, и служебные строки удаляются сразу после замера, иначе следующий
объём измерялся бы на раздутой таблице.

Отказы (ответ 5xx или обрыв соединения) считаются отдельно и в перцентили
не попадают: один зависший на тридцать секунд запрос иначе испортил бы
всю картину.
"""
import argparse
import csv
import statistics
import sys
import time
from pathlib import Path

import requests

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

BUILD = "2026-12-13 ab5"

MARKER = "Измерение Э1, служебная запись"

READ_OPS = ["Просмотр списка", "Получение карточки", "Поиск", "Задание на отчёт"]
WRITE_OP = "Создание черновика"


def pct(values, p):
    """Перцентиль по линейной интерполяции."""
    v = sorted(values)
    k = (len(v) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def one_request(session, base, op, i, objects):
    """Один запрос. Возвращает ответ или бросает исключение."""
    if op == "Просмотр списка":
        return session.get(f"{base}/objects",
                           params={"limit": 50, "offset": 0}, timeout=120)
    if op == "Получение карточки":
        oid = (i * 7) % max(objects, 1) + 1
        return session.get(f"{base}/objects/{oid}", timeout=120)
    if op == "Поиск":
        return session.get(f"{base}/objects",
                           params={"q": "система", "limit": 50}, timeout=120)
    if op == "Задание на отчёт":
        return session.post(f"{base}/reports", timeout=120, json={
            "type": "objects", "format": "json", "limit": 10})
    return session.post(f"{base}/objects", timeout=120, json={
        "title": MARKER, "object_type": "software",
        "department": "Кафедра ИТ"})


INTERRUPTED = False


def measure(session, base, op, objects, n, label=""):
    """Замеры одной операции.

    Возвращает (времена в мс, число отказов). Отказ - ответ 5xx или
    исключение: такое время в перцентили не попадает, иначе один зависший
    запрос на тридцать секунд испортит всю картину.

    Каждый замер печатается сразу. Иначе перед первой строкой копится
    тишина: прогрев двадцати запросов на медленном канале идёт минуту с
    лишним, и это похоже на зависание - отсюда прерывания на ровном месте.
    """
    global INTERRUPTED
    samples, failures = [], 0
    for i in range(n):
        t0 = time.perf_counter()
        try:
            r = one_request(session, base, op, i, objects)
            ms = (time.perf_counter() - t0) * 1000
            if r.status_code >= 500:
                failures += 1
                print(f"      {label}{i + 1}/{n}  отказ {r.status_code}: "
                      f"{r.text[:60]}", flush=True)
                continue
            samples.append(ms)
            print(f"      {label}{i + 1}/{n}  {ms:.0f} мс", flush=True)
        except KeyboardInterrupt:
            INTERRUPTED = True
            print("      прервано пользователем", flush=True)
            return samples, failures
        except Exception as exc:
            failures += 1
            print(f"      {label}{i + 1}/{n}  отказ: {type(exc).__name__}",
                  flush=True)
    return samples, failures


def cleanup_drafts():
    """Удаляет служебные записи, созданные при замере создания черновика.

    Без этого каждый следующий объём измерялся бы на раздутой таблице,
    и объёмы перестали бы соответствовать заявленным.
    """
    try:
        from db import connect
        with connect() as conn:
            with conn.cursor() as cur:
                cur.execute("delete from rntd_object where title = %s", (MARKER,))
                n = cur.rowcount
            conn.commit()
        return n
    except BaseException:
        # BaseException, а не Exception: db.py при отсутствии .env
        # завершает работу через SystemExit, и замеры не должны из-за этого
        # обрываться на первом же объёме
        return None


def prepare_volume(vol, skip=False):
    """Готовит набор нужного объёма перед замерами.

    Файл fill_<vol>.sql отправляется в базу из Python: по сети уходит около
    10 КБ текста, а строки создаёт сама база через generate_series. Панель
    Supabase для этого не нужна.

    Если загрузка не удалась, работа останавливается с понятным сообщением,
    а не переходит в ручной режим: панель Supabase может быть недоступна,
    и тогда ожидание Enter просто повесило бы прогон.
    """
    print(f"\n=== Объём {vol} объектов ===")
    if skip:
        print("   загрузка пропущена, замеряю текущее состояние базы")
        return

    from load_fill import load_volume
    try:
        n = load_volume(vol)
    except ConnectionError:
        # Нет связи с базой. Без данных мерить нечего, но падать трассировкой
        # здесь незачем: load_fill уже объяснил, что ответил сервер.
        raise SystemExit(f"\nЗагрузка не удалась, замеры остановлены.\n"
                         f"Проверьте канал: python check_net.py")
    if n != vol:
        raise SystemExit(
            f"В базе {n} объектов вместо {vol}. Замеры на таком наборе "
            f"не имеют смысла.\nПрогоните отдельно: python load_fill.py {vol}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--volumes", default="100,1000,5000,10000")
    ap.add_argument("--n", type=int, default=100,
                    help="замеров на операцию (по умолчанию 100)")
    ap.add_argument("--version", action="version", version=BUILD)
    ap.add_argument("--yes", action="store_true",
                    help="не загружать данные (замерять то, что уже в базе)")
    a = ap.parse_args()

    volumes = [int(x) for x in a.volumes.split(",")]
    Path("results").mkdir(exist_ok=True)
    session = requests.Session()

    # Проверка, что приложение поднято и отвечает на список
    try:
        r = session.get(f"{a.base_url}/objects", params={"limit": 1}, timeout=120)
    except Exception as exc:
        raise SystemExit(
            f"Сервер {a.base_url} не отвечает: {exc}\n"
            "Запустите его в отдельном окне: "
            "cd C:\\rntd-exp; python -m uvicorn api:app --port 8000")
    if r.status_code >= 500:
        raise SystemExit(
            f"Сервер отвечает ошибкой {r.status_code}: {r.text[:200]}\n"
            "Замеры на нерабочем API смысла не имеют.")

    try:
        build = session.get(f"{a.base_url}/health", timeout=15).json().get("build")
        print(f"Сборка сервера: {build}")
    except Exception:
        pass
    print(f"Операций: {len(READ_OPS) + 1}, замеров на операцию: {a.n}")
    print(f"Объёмы: {volumes}")

    requests_total = len(volumes) * (len(READ_OPS) * (min(10, a.n) + a.n) + a.n)
    print("")
    print(f"   запросов всего: {requests_total}. Каждый печатается сразу,")
    print(f"   поэтому тишины дольше одного запроса не будет.")
    print(f"   При отказе один запрос может ждать до 60 с - это не зависание.")

    rows = []
    for vol in volumes:
        prepare_volume(vol, skip=a.yes)

        print("")
        print("   прогрев (в результат не идёт):")
        for op in READ_OPS:
            measure(session, a.base_url, op, vol, min(10, a.n),
                    label=f"{op[:18]:<19}")
            if INTERRUPTED:
                break
        if INTERRUPTED:
            break

        print("")
        print("   замеры:")
        for op in READ_OPS:
            if INTERRUPTED:
                break
            samples, failures = measure(session, a.base_url, op, vol, a.n,
                                        label=f"{op[:18]:<19}")
            if not samples:
                print(f"   {op:<22} все запросы отказали")
                continue
            rows.append({
                "operation": op, "volume": vol, "n": len(samples),
                "failures": failures,
                "p50_ms": round(pct(samples, 50), 1),
                "p95_ms": round(pct(samples, 95), 1),
                "p99_ms": round(pct(samples, 99), 1),
                "cv": round(statistics.pstdev(samples) / statistics.mean(samples), 3),
            })
            print(f"   {op:<22} p50={rows[-1]['p50_ms']:>7} "
                  f"p95={rows[-1]['p95_ms']:>7} p99={rows[-1]['p99_ms']:>7} "
                  f"CV={rows[-1]['cv']} отказов={failures}")

        # создание - последним, затем чистим за собой
        if INTERRUPTED:
            break
        samples, failures = measure(session, a.base_url, WRITE_OP, vol, a.n,
                                    label=f"{WRITE_OP[:18]:<19}")
        if samples:
            rows.append({
                "operation": WRITE_OP, "volume": vol, "n": len(samples),
                "failures": failures,
                "p50_ms": round(pct(samples, 50), 1),
                "p95_ms": round(pct(samples, 95), 1),
                "p99_ms": round(pct(samples, 99), 1),
                "cv": round(statistics.pstdev(samples) / statistics.mean(samples), 3),
            })
            print(f"   {WRITE_OP:<22} p50={rows[-1]['p50_ms']:>7} "
                  f"p95={rows[-1]['p95_ms']:>7} p99={rows[-1]['p99_ms']:>7} "
                  f"CV={rows[-1]['cv']} отказов={failures}")
        removed = cleanup_drafts()
        if removed is not None:
            print(f"   служебных записей удалено: {removed}")

    if not rows:
        if INTERRUPTED:
            print("")
            print("   Прервано до первого итога: сохранять нечего.")
            print("   Запустите снова.")
            raise SystemExit(130)
        raise SystemExit("Ни одного замера не выполнено.")

    out = Path("results") / "e1.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()), delimiter=";")
        w.writeheader()
        w.writerows(rows)

    if INTERRUPTED:
        print("")
        print("=" * 74)
        print("ЗАМЕР ПРЕРВАН - СОХРАНЕНО ЧАСТИЧНО")
        print("=" * 74)
        print(f"   строк сохранено: {len(rows)}")
        print(f"   файл: {out.resolve()}")
        print("")
        print("   Для отчёта этого мало: ряды с разным набором операций")
        print("   сравнивать нельзя. Запустите заново и дайте дойти до конца -")
        print("   теперь каждый запрос виден на экране.")
        raise SystemExit(130)

    print("\n" + "=" * 74)
    print("СВОДКА (мс)")
    print("=" * 74)
    print(f"{'Операция':<24}{'Объём':>8}{'p50':>9}{'p95':>9}{'p99':>9}{'отказов':>9}")
    for r in rows:
        print(f"{r['operation']:<24}{r['volume']:>8}{r['p50_ms']:>9}"
              f"{r['p95_ms']:>9}{r['p99_ms']:>9}{r['failures']:>9}")
    print("=" * 74)
    print(f"Файл для отчёта: {out.resolve()}")
    print("Пришлите сводку - проверю цифры до того, как вы перенесёте их в отчёт.")


if __name__ == "__main__":
    main()
