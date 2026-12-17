# -*- coding: utf-8 -*-
"""Оба плеча замера одной командой. Проверяет базу ДО замера.

    python ab_run.py --probe                 # только диагностика, без замера
    python ab_run.py --volumes 100 --n 5     # полный прогон

Что нового в 1.1 по сравнению с 1.0

  1. Проверка до замера. После запуска сервера скрипт делает пробный
     запрос к списку. Если тот отвечает отказом, замер не начинается:
     прогон по мёртвой базе даёт восемьдесят отказов и ноль цифр.
  2. Полный текст ошибки. В 1.0 тело ответа обрезалось до 50 символов,
     и причина отказа была не видна. Теперь печатается целиком.
  3. Уборка соединений перед стартом. Ветка "до" открывает соединение на
     каждый запрос; если от прошлых прогонов у пулера висят старые, новый
     получает отказ. Это отдельный шаг, а не сноска.
  4. Диагностика окружения: адрес базы без пароля, предел соединений,
     сборка сервера.

Каждый запрос печатается сразу. Оба плеча вместе - 3-5 минут на канале
до eu-west-1. Прерывать не нужно: CTRL+C гасит сервер и сохраняет то,
что успели, в results/ab_partial.csv.
"""

import argparse
import csv
import os
import re
import socket
import statistics
import subprocess
import sys
import time
from pathlib import Path

import requests

BUILD = "ab_run 1.4"
HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
HOST = "127.0.0.1"
PORT = 8000
BASE = f"http://{HOST}:{PORT}"
LOG = HERE / "server.log"
MARKER = "Измерение Э1, служебная запись"

READ_OPS = ["Просмотр списка", "Получение карточки", "Поиск",
            "Задание на отчёт"]
WRITE_OP = "Создание черновика"

INTERRUPTED = False
DBDOWN = False          # база перестала отвечать: серия отказов подряд
CONSEC_FAIL = 0
PORT_NOTE_SHOWN = False
MAX_CONSEC = 5          # столько отказов подряд считаем обвалом


def say(*parts):
    """Печатает строку. Принимает любое число частей.

    Раньше здесь стоял один параметр, и вызов say("текст", имя) ронял
    программу с TypeError уже после того, как прогон закончился: цифры
    были сняты, а скрипт падал на последней строке отчёта. Теперь такой
    вызов просто склеивает части.
    """
    text = " ".join(str(x) for x in parts) if parts else ""
    print(text, flush=True)


def pct(values, p):
    v = sorted(values)
    k = (len(v) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


# --------------------------------------------------------------- окружение

def dsn_info():
    """Разбирает .env: адрес базы без пароля. Пароль в отчёт не попадает."""
    env = HERE / ".env"
    if not env.exists():
        return None
    url = ""
    for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line.startswith("DATABASE_URL="):
            url = line.partition("=")[2].strip().strip('"').strip("'")
            break
    if not url:
        return None

    rest = url.split("://", 1)[-1]
    creds, _, tail = rest.partition("@")
    user = creds.split(":", 1)[0]
    hostport, _, dbname = tail.partition("/")
    host, _, port = hostport.partition(":")
    dbname = dbname.split("?", 1)[0]
    query = tail.split("?", 1)[1] if "?" in tail else ""
    return {
        "user": user,
        "host": host,
        "port": port or "5432",
        "db": dbname or "?",
        "query": query,
        "raw": url,
    }


POOLER = "pooler.supabase.com"
SESSION_PORT = "5432"
TRANSACTION_PORT = "6543"


def force_port_dsn(info):
    """Адрес с исправленным портом, если .env указывает на session-режим.

    Зачем это здесь. db.py берёт адрес как os.getenv("DATABASE_URL"), а
    load_dotenv() по умолчанию НЕ перезаписывает уже заданные переменные
    окружения. Значит достаточно передать исправленный адрес дочернему
    процессу сервера - и можно мерить, ничего не правя в .env руками.

    Возвращает (адрес, пояснение) либо (None, None), если править нечего.
    """
    if not info:
        return None, None
    raw = info.get("raw") or ""
    if POOLER not in (info.get("host") or ""):
        return None, None
    if info.get("port") != SESSION_PORT:
        return None, None
    rest, sep, tail = raw.rpartition("://")
    creds, at, hostpart = tail.rpartition("@")
    if not at:
        return None, None
    host, colon, portpart = hostpart.partition(":")
    if not colon or not portpart.startswith(SESSION_PORT):
        return None, None
    fixed_tail = host + ":" + portpart.replace(SESSION_PORT, TRANSACTION_PORT, 1)
    fixed = rest + sep + creds + at + fixed_tail
    return fixed, (f"порт {SESSION_PORT} в .env заменён на {TRANSACTION_PORT} "
                   f"только для запуска сервера")


def say_dsn(info):
    if not info:
        say("   .env не найден или в нём нет DATABASE_URL")
        return
    say(f"   адрес базы: {info['user']}@{info['host']}:{info['port']}"
        f"/{info['db']}")
    if info["query"]:
        say(f"   параметры:  {info['query']}")
    host = info["host"]
    if "pooler.supabase.com" not in host:
        return
    say("   это пулер Supavisor. Предел соединений у него общий на весь")
    say("   проект и считается по уже открытым, а не по закрытым.")
    port = info["port"]
    if port == "6543":
        say("   порт 6543 - transaction-режим. Соединение отдаётся на одну")
        say("   транзакцию и забирается обратно, поэтому предел держится")
        say("   долго. На этот режим и рассчитан db.py.")
    elif port == "5432":
        say("")
        say("   ВНИМАНИЕ: порт 5432 на пулере - это session-режим, а не")
        say("   transaction. Разница для замера решающая.")
        say("")
        say("   В session-режиме пулер выделяет серверное соединение на всё")
        say("   время жизни клиентского и не забирает его между запросами.")
        say("   Предел таких соединений у проекта маленький - единицы-десятки,")
        say("   и он выбирается за первый же десяток запросов. Ветка \"до\"")
        say("   открывает соединение на каждый запрос, поэтому уже на прогреве")
        say("   слоты кончаются, и дальше идут отказы подряд - ровно то, что")
        say("   видно на экране.")
        say("")
        say("   db.py рассчитан на 6543. Сверьте порт с панелью Supabase:")
        say("   проект -> Connect -> Transaction pooler. Номер порта в")
        say("   Connection parameters - самый надёжный источник.")
    else:
        say(f"   порт {port} - не 6543 и не 5432, сверьте с панелью Supabase")


def pooler_port(info):
    """Вернуть порт пулера или None, если база не через пулер."""
    if not info or "pooler.supabase.com" not in info["host"]:
        return None
    return info["port"]


def tcp_check(info):
    """Доходит ли TCP до адреса базы. Отдельно от psycopg: если сокет
    открывается, а драйвер падает - дело не в канале."""
    if not info:
        return
    port = int(info["port"])
    t0 = time.perf_counter()
    try:
        with socket.create_connection((info["host"], port), timeout=10):
            ms = (time.perf_counter() - t0) * 1000
            say(f"   TCP до базы: открыт за {ms:.0f} мс")
    except Exception as exc:
        ms = (time.perf_counter() - t0) * 1000
        say(f"   TCP до базы: НЕ открылся за {ms:.0f} мс - "
            f"{type(exc).__name__}: {exc}")


def direct_check(info):
    """Прямое подключение psycopg и select 1, без сервера.
    Печатает полный текст исключения - в нём и лежит причина."""
    if not info:
        return
    try:
        import psycopg
    except Exception as exc:
        say(f"   psycopg не импортируется: {type(exc).__name__}: {exc}")
        return
    say("")
    say("   прямое подключение (без сервера):")
    for attempt in (1, 2):
        t0 = time.perf_counter()
        try:
            conn = psycopg.connect(
                info["raw"], connect_timeout=15,
                prepare_threshold=None)
            ms = (time.perf_counter() - t0) * 1000
            try:
                with conn.cursor() as cur:
                    cur.execute("select count(*) as n from rntd_object")
                    n = cur.fetchone()[0]
                say(f"      попытка {attempt}: подключился за {ms:.0f} мс, "
                    f"строк в таблице: {n}")
            finally:
                conn.close()
            return
        except Exception as exc:
            ms = (time.perf_counter() - t0) * 1000
            say(f"      попытка {attempt}: ОТКАЗ за {ms:.0f} мс")
            say(f"         {type(exc).__name__}: {exc}")
    say("")
    say("   Подключиться не удалось. Сверьте адрес в .env с панелью Supabase:")
    say("   проект -> Connect -> Connection parameters. Если хост или порт")
    say("   изменились, старый адрес будет отказывать так же.")


# -------------------------------------------------------------------- порт

def port_busy(port=PORT):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((HOST, port)) == 0


def listener_pids(port=PORT):
    """PID процессов, которые слушают порт.

    Раньше здесь разбирался весь вывод ss подряд, и в список попадали
    числа из колонок очереди: 100, 200, 2048, 4096, 5. Скрипт пытался
    снять их как процессы - это могло убить чужие программы. Теперь
    берутся только явные pid=NNN, а PID 0, 1 и собственный пропускаются.
    """
    pids = set()
    if sys.platform == "win32":
        try:
            out = subprocess.run(["netstat", "-ano"], capture_output=True,
                                 text=True, errors="replace").stdout
            for line in out.splitlines():
                if "LISTENING" not in line.upper() or f":{port}" not in line:
                    continue
                tail = line.split()[-1]
                if tail.isdigit():
                    pids.add(tail)
        except Exception:
            pass
    else:
        # lsof отдаёт ровно PID, по одному в строке
        try:
            out = subprocess.run(
                ["lsof", "-ti", f"tcp:{port}", "-sTCP:LISTEN"],
                capture_output=True, text=True, errors="replace").stdout
            for line in out.splitlines():
                line = line.strip()
                if line.isdigit():
                    pids.add(line)
        except Exception:
            pass
        if not pids:
            # ss: только явные pid=NNN внутри users:(("uvicorn",pid=123,fd=4))
            try:
                out = subprocess.run(["ss", "-ltnp"], capture_output=True,
                                     text=True, errors="replace").stdout
                for line in out.splitlines():
                    if f":{port}" not in line:
                        continue
                    pids.update(re.findall(r"pid=(\d+)", line))
            except Exception:
                pass

    unsafe = {"0", "1", str(os.getpid())}
    return {p for p in pids if p not in unsafe}


def free_port(port=PORT):
    if not port_busy(port):
        say(f"   порт {port} свободен")
        return True
    pids = listener_pids(port)
    if pids:
        say(f"   порт {port} занят: процесс {', '.join(sorted(pids))} - снимаю")
        for pid in pids:
            try:
                if sys.platform == "win32":
                    subprocess.run(["taskkill", "/F", "/PID", pid],
                                   capture_output=True)
                else:
                    subprocess.run(["kill", "-9", pid], capture_output=True)
            except Exception:
                pass
    for _ in range(15):
        if not port_busy(port):
            say(f"   порт {port} освобождён")
            return True
        time.sleep(0.3)
    say(f"   порт {port} всё ещё занят. Закройте окно с uvicorn вручную.")
    return False


# ------------------------------------------------------------------ сервер

def log_ready():
    """Готов ли сервер по своему логу.

    Ждать /health при мёртвой базе нельзя: обработчик держит запрос до
    DB_DEADLINE (30 с) и только потом отвечает 503. Два таких ожидания
    съедают весь бюджет запуска, и причина отказа остаётся невидимой.
    Поэтому готовность берём из лога, а базу проверяем отдельно.
    """
    if not LOG.exists():
        return False
    text = LOG.read_text(encoding="utf-8", errors="replace")
    return ("Application startup complete" in text
            or "Uvicorn running on" in text)


def start_server(tries=2):
    """Поднимает сервер. Порт могут занять между проверкой и запуском -
    тогда повторяем один раз, предварительно освободив его."""
    for attempt in range(1, tries + 1):
        proc = _start_once()
        if proc is not None:
            return proc
        if attempt < tries and LOG.exists():
            text = LOG.read_text(encoding="utf-8", errors="replace")
            if "address already in use" in text:
                say("   порт заняли между проверкой и запуском - повторяю")
                free_port()
                time.sleep(0.5)
                continue
        return None
    return None


def _start_once():
    global PORT_NOTE_SHOWN
    log = open(LOG, "w", encoding="utf-8", errors="replace")
    env = dict(os.environ)
    fixed, note = force_port_dsn(dsn_info())
    if fixed:
        env["DATABASE_URL"] = fixed
        if not PORT_NOTE_SHOWN:
            say("   " + note)
            PORT_NOTE_SHOWN = True
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "api:app",
         "--host", HOST, "--port", str(PORT)],
        cwd=str(HERE), stdout=log, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL, env=env,
    )
    deadline = time.time() + 60
    while time.time() < deadline:
        if proc.poll() is not None:
            say("   сервер завершился сразу после старта")
            say_tail()
            return None
        if log_ready():
            build = "?"
            try:
                r = requests.get(f"{BASE}/health", timeout=5)
                if r.status_code == 200:
                    try:
                        build = r.json().get("build", "?")
                    except Exception:
                        build = "?"
                    say(f"   сервер готов: сборка {build}")
                else:
                    say(f"   сервер поднят, /health отвечает {r.status_code} - "
                        f"база не в порядке, сейчас разберёмся")
            except Exception:
                say("   сервер поднят, /health пока не ответил - "
                    "база не в порядке, сейчас разберёмся")
            return proc
        time.sleep(0.3)
    say("   сервер не поднялся за 60 с")
    say_tail()
    return None


def stop_server(proc):
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=10)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    for _ in range(10):
        if not port_busy(PORT):
            break
        time.sleep(0.2)


def say_tail(lines=20):
    if not LOG.exists():
        return
    text = LOG.read_text(encoding="utf-8", errors="replace").splitlines()
    say("")
    say("   последние строки server.log:")
    for line in text[-lines:]:
        say(f"      {line[:120]}")


# --------------------------------------------------------------- проверка

def preflight(session, tries=3):
    """Пробный запрос к списку до начала замера.

    Замер по мёртвой базе даёт восемьдесят отказов и ни одной цифры,
    поэтому проверяем сразу и останавливаемся с объяснением.
    """
    say("")
    say("   проверка базы через сервер:")
    for attempt in range(1, tries + 1):
        t0 = time.perf_counter()
        try:
            r = session.get(f"{BASE}/objects",
                            params={"limit": 1}, timeout=120)
            ms = (time.perf_counter() - t0) * 1000
        except Exception as exc:
            say(f"      попытка {attempt}: {type(exc).__name__}: {exc}")
            if attempt < tries:
                time.sleep(2)
            continue

        if r.status_code == 200:
            say(f"      попытка {attempt}: 200 за {ms:.0f} мс - база отвечает")
            if ms > 3000:
                say("")
                say(f"   Первый запрос занял {ms / 1000:.1f} с. Это не работа "
                    f"базы:")
                say("   сам запрос по сотне строк идёт единицы миллисекунд.")
                say(f"   Столько стоит ОТКРЫТИЕ соединения, причём db.py")
                say("   повторяет connect до двух раз с connect_timeout = 6 с,")
                say("   значит пулер отдаёт слот не с первой попытки.")
                port = (dsn_info() or {}).get("port", "?")
                say(f"   Порт в адресе: {port}. Полный разбор числа -")
                say("   командой: python fix_env.py")
            return True

        say(f"      попытка {attempt}: {r.status_code} за {ms:.0f} мс")
        say(f"      {r.text[:500]}")
        if attempt < tries:
            time.sleep(2)

    say("")
    say("   База не отдаёт данные. Замер отменён: на нерабочей базе он даст")
    say("   отказы вместо цифр. Вероятные причины, по убыванию:")
    say("")
    say("      1. пулер упёрся в предел соединений - старые висят после")
    say("         прежних прогонов. Лечится уборкой:")
    say("            python cleanup_connections.py --kill")
    say("      2. адрес в .env устарел - сверьте с панелью Supabase")
    say("      3. канал не уложился в connect_timeout = 6 с")
    say("")
    say("   Что именно верно, покажет диагностика:")
    say("      python ab_run.py --probe")
    return False


def probe():
    """Диагностика без замера: адрес, сокет, прямой драйвер, сервер."""
    say("=" * 74)
    say("ДИАГНОСТИКА БАЗЫ - БЕЗ ЗАМЕРА")
    say("=" * 74)
    say(f"   сборка: {BUILD}")

    info = dsn_info()
    say("")
    say("1. Адрес из .env")
    say_dsn(info)

    say("")
    say("2. Сокет до базы")
    tcp_check(info)

    say("")
    say("3. Драйвер напрямую")
    direct_check(info)

    say("")
    say("4. Сервер и запрос через него")
    repair_pair()
    if not free_port():
        return 1
    proc = start_server()
    if proc is None:
        return 1
    session = requests.Session()
    ok = False
    try:
        ok = preflight(session, tries=2)
        if not ok:
            say("")
            say("   Что в это время писал сервер:")
            say_tail()
    finally:
        session.close()
        stop_server(proc)
        say("")
        say("   сервер погашен, порт освобождён")

    say("")
    say("=" * 74)
    if ok:
        say("ИТОГ: база работает, можно запускать замер.")
        say("   python ab_run.py --volumes 100 --n 5")
        return 0
    say("ИТОГ: база не отвечает, замер запускать нельзя.")
    say("   Пришлите вывод выше - в нём причина.")
    return 1


# ------------------------------------------------------------ один запрос

def one_request(session, op, i, objects):
    if op == "Просмотр списка":
        return session.get(f"{BASE}/objects",
                           params={"limit": 50, "offset": 0}, timeout=120)
    if op == "Получение карточки":
        oid = (i * 7) % max(objects, 1) + 1
        return session.get(f"{BASE}/objects/{oid}", timeout=120)
    if op == "Поиск":
        return session.get(f"{BASE}/objects",
                           params={"q": "система", "limit": 50}, timeout=120)
    if op == "Задание на отчёт":
        return session.post(f"{BASE}/reports", timeout=120,
                            json={"type": "objects", "format": "json",
                                  "limit": 10})
    return session.post(f"{BASE}/objects", timeout=120, json={
        "title": MARKER, "object_type": "software",
        "department": "Кафедра ИТ"})


def measure(session, op, objects, n, label):
    """Времена в мс и число отказов. Каждый запрос печатается сразу.

    Серия отказов подряд означает, что база перестала отвечать. Продолжать
    тогда бессмысленно: восемьдесят отказов не дадут ни одной цифры, зато
    съедят минуты. После MAX_CONSEC отказов подряд поднимается DBDOWN, и
    плечо останавливается само, с объяснением.
    """
    global INTERRUPTED, DBDOWN, CONSEC_FAIL
    samples, failures = [], 0
    for i in range(n):
        if DBDOWN:
            return samples, failures
        t0 = time.perf_counter()
        try:
            r = one_request(session, op, i, objects)
            ms = (time.perf_counter() - t0) * 1000
            if r.status_code >= 500:
                failures += 1
                CONSEC_FAIL += 1
                print(f"      {label}{i + 1}/{n}  отказ {r.status_code} "
                      f"за {ms:.0f} мс: {r.text[:300]}", flush=True)
                if CONSEC_FAIL >= MAX_CONSEC:
                    DBDOWN = True
                    print(f"      --- {CONSEC_FAIL} отказов подряд: база не "
                          f"отвечает, останавливаю", flush=True)
                    return samples, failures
                continue
            CONSEC_FAIL = 0
            samples.append(ms)
            print(f"      {label}{i + 1}/{n}  {ms:.0f} мс", flush=True)
        except KeyboardInterrupt:
            INTERRUPTED = True
            print("      прервано пользователем", flush=True)
            return samples, failures
        except Exception as exc:
            failures += 1
            CONSEC_FAIL += 1
            print(f"      {label}{i + 1}/{n}  отказ: "
                  f"{type(exc).__name__}: {exc}", flush=True)
            if CONSEC_FAIL >= MAX_CONSEC:
                DBDOWN = True
                print(f"      --- {CONSEC_FAIL} отказов подряд: база не "
                      f"отвечает, останавливаю", flush=True)
                return samples, failures
    return samples, failures


def cleanup_drafts():
    try:
        import psycopg
    except Exception:
        return None
    info = dsn_info()
    if not info:
        return None
    try:
        conn = psycopg.connect(info["raw"], connect_timeout=20,
                               autocommit=True, prepare_threshold=None)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "delete from rntd_object where title = '" +
                    MARKER.replace("'", "''") + "'")
                return cur.rowcount
        finally:
            conn.close()
    except Exception:
        return None


def row_for(op, vol, samples, failures):
    return {
        "operation": op, "volume": vol, "n": len(samples),
        "failures": failures,
        "p50_ms": round(pct(samples, 50), 1),
        "p95_ms": round(pct(samples, 95), 1),
        "p99_ms": round(pct(samples, 99), 1),
        "cv": round(statistics.pstdev(samples) / statistics.mean(samples), 3),
    }


def save(rows, path):
    if not rows:
        return False
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()), delimiter=";")
        w.writeheader()
        w.writerows(rows)
    return True


# --------------------------------------------------------------- одно плечо

def pair_state():
    """Согласованы ли db.py и api.py между собой.

    Правка добавляет в db.py функцию reads() и переводит на неё api.py.
    Если применить одну половину, сервер падает на импорте:
        ImportError: cannot import name 'reads' from 'db'
    и в замере это выглядит как отказ на ровном месте. Проверяем заранее.
    """
    db, api = HERE / "db.py", HERE / "api.py"
    if not db.exists() or not api.exists():
        return None
    db_text = db.read_text(encoding="utf-8", errors="replace")
    api_text = api.read_text(encoding="utf-8", errors="replace")
    defined = "def reads(" in db_text
    used = "reads()" in api_text
    return defined, used


def repair_pair():
    """Выравнивает пару по копиям .before. Возвращает True, если трогал."""
    defined, used = pair_state() or (None, None)
    if defined is None or defined == used:
        return False
    say("   db.py и api.py рассогласованы: db.py "
        + ("с reads()" if defined else "без reads()") + ", api.py "
        + ("с reads()" if used else "без reads()") + ".")
    say("   Сервер на такой паре падает на импорте. Выравниваю по .before.")
    for name in ("db.py", "api.py"):
        for suffix in (".before", ".bak"):
            src = HERE / (name + suffix)
            if src.exists():
                (HERE / name).write_bytes(src.read_bytes())
                say(f"      {name} <- {name}{suffix}")
                break
    defined2, used2 = pair_state() or (None, None)
    if defined2 == used2:
        say("   пара выровнена")
        return True
    say("   выровнять не удалось: копий .before и .bak нет")
    return False


def one_arm(volumes, n, title, out_path):
    global DBDOWN, CONSEC_FAIL
    DBDOWN = False
    CONSEC_FAIL = 0

    say("")
    say("-" * 74)
    say(title)
    say("-" * 74)

    repair_pair()
    if not free_port():
        return False
    proc = start_server()
    if proc is None:
        return False

    rows = []
    session = requests.Session()
    try:
        if not preflight(session):
            say_tail()
            return False

        say("")
        say(f"   операций: {len(READ_OPS) + 1}, замеров на операцию: {n}")

        for vol in volumes:
            say("")
            say(f"   === объём {vol} ===")

            say("   прогрев:")
            for op in READ_OPS:
                measure(session, op, vol, min(3, n),
                        label=f"{op[:18]:<19}")
                if INTERRUPTED or DBDOWN:
                    break
            if INTERRUPTED or DBDOWN:
                break

            say("   замеры:")
            for op in READ_OPS:
                if INTERRUPTED or DBDOWN:
                    break
                samples, failures = measure(session, op, vol, n,
                                            label=f"{op[:18]:<19}")
                if not samples:
                    say(f"   {op:<22} все запросы отказали")
                    continue
                rows.append(row_for(op, vol, samples, failures))
                r = rows[-1]
                say(f"   {op:<22} p50={r['p50_ms']:>7} p95={r['p95_ms']:>7} "
                    f"p99={r['p99_ms']:>7} отказов={failures}")

            if INTERRUPTED or DBDOWN:
                break

            samples, failures = measure(session, WRITE_OP, vol, n,
                                        label=f"{WRITE_OP[:18]:<19}")
            if samples:
                rows.append(row_for(WRITE_OP, vol, samples, failures))
                r = rows[-1]
                say(f"   {WRITE_OP:<22} p50={r['p50_ms']:>7} "
                    f"p95={r['p95_ms']:>7} p99={r['p99_ms']:>7} "
                    f"отказов={failures}")
            removed = cleanup_drafts()
            if removed is not None:
                say(f"   служебных записей удалено: {removed}")
    finally:
        session.close()
        stop_server(proc)
        say("   сервер погашен, порт освобождён")

    if DBDOWN:
        say("")
        say("-" * 74)
        say(f"БАЗА ПЕРЕСТАЛА ОТВЕЧАТЬ - ПЛЕЧО ОСТАНОВЛЕНО")
        say("-" * 74)
        say(f"   отказов подряд: {CONSEC_FAIL} (порог {MAX_CONSEC})")
        if rows:
            say(f"   успело сняться строк: {len(rows)}")
        say("")
        info = dsn_info()
        port = pooler_port(info)
        if port == "5432":
            say("   Причина на этом стенде почти наверняка в режиме пулера.")
            say("   В .env порт 5432 - это session-режим Supavisor. Он держит")
            say("   соединение за клиентом, предел у проекта маленький, и")
            say("   ветка \"до\" выедает его за один прогрев. Дальше каждое")
            say(f"   открытие висит до connect_timeout и возвращает отказ.")
            say("")
            say("   Что сделать: в .env заменить порт 5432 на 6543")
            say("   (Supabase -> Connect -> Transaction pooler). db.py")
            say("   рассчитан именно на этот режим.")
        elif port == "6543":
            say("   Порт пулера 6543, режим верный. Тогда смотрите предел")
            say("   соединений проекта в панели Supabase и убирайте старые:")
            say("      python cleanup_connections.py --kill")
        else:
            say("   База не через пулер Supabase, значит предел соединений")
            say("   здесь свой. Смотрите её настройку max_connections и то,")
            say("   не висят ли соединения от прошлых прогонов:")
            say("      python cleanup_connections.py")
        return False

    if INTERRUPTED:
        partial = RESULTS / "ab_partial.csv"
        if save(rows, partial):
            say("")
            say("   ЗАМЕР ПРЕРВАН - СОХРАНЕНО ЧАСТИЧНО")
            say(f"   строк: {len(rows)} из {len(volumes) * (len(READ_OPS) + 1)}")
            say(f"   файл: {partial}")
        else:
            say("")
            say("   Прервано до первого итога, сохранять нечего.")
        return False

    if not rows:
        say("   Ни одного замера не выполнено.")
        return False

    save(rows, out_path)
    say("")
    say(f"   сохранено: {out_path}")
    return True


# ---------------------------------------------------------------- сравнение

def read_csv(path):
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        return {r["operation"]: r for r in csv.DictReader(f, delimiter=";")}


def compare(before_path, after_path):
    before, after = read_csv(before_path), read_csv(after_path)
    if not before or not after:
        say("   сравнивать нечего: одного из файлов нет")
        return
    ops = [op for op in before if op in after]
    say("")
    say("=" * 74)
    say("СРАВНЕНИЕ")
    say("=" * 74)
    say(f"   было:  {before_path.name}")
    say(f"   стало: {after_path.name}")
    say("")
    say(f"   {'операция':<24}{'до':>10}{'после':>10}{'изменение':>12}"
        f"{'отказов':>10}")
    say("   " + "-" * 66)
    for op in ops:
        b = float(before[op]["p50_ms"])
        a = float(after[op]["p50_ms"])
        change = "—" if b <= 0 else f"{(a - b) / b * 100:+.0f}%"
        fails = f"{before[op].get('failures', '?')}->{after[op].get('failures', '?')}"
        say(f"   {op:<24}{b:>10.1f}{a:>10.1f}{change:>12}{fails:>10}")
    say("")
    say("   Значения - p50 в миллисекундах. Отрицательное изменение - стало")
    say("   быстрее. Сравнивать можно только эти два ряда: они сняты на одной")
    say("   базе, в одном режиме и подряд.")


def cleanup_flags(script):
    """Какие флаги понимает лежащий рядом cleanup_connections.py.

    Версии этого файла в проекте разные: старые не знают --all и --wait, и
    argparse на них завершается с кодом 2. Выглядело это как "слоты не
    освободились", хотя причина была в лишнем флаге. Поэтому сначала
    спрашиваем у самого скрипта его справку.
    """
    try:
        out = subprocess.run(
            [sys.executable, str(script), "--help"],
            cwd=str(HERE), capture_output=True, text=True, timeout=20,
        ).stdout or ""
    except Exception:
        return []
    flags = []
    if "--kill" in out:
        flags.append("--kill")
    if "--all" in out:
        flags.append("--all")
    elif "--older-than" in out:
        # старые версии не умеют --all: снимаем всё, что старше нуля секунд
        flags += ["--older-than", "0"]
    return flags


def clean_connections():
    """Убирает соединения от прошлых прогонов.

    Ветка "до" открывает соединение на каждый запрос. Если у пулера висят
    старые, они упираются в предел, и новые получают отказ на ровном месте.
    """
    script = HERE / "cleanup_connections.py"
    if not script.exists():
        say("   cleanup_connections.py рядом нет - шаг пропущен")
        return True
    flags = cleanup_flags(script)
    if not flags:
        say("   cleanup_connections.py не отвечает на --help - шаг пропущен")
        return True
    try:
        r = subprocess.run([sys.executable, "cleanup_connections.py"] + flags,
                           cwd=str(HERE), timeout=120)
    except subprocess.TimeoutExpired:
        say("   уборка соединений не уложилась в 2 минуты - иду дальше")
        return False
    if r.returncode == 2:
        say("   уборка соединений завершилась ошибкой разбора аргументов")
        say("   поддерживаются: " + " ".join(flags))
    return r.returncode == 0


# ---------------------------------------------------------------------- вход

def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    ap = argparse.ArgumentParser()
    ap.add_argument("--volumes", default="100")
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--probe", action="store_true",
                    help="только диагностика базы, без замера")
    ap.add_argument("--version", action="version", version=BUILD)
    a = ap.parse_args()

    if a.probe:
        return probe()

    volumes = [int(x) for x in a.volumes.split(",")]
    RESULTS.mkdir(exist_ok=True)
    before = RESULTS / "ab_before.csv"
    after = RESULTS / "ab_after.csv"

    say("=" * 74)
    say("ПЛЕЧО ДО И ПЛЕЧО ПОСЛЕ - ОДНОЙ КОМАНДОЙ")
    say("=" * 74)
    say(f"   сборка: {BUILD}")
    say(f"   объёмы: {volumes}")
    say(f"   замеров на операцию: {a.n}")
    say(f"   файлы: {before.name}, {after.name}")

    for needed in ("fix_roundtrips.py", ".env"):
        if not (HERE / needed).exists():
            say(f"   нет {needed} рядом со скриптом")
            return 1

    say("")
    say("-" * 74)
    say("1. Убираю соединения от прошлых прогонов")
    say("-" * 74)
    clean_connections()

    say("")
    say("-" * 74)
    say("2. Возвращаю простой вариант: соединение на запрос")
    say("-" * 74)
    rc = subprocess.run([sys.executable, "fix_roundtrips.py", "--undo"],
                        cwd=str(HERE)).returncode
    if rc != 0:
        say("   откат не удался - дальше идти нельзя")
        return 1
    repair_pair()

    if not one_arm(volumes, a.n, "3. Замер: плечо ДО", before):
        say("")
        say("   Плечо ДО не снято. Код остался в состоянии ДО - это рабочий")
        say("   вариант, ничего чинить не нужно.")
        say("   Проверьте базу:  python ab_run.py --probe")
        return 130 if INTERRUPTED else 1

    say("")
    say("-" * 74)
    say("4. Правка: одно соединение на несколько чтений")
    say("-" * 74)
    rc = subprocess.run([sys.executable, "fix_roundtrips.py"],
                        cwd=str(HERE)).returncode
    if rc != 0:
        say("   правка не применилась - второго плеча не будет")
        say("   плечо ДО сохранено, вернуть код как было:")
        say("      python fix_roundtrips.py --undo")
        return 1

    if not one_arm(volumes, a.n, "5. Замер: плечо ПОСЛЕ", after):
        say("")
        say(f"   Плечо ДО снято и лежит в {before.name}")
        say("   Плечо ПОСЛЕ не снято. Проверьте базу: python ab_run.py --probe")
        return 130 if INTERRUPTED else 1

    compare(before, after)

    say("")
    say("=" * 74)
    say("Код остался в состоянии ПОСЛЕ (с правкой). Вернуть как было:")
    say("   python fix_roundtrips.py --undo")
    say("=" * 74)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("")
        print("   остановлено пользователем")
        sys.exit(130)
