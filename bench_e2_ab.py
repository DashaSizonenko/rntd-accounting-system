
# -*- coding: utf-8 -*-
import sys, os, time, statistics, json
sys.path.insert(0, ".")

url = [l.strip().split("=",1)[1] for l in open(".env", encoding="utf-8")
       if l.strip().startswith("DATABASE_URL")][0]
url = url.replace(":6543/", ":5432/")   # session pooler, чтобы сравнение было чистым
os.environ["DATABASE_URL"] = url

import psycopg, db

OPS = [
    ("Просмотр списка",     "select id, reg_number, title, status from rntd_object order by id limit 20"),
    ("Получение карточки",  "select o.id, o.title, a.full_name from rntd_object o "
                            "left join object_author oa on oa.object_id=o.id "
                            "left join author a on a.id=oa.author_id where o.id=%s"),
    ("Поиск",               "select id, title from rntd_object where title ilike %s limit 20"),
    ("Задание на отчёт",    "select count(*) from rntd_object where status=%s"),
    ("Создание черновика",  "select nextval('rntd_object_id_seq')"),
]
ARGS = {0:None, 1:(1,), 2:("%система%",), 3:("registered",), 4:None}

def run_one(sql, args, reuse):
    t = time.perf_counter()
    if reuse:
        rows = db.fetch_all(sql, args)
    else:
        with psycopg.connect(url, connect_timeout=15, prepare_threshold=None,
                             options="-c statement_timeout=20000") as c:
            with c.cursor() as cur:
                cur.execute(sql, args)
                rows = cur.fetchall() if cur.description else []
    return (time.perf_counter()-t)*1000, len(rows)

def pct(v, p):
    v = sorted(v); k = max(0, min(len(v)-1, int(round(p/100*(len(v)-1)))))
    return v[k]

N = 5
results = {}
for reuse in (False, True):
    label = "reuse" if reuse else "direct"
    db.close_pool()
    results[label] = {}
    for i, (name, sql) in enumerate(OPS):
        times = []
        for _ in range(N):
            ms, n = run_one(sql, ARGS[i], reuse)
            times.append(ms)
        results[label][name] = {
            "p50": round(statistics.median(times), 1),
            "p95": round(pct(times, 95), 1),
            "cv":  round(statistics.stdev(times)/statistics.mean(times)*100, 1) if len(times)>1 else 0.0,
            "n": len(times),
        }
    db.close_pool()

print(json.dumps(results, ensure_ascii=False, indent=1))
json.dump(results, open("results/e2.csv","w"), ensure_ascii=False, indent=1)
