# -*- coding: utf-8 -*-
"""REST API лабораторного стенда.

Запуск:  uvicorn api:app --host 127.0.0.1 --port 8000
Документация:  http://127.0.0.1:8000/docs
"""
import time
from typing import Literal

import psycopg
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

import reports
from db import REPORT_DIR, fetch_all, get_pool, reads

app = FastAPI(title="РНТД — лабораторный стенд",
              description="Измеряемые операции: реестр, карточка, создание, отчёты",
              version="1.0.0")

BUILD = "2026-12-fix9"   # метка сборки: видна в ответе /health

ObjectType = Literal["invention", "utility_model", "software", "database", "know_how"]
ObjectStatus = Literal["draft", "review", "registered", "rejected", "archived"]


# --------------------------------------------------------------- модели
class ObjectCreate(BaseModel):
    title: str = Field(min_length=5, max_length=500)
    object_type: ObjectType
    department: str = Field(min_length=2, max_length=120)


class ReportRequest(BaseModel):
    type: Literal["summary", "objects", "payments", "registry"] = "objects"
    format: Literal["pdf", "xlsx", "json", "xml"] = "pdf"
    limit: int = Field(default=100, ge=1, le=10000)
    object_type: ObjectType | None = None
    status: ObjectStatus | None = None


# --------------------------------------------------------------- реестр
@app.exception_handler(psycopg.Error)
def database_error_handler(request: Request, exc: psycopg.Error):
    """Ошибка базы отдаётся текстом, а не глухим 'Internal Server Error'.

    Без этого обработчика любая проблема с запросом видна в браузере как
    500 без подробностей, и причину приходится искать в трассировке uvicorn.
    """
    message = str(exc).strip().splitlines()
    return JSONResponse(status_code=503, content={
        "error": "database_error",
        "type": type(exc).__name__,
        "message": message[0] if message else "нет описания",
        "hint": "подробности в окне uvicorn",
    })


@app.get("/health")
def health():
    fetch_all("select 1 as ok")
    return {"status": "ok", "build": BUILD}


@app.get("/objects")
def list_objects(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    q: str | None = Query(None, max_length=200),
    status: ObjectStatus | None = None,
    object_type: ObjectType | None = None,
    department: str | None = None,
):
    params = {
        "limit": limit, "offset": offset,
        "q_like": f"%{q}%" if q else None,
        "status": status, "object_type": object_type, "department": department,
    }
    where = """
        -- приведение ::text обязательно: без него PostgreSQL не может
        -- определить тип параметра в выражении "<параметр> is null" и
        -- отвечает AmbiguousParameter: could not determine data type.
        -- Внутри комментария нельзя писать образец вида процент-скобка:
        -- psycopg разбирает весь текст запроса и считает его параметром.
        where (%(q_like)s::text is null or title ilike %(q_like)s::text)
          and (%(status)s::text is null or status = %(status)s::text)
          and (%(object_type)s::text is null
               or object_type = %(object_type)s::text)
          and (%(department)s::text is null
               or department = %(department)s::text)
    """
    # Чтение через fetch_all: одна повторная попытка на новом соединении.
    # Пулер Supabase рвёт часть соединений посреди ответа, и без повтора
    # список объектов отдавал 503 на ровном месте.
    # Запрос теперь один, поэтому второе обращение к базе было бы платой
    # за то, что уже пришло. Читаем через одно соединение.
    with reads() as rd:
        items = rd.fetch_all("""
            select id, reg_number, object_type, title, status,
                   protection_state, registered_at, protection_until,
                   department, count(*) over() as _total
            from rntd_object
        """ + where + """
            order by registered_at desc nulls last, id desc
            limit %(limit)s::int offset %(offset)s::int
        """, params)
    total = items[0].pop("_total") if items else 0

    return {"items": items, "total": total, "limit": limit, "offset": offset}


@app.get("/objects/{object_id}")
def get_object(object_id: int):
    """Карточка объекта со связями.

    Все четыре запроса - чтение, поэтому идут через fetch_all: если пулер
    оборвёт соединение, запрос молча повторится на новом. Раньше здесь
    стоял прямой вызов пула, и карточка иногда отдавала 503 на ровном месте.
    """
    # Четыре чтения в одном соединении вместо четырёх соединений подряд.
    with reads() as rd:
        rows = rd.fetch_all("select * from rntd_object where id = %s", (object_id,))
        if not rows:
            raise HTTPException(404, {"code": "OBJECT_NOT_FOUND"})
        obj = rows[0]

        obj["authors"] = [
            {"id": r["id"], "full_name": r["full_name"], "order": r["author_order"]}
            for r in rd.fetch_all("""
                select a.id, a.full_name, oa.author_order
                from object_author oa join author a on a.id = oa.author_id
                where oa.object_id = %s order by oa.author_order
            """, (object_id,))]

        obj["rights_holders"] = [
            {"id": r["id"], "name": r["name"], "share": float(r["share_percent"])}
            for r in rd.fetch_all("""
                select h.id, h.name, orh.share_percent
                from object_rights_holder orh
                join rights_holder h on h.id = orh.rights_holder_id
                where orh.object_id = %s
            """, (object_id,))]

        obj["documents_count"] = rd.fetch_all(
            "select count(*) as n from document where object_id = %s",
            (object_id,))[0]["n"]
    return obj


@app.post("/objects", status_code=201)
def create_object(payload: ObjectCreate):
    """Создание черновика объекта РНТД одним запросом.

    Номер регистрации строится из идентификатора, а идентификатор выдаёт сама
    база. Чтобы не делать два круга «вставка — затем замена номера», значение
    последовательности берётся заранее через nextval, и вся работа уходит базе
    одним оператором: вставка объекта и запись в историю статусов выполняются
    в одном выражении и подтверждаются одним COMMIT.

    Так сделано из-за пулера Supabase: чем больше отдельных запросов в
    транзакции, тем больше шансов, что соединение оборвётся между ними
    («server closed the connection unexpectedly»). Один запрос — один обмен,
    обрыв возможен только целиком.

    Повторы: если соединение всё же оборвалось, запрос повторяется до трёх
    раз. Оговорка — обрыв обычно происходит уже после того, как база применила
    изменения, поэтому повтор может создать вторую строку. Для лабораторного
    стенда это допустимо; при замерах серии Э1 такие строки отбрасываются.
    """
    params = {"t": payload.object_type, "title": payload.title,
              "dep": payload.department}
    sql = """
        with n as (
            select nextval(pg_get_serial_sequence('rntd_object', 'id')) as id
        ), ins as (
            insert into rntd_object (id, reg_number, object_type, title, status,
                                     protection_state, submitted_at, department)
            select n.id,
                   'RU-' || to_char(current_date, 'YYYY') || '-'
                         || lpad(n.id::text, 6, '0'),
                   %(t)s, %(title)s, 'draft', 'none', current_date, %(dep)s
            from n
            returning id, reg_number, status, created_at
        ), hist as (
            insert into status_history (object_id, status_from, status_to,
                                        changed_at)
            select id, null, 'draft', now() from ins
            returning object_id
        )
        select id, reg_number, status, created_at from ins
    """
    last_error = None
    for attempt in range(3):
        try:
            with get_pool().connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(sql, params)
                    oid, reg, status, created = cur.fetchone()
            return {"id": oid, "reg_number": reg, "status": status,
                    "created_at": created}
        except psycopg.OperationalError as exc:
            last_error = exc
            time.sleep(0.4)
    raise HTTPException(503, {"code": "DB_UNAVAILABLE",
                              "detail": str(last_error)[:300]})


# --------------------------------------------------------------- отчёты
@app.post("/reports", status_code=202)
def create_report(payload: ReportRequest, background: BackgroundTasks):
    params = {"limit": payload.limit, "object_type": payload.object_type,
              "status": payload.status}
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                insert into report (type, format, parameters, state)
                values (%s, %s, %s, 'queued') returning id, state, created_at
            """, (payload.type, payload.format, Jsonb(params)))
            rid, state, created = cur.fetchone()
    background.add_task(reports.generate, rid)
    return {"id": rid, "format": payload.format, "state": state,
            "created_at": created}


@app.get("/reports/{report_id}")
def get_report(report_id: int):
    rows = fetch_all("""
        select id, type, format, state, file_name, error,
               created_at, generated_at,
               extract(epoch from (generated_at - created_at)) as seconds
        from report where id = %s
    """, (report_id,))
    if not rows:
        raise HTTPException(404, {"code": "REPORT_NOT_FOUND"})
    return rows[0]


@app.get("/reports/{report_id}/download")
def download_report(report_id: int):
    rows = fetch_all("select state, file_name from report where id = %s",
                     (report_id,))
    if not rows:
        raise HTTPException(404, {"code": "REPORT_NOT_FOUND"})
    state, file_name = rows[0]["state"], rows[0]["file_name"]
    if state != "done" or not file_name:
        raise HTTPException(409, {"code": "REPORT_NOT_READY", "state": state})
    path = f"{REPORT_DIR}/{file_name}"
    return FileResponse(path, filename=file_name)

# --------------------------------------------------------------- учебный интерфейс
# http://127.0.0.1:8000/ui — минимальная форма, нужна для серии Э4
app.mount("/ui", StaticFiles(directory="static", html=True), name="ui")
