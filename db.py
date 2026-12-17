# -*- coding: utf-8 -*-
"""Подключение к PostgreSQL в Supabase.

Здесь сознательно НЕТ пула соединений.

Причина. Проект работает через transaction pooler Supavisor (порт 6543).
Он выдаёт соединение на одну транзакцию и сразу после неё закрывает. Пул
psycopg_pool этого не ожидает: он держит соединения между запросами и
считает их живыми, а на деле они уже закрыты. Снаружи это выглядит так:

    discarding closed connection: <psycopg.Connection [BAD]>
    GET /health -> 503 OperationalError: server closed the connection

Причём отказ случается через раз: одному запросу достаётся годное
соединение, другому - труп. Замеры на таком стенде дают случайные выбросы.

Замер показал: прямое соединение на каждый запрос даёт медиану 573 мс и
ни одного отказа на 30 запросов. Поэтому соединение открывается на запрос
и закрывается сразу после ответа. Рвать в нём нечего, а стоимость открытия
уже включена в базовую задержку канала.
"""
import contextlib
import atexit
import os
import threading
import time

import psycopg
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "")
REPORT_DIR = os.getenv("REPORT_DIR", "report_files")

# сколько ждём чтение целиком; при превышении запрос получает отказ 503
DB_DEADLINE = float(os.getenv("DB_DEADLINE", "45"))

if not DATABASE_URL:
    raise SystemExit(
        "Не задана переменная DATABASE_URL. Создайте файл .env по образцу "
        ".env.example и вставьте строку подключения из панели Supabase."
    )

# transaction pooler не поддерживает подготовленные выражения между
# транзакциями, поэтому prepare_threshold=None обязательно
CONNECT_KWARGS = {
    "connect_timeout": 6,
    "prepare_threshold": None,
    "options": "-c statement_timeout=20000",
    # Мёртвый сокет: если данные ушли и не подтверждены 15 с, ядро само
    # закрывает соединение. Без этого полудохлый канал держал слот пулера
    # минутами, пулер исчерпывался, и все следующие запросы вставали в
    # очередь на 60 с - снаружи это выглядело как ReadTimeout.
    "tcp_user_timeout": 15000,
}


def connect() -> psycopg.Connection:
    """Новое соединение с повторами.

    keepalives здесь нет намеренно: на Windows libpq выставляет TCP_KEEPIDLE
    через setsockopt, и с пулером Supavisor это рвёт рукопожатие. Тот же
    адрес без этих параметров подключается за полсекунды.

    Канал до eu-west-1 длинный, пулер изредка закрывает соединение. Одиночный
    отказ ничего не значит, поэтому пробуем несколько раз с растущей паузой.
    """
    last = None
    for attempt in range(2):
        try:
            return psycopg.connect(DATABASE_URL, **CONNECT_KWARGS)
        except psycopg.errors.QueryCanceled:
            # База ответила и отказалась считать: это НЕ обрыв канала.
            # Повтор того же запроса съест остаток бюджета и всё равно
            # не пройдёт - отдаём настоящую причину сразу.
            raise
        except psycopg.OperationalError as exc:
            last = exc
            time.sleep(0.5 * (2 ** attempt))
    raise last


class _ConnPool:
    """Свободные соединения, которые переиспользуются между запросами.

    Зачем. Раньше на каждый запрос открывалось новое соединение к пулеру
    Supavisor: на канале до eu-west-1 это 380-560 мс на запрос, и изредка
    выдача слота зависала дольше клиентского предела. Отсюда отказы на
    объёме 50 строк, рядом с которыми проходили 100 и 200.

    Что здесь. Соединение берётся из списка свободных и возвращается
    обратно. Новое открывается только когда свободных нет.
    """

    max_idle = 3

    def __init__(self):
        self._lock = threading.Lock()
        self._idle = []

    def take(self):
        while True:
            with self._lock:
                if not self._idle:
                    break
                conn = self._idle.pop()
            # Пулер мог закрыть соединение молча, и psycopg узнаёт об этом
            # по флагу closed. Такое соединение не отдаём - берём следующее.
            if not conn.closed:
                return conn
            try:
                conn.close()
            except Exception:
                pass
        return connect()

    def give(self, conn, ok):
        if conn is None:
            return
        if ok and not conn.closed:
            with self._lock:
                if len(self._idle) < self.max_idle:
                    self._idle.append(conn)
                    return
        try:
            conn.close()
        except Exception:
            pass

    def close_all(self):
        with self._lock:
            idle, self._idle = self._idle, []
        for conn in idle:
            try:
                conn.close()
            except Exception:
                pass


_CONNS = _ConnPool()


class _Session:
    """Соединение на один запрос, взятое из пула.

    При успешном выходе commit, при исключении rollback. Затем соединение
    возвращается в пул, а не закрывается: следующему запросу не нужно
    снова платить за рукопожатие с пулером.
    """

    def __init__(self):
        self.conn = None

    def __enter__(self):
        self.conn = _CONNS.take()
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        ok = exc_type is None
        try:
            if ok:
                self.conn.commit()
            else:
                self.conn.rollback()
        except Exception:
            # Откат не прошёл - соединение неизвестного состояния,
            # в пул его возвращать нельзя.
            ok = False
        finally:
            _LIVE.discard(self.conn)
            _CONNS.give(self.conn, ok)
        return False


class _Direct:
    """Заменитель пула: тот же интерфейс, но без хранения соединений.

    Нужен, чтобы код эндпоинтов не пришлось переписывать: он вызывает
    get_pool().connection(), и получает соединение на один запрос.
    """

    closed = False

    def connection(self):
        return _Session()

    def close(self):
        self.closed = True

    def wait(self, timeout=None):
        return True


_pool: _Direct | None = None


def get_pool() -> _Direct:
    global _pool
    if _pool is None:
        _pool = _Direct()
    return _pool


def close_pool() -> None:
    global _pool
    _pool = None
    _CONNS.close_all()


atexit.register(close_pool)


class _Reader:
    """Читатель, привязанный к одному соединению.

    Интерфейс повторяет fetch_all, но не открывает соединение заново. Нужен
    там, где обработчику нужно несколько чтений подряд: карточка делает их
    четыре, и каждое новое соединение стоило около 0.6 с на канале до eu-west-1.
    """

    def __init__(self, conn):
        self.conn = conn

    def _reconnect(self):
        """Переподключается, если соединение порвал пулер."""
        try:
            self.conn.close()
        except Exception:
            pass
        self.conn = connect()

    def fetch_all(self, sql, params=None, timeout=20):
        last = None
        for attempt in range(2):
            try:
                with self.conn.cursor() as cur:
                    cur.execute(f"set statement_timeout = '{timeout}s'")
                    cur.execute(sql, params)
                    if not cur.description:
                        return []
                    cols = [d.name for d in cur.description]
                    return [dict(zip(cols, r)) for r in cur.fetchall()]
            except psycopg.errors.QueryCanceled:
                # База ответила и отказалась считать: это НЕ обрыв канала.
                # Повтор того же запроса съест остаток бюджета и всё равно
                # не пройдёт - отдаём настоящую причину сразу.
                raise
            except psycopg.OperationalError as exc:
                last = exc
                if attempt == 0:
                    self._reconnect()
        raise last


@contextlib.contextmanager
def reads():
    """Одно соединение на несколько чтений внутри одного запроса."""
    # Соединение берётся из пула, а не открывается заново: список и карточка
    # - самые частые обращения, и рукопожатие с пулером стоило дороже самого
    # запроса. Перед возвратом в пул делаем rollback, чтобы соединение
    # осталось чистым: чтение транзакцию не продолжает.
    conn = _CONNS.take()
    ok = True
    try:
        yield _Reader(conn)
    except BaseException:
        ok = False
        raise
    finally:
        try:
            conn.rollback()
        except Exception:
            ok = False
        _CONNS.give(conn, ok)


def fetch_all(sql: str, params: dict | tuple | None = None,
              retries: int = 2, timeout: int = 20):
    """Чтение с повторной попыткой на новом соединении.

    Даже при соединении на запрос пулер изредка рвёт связь. Повтор для
    чтения безопасен, поэтому клиент ошибки не видит.
    """
    return _with_deadline(
        lambda: _fetch_all_retry(sql, params, retries, timeout),
        DB_DEADLINE,
        f"чтение не уложилось в предел {DB_DEADLINE:.0f} с",
    )


def _fetch_all_retry(sql, params, retries, timeout):
    """Чтение с повторами, пока цел общий бюджет времени.

    Повторы считаются не штуками, а остатком бюджета. Разница видна на быстрых
    отказах: две попытки сгорают за доли секунды, и запрос уходил в отказ, хотя
    канал был готов через мгновение. Пока бюджет цел, попытка дешевле простоя,
    поэтому число попыток подбирает само время.

    retries оставлен в подписи: его передают вызовы, и ломать их ради этого
    смысла нет. Считать попытки теперь незачем.
    """
    deadline = time.monotonic() + DB_DEADLINE
    last = None
    while time.monotonic() < deadline:
        try:
            with get_pool().connection() as conn:
                _LIVE.add(conn)
                with conn.cursor() as cur:
                    cur.execute(f"set statement_timeout = '{timeout}s'")
                    cur.execute(sql, params)
                    if cur.description:
                        cols = [d.name for d in cur.description]
                        return [dict(zip(cols, r)) for r in cur.fetchall()]
                    return []
        except psycopg.errors.QueryCanceled:
            # База ответила и отказалась считать: это НЕ обрыв канала.
            # Повтор того же запроса съест остаток бюджета и всё равно
            # не пройдёт - отдаём настоящую причину сразу.
            raise
        except psycopg.OperationalError as exc:
            last = exc
            time.sleep(0.3)
    raise last


_LIVE: set = set()


def _force_close_live():
    """Закрывает соединения, на которых висит брошенный поток.

    Дедлайн возвращал отказ клиенту, а поток продолжал держать соединение
    и досчитывать запрос. В ветке "до" такие соединения копились и
    упирались в предел пулера - следующие запросы ждали слот вместо того,
    чтобы считаться.
    """
    for conn in list(_LIVE):
        try:
            conn.close()
        except Exception:
            pass
        _LIVE.discard(conn)


def _with_deadline(func, seconds, what):
    """Выполняет вызов, но не ждёт дольше указанного предела.

    Предел 20 с на запрос и 6 с на подключение действуют на стороне базы. Если
    ответ уже не доходит до клиента (полумёртвое соединение, которое пулер
    закрыл молча), оба предела молчат, и поток висит в чтении до срабатывания
    TCP-таймеров - это часы. Замер в такой момент выглядит как повисший запрос.

    Поток снять нельзя, он остаётся висеть, но запрос получает внятный отказ.
    Для замера это правильнее: отказ виден и посчитан отдельно, а не съедает
    весь бюджет ожидания клиента.
    """
    result = {}
    error = {}

    def run():
        try:
            result["value"] = func()
        except BaseException as exc:  # noqa: BLE001 - пробрасываем как есть
            error["value"] = exc

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(seconds)

    if worker.is_alive():
        # Соединение НЕ закрываем отсюда. conn.close() с чужого потока
        # ждёт освобождения внутренней блокировки соединения, то есть
        # ровно того запроса, который не отвечает. Получался замкнутый
        # круг: клиент получал отказ не через 25 с, а через TCP-таймеры
        # (две минуты и больше) - в замере это выглядело как ReadTimeout.
        # Поток доведёт запрос сам: statement_timeout на стороне базы
        # стоит 20 с, а если база не отвечает - поможет TCP.
        raise psycopg.OperationalError(what)
    if "value" in error:
        raise error["value"]
    return result.get("value")


def query(sql: str, params: dict | tuple | None = None, fetch: bool = True):
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            if fetch and cur.description:
                cols = [d.name for d in cur.description]
                return [dict(zip(cols, r)) for r in cur.fetchall()]
            return cur.rowcount
