# -*- coding: utf-8 -*-
"""Формирование отчётов в четырёх форматах (PDF, XLSX, JSON, XML)."""
import json
import os
import time
from datetime import date, datetime
from pathlib import Path

from openpyxl import Workbook
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

from db import REPORT_DIR, get_pool

COLUMNS = ["reg_number", "object_type", "title", "status",
           "registered_at", "department"]

TYPE_RU = {
    "invention": "Изобретение", "utility_model": "Полезная модель",
    "software": "Программа для ЭВМ", "database": "База данных",
    "know_how": "Ноу-хау",
}
STATUS_RU = {
    "draft": "Черновик", "review": "На согласовании", "registered": "Зарегистрирован",
    "rejected": "Отклонён", "archived": "В архиве",
}


# --------------------------------------------------------------- шрифт для PDF
def _font() -> str:
    """DejaVu Sans (входит в matplotlib) — единственный надёжный способ
    получить кириллицу в PDF без внешних файлов."""
    try:
        from matplotlib import font_manager
        path = font_manager.findfont("DejaVu Sans")
        pdfmetrics.registerFont(TTFont("DejaVu", path))
        pdfmetrics.registerFont(TTFont("DejaVu-Bold", path))
        return "DejaVu"
    except Exception:
        return "Helvetica"          # подстраховка: кириллица будет квадратами


# --------------------------------------------------------------- выборка
def fetch_rows(limit: int, object_type: str | None = None,
               status: str | None = None) -> list[dict]:
    sql = f"""
        select {', '.join(COLUMNS)}
        from rntd_object
        where (%(object_type)s::text is null
               or object_type = %(object_type)s::text)
          and (%(status)s::text is null or status = %(status)s::text)
        order by id
        limit %(limit)s::int
    """
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, {"limit": limit, "object_type": object_type,
                              "status": status})
            cols = [d.name for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]


# --------------------------------------------------------------- форматы
def build_pdf(rows: list[dict], path: Path) -> None:
    font = _font()
    styles = {"h": ParagraphStyle("h", fontName=font, fontSize=12, leading=15),
              "c": ParagraphStyle("c", fontName=font, fontSize=6.5, leading=8),
              "t": ParagraphStyle("t", fontName=font, fontSize=9, leading=12)}
    doc = SimpleDocTemplate(str(path), pagesize=landscape(A4),
                            leftMargin=10 * mm, rightMargin=10 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm,
                            title="Отчёт по реестру РНТД")
    data = [["№", "Рег. номер", "Вид объекта", "Наименование", "Статус",
             "Дата рег."]]
    for i, r in enumerate(rows, 1):
        data.append([
            str(i), r["reg_number"], TYPE_RU.get(r["object_type"], r["object_type"]),
            Paragraph(r["title"], styles["c"]),
            STATUS_RU.get(r["status"], r["status"]),
            r["registered_at"].strftime("%d.%m.%Y") if r["registered_at"] else "—",
        ])
    tbl = Table(data, repeatRows=1,
                colWidths=[12 * mm, 30 * mm, 32 * mm, 120 * mm, 28 * mm, 22 * mm])
    tbl.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, 0), font),
        ("FONTNAME", (0, 1), (-1, -1), font),
        ("FONTSIZE", (0, 0), (-1, -1), 6.5),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#DCE6F1")),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    doc.build([Paragraph(f"Реестр результатов научно-технической деятельности. "
                         f"Записей: {len(rows)}", styles["h"]), tbl])


def build_xlsx(rows: list[dict], path: Path) -> None:
    wb = Workbook(write_only=False)
    ws = wb.active
    ws.title = "Реестр"
    ws.append(["№", "Рег. номер", "Вид объекта", "Наименование", "Статус",
               "Дата регистрации", "Подразделение"])
    for i, r in enumerate(rows, 1):
        ws.append([i, r["reg_number"], TYPE_RU.get(r["object_type"], r["object_type"]),
                   r["title"], STATUS_RU.get(r["status"], r["status"]),
                   r["registered_at"], r["department"]])
    wb.save(path)


def _jsonable(rows: list[dict]) -> list[dict]:
    return [{k: (v.isoformat() if isinstance(v, (date, datetime)) else v)
             for k, v in r.items()} for r in rows]


def build_json(rows: list[dict], path: Path) -> None:
    path.write_text(json.dumps({"count": len(rows), "items": _jsonable(rows)},
                               ensure_ascii=False, indent=1), encoding="utf-8")


def build_xml(rows: list[dict], path: Path) -> None:
    from lxml import etree
    root = etree.Element("RntdPackage", version="1.0")
    objs = etree.SubElement(root, "Objects", count=str(len(rows)))
    for r in _jsonable(rows):
        o = etree.SubElement(objs, "Object")
        o.set("regNumber", r["reg_number"])
        o.set("type", r["object_type"])
        o.set("status", r["status"])
        etree.SubElement(o, "Title").text = r["title"]
        etree.SubElement(o, "Department").text = r["department"]
        if r["registered_at"]:
            etree.SubElement(o, "RegisteredAt").text = r["registered_at"]
    etree.ElementTree(root).write(str(path), encoding="UTF-8",
                                  xml_declaration=True, pretty_print=True)


BUILDERS = {"pdf": build_pdf, "xlsx": build_xlsx,
            "json": build_json, "xml": build_xml}


# --------------------------------------------------------------- задание
def generate(report_id: int) -> None:
    """Выполняется в фоне после ответа 202."""
    pool = get_pool()
    with pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("update report set state = 'processing' where id = %s",
                        (report_id,))
            cur.execute("select format, parameters from report where id = %s",
                        (report_id,))
            fmt, params = cur.fetchone()

    try:
        rows = fetch_rows(int(params.get("limit", 100)),
                          params.get("object_type"), params.get("status"))
        Path(REPORT_DIR).mkdir(exist_ok=True)
        path = Path(REPORT_DIR) / f"report_{report_id}.{fmt}"
        t0 = time.perf_counter()
        BUILDERS[fmt](rows, path)
        elapsed = time.perf_counter() - t0
        with pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "update report set state = 'done', file_name = %s, "
                    "generated_at = now() where id = %s",
                    (path.name, report_id))
        print(f"  [report {report_id}] {fmt}, {len(rows)} записей, "
              f"{elapsed:.1f} с -> {path}")
    except Exception as e:      # noqa: BLE001
        with pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("update report set state = 'failed', error = %s "
                            "where id = %s", (str(e)[:500], report_id))
        print(f"  [report {report_id}] ошибка: {e}")
