# -*- coding: utf-8 -*-
"""Серия Э3. Время подготовки отчётов.

Запуск:
    python bench_e3.py                    # базовые измерения (без нагрузки)
    python bench_e3.py --from-db          # из БД: отчёты, созданные под нагрузкой
Результат: results/e3.csv
"""
import argparse
import csv
import sys
import time
from pathlib import Path

import requests

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def median(v):
    v = sorted(v)
    m = len(v) // 2
    return v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2


def wait_report(session, base, rid, timeout=600):
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        r = session.get(f"{base}/reports/{rid}").json()
        if r["state"] in ("done", "failed"):
            return time.perf_counter() - t0, r
        time.sleep(0.3)
    raise TimeoutError(f"задание {rid} не завершилось за {timeout} с")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--volumes", default="100,1000,10000")
    ap.add_argument("--formats", default="pdf,xlsx,json,xml")
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--from-db", action="store_true")
    a = ap.parse_args()
    Path("results").mkdir(exist_ok=True)
    session = requests.Session()

    if a.from_db:
        from db import query
        rows = query("""
            select format,
                   count(*) as n,
                   round(percentile_cont(0.5) within group
                         (order by extract(epoch from (generated_at - created_at)))::numeric, 1) as p50_s,
                   round(percentile_cont(0.95) within group
                         (order by extract(epoch from (generated_at - created_at)))::numeric, 1) as p95_s
            from report
            where state = 'done' and generated_at is not null
            group by format order by format
        """)
        print("Отчёты, сформированные под нагрузкой (из таблицы report):")
        for r in rows:
            print(f"  {r['format']:<5} n={r['n']:<4} p50={r['p50_s']} с  "
                  f"p95={r['p95_s']} с")
        return

    recs = []
    for vol in [int(x) for x in a.volumes.split(",")]:
        for fmt in a.formats.split(","):
            times, server = [], []
            for k in range(a.repeats):
                t0 = time.perf_counter()
                r = session.post(f"{a.base_url}/reports",
                                 json={"type": "objects", "format": fmt,
                                       "limit": vol})
                accept_ms = (time.perf_counter() - t0) * 1000
                rid = r.json()["id"]
                cl, info = wait_report(session, a.base_url, rid)
                times.append(cl)
                server.append(info.get("seconds") or 0)
                print(f"  {fmt:<5} {vol:>6} записей  повтор {k+1}: "
                      f"{cl:6.1f} с (сервер {server[-1]:.1f}); приём {accept_ms:.0f} мс")
                recs.append({"format": fmt, "volume": vol, "repeat": k + 1,
                             "accept_ms": round(accept_ms, 1),
                             "client_s": round(cl, 2),
                             "server_s": round(float(server[-1]), 2)})
            print(f"  -> {fmt:<5} {vol:>6}: медиана {median(times):.1f} с")

    with open("results/e3.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(recs[0].keys()))
        w.writeheader()
        w.writerows(recs)
    print("\nГотово: results/e3.csv")


if __name__ == "__main__":
    main()
