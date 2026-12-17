# -*- coding: utf-8 -*-
"""Тест стабильности канала до базы: 30 замеров одного простого запроса.

Запуск:  python diag.py

Показывает не среднее, а разброс: сколько запросов уложилось в норму,
сколько пришло с задержкой, был ли максимум. Именно разброс, а не среднее,
объясняет и "висит", и обрывы соединений.
"""
import os
import statistics
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import psycopg
from dotenv import load_dotenv

load_dotenv()
url = os.getenv("DATABASE_URL", "").strip()
host = url.split("@")[-1] if "@" in url else "пусто"
print("Подключение:", host)
print("Порт:", "6543 (transaction pooler)" if ":6543" in host
      else "5432 (session pooler)")
print("=" * 66)

SQL = "select count(*) from rntd_object"
N = 30

print(f"Выполняю {N} запросов подряд, каждое новое соединение:")
samples = []
for i in range(1, N + 1):
    t0 = time.perf_counter()
    try:
        with psycopg.connect(url, connect_timeout=25,
                             prepare_threshold=None) as conn:
            n = conn.execute(SQL).fetchone()[0]
        ms = (time.perf_counter() - t0) * 1000
        samples.append(ms)
        flag = "" if ms < 2000 else "   <- задержка"
        print(f"   {i:>2}. {ms:>8.0f} мс{flag}")
    except Exception as exc:
        print(f"   {i:>2}. ОШИБКА {type(exc).__name__}: "
              f"{str(exc).splitlines()[0][:70]}")

if samples:
    samples.sort()
    print("=" * 66)
    print(f"минимум  {samples[0]:>8.0f} мс")
    print(f"медиана  {statistics.median(samples):>8.0f} мс")
    print(f"максимум {samples[-1]:>8.0f} мс")
    slow = [x for x in samples if x > 2000]
    print(f"дольше 2 секунд: {len(slow)} из {len(samples)}")
    print()
    if len(slow) > 3:
        print("Канал нестабилен. Для замеров времени отклика это критично:")
        print("разброс в десятки раз перекроет эффект от объёма данных.")
        print("Решение - сменить порт в .env на 6543 (transaction pooler).")
    else:
        print("Канал ровный, разброс приемлемый: можно запускать bench_e1.py.")
