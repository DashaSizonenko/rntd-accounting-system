# -*- coding: utf-8 -*-
"""Рисунки серий эксперимента к главе 3.

Строит по файлам в results/:
    рисунок 3.1 — медиана и p95 по пяти операциям   (e1.csv, 100 объектов, 5 замеров)
    рисунок 3.2 — новое соединение против пула       (e2.csv, серия Э2)
    рисунок 3.5 — трудозатраты ручного учёта и ИС    (../protocol_e4.csv, серия Э4)

Рисунки 3.3 (три состояния конфигурации) и 3.4 (структура времени отклика)
в комплект включены готовыми изображениями: в папке 01_Документы/рисунки_главы.
Промежуточное состояние конфигурации замерялось отдельной серией, её сырые
файлы в комплект не вошли, поэтому здесь они не пересчитываются — вместо
этого скрипт честно сообщает, что пропустил.

Запуск:  python plots.py
"""
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

RES = Path("results")
PROTOCOL = Path("protocol_e4.csv")

matplotlib.rcParams["font.family"] = "DejaVu Sans"


def read_csv(path):
    """Читает CSV с любым разделителем полей и десятичным разделителем."""
    p = Path(path)
    if not p.exists():
        print(f"  ! нет файла {p} — рисунок пропущен")
        return []
    with open(p, encoding="utf-8-sig") as f:
        head = f.readline()
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(head, delimiters=";,\t")
        except csv.Error:
            dialect = csv.excel
        return [{(k or "").strip(): (v or "").strip().replace(",", ".")
                 for k, v in row.items()}
                for row in csv.DictReader(f, dialect=dialect)]


def wrap(text, width=22):
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    lines.append(cur)
    return "\n".join(lines)


# --------------------------------------------------------------- рисунок 3.1
def fig31():
    rows = read_csv(RES / "e1.csv")
    if not rows:
        return
    vol = rows[0].get("volume", "?")
    n = rows[0].get("n", "?")
    print(f"\nТАБЛИЦА 3.3 — время отклика, {vol} объектов, {n} замеров на операцию:")
    print(f"  {'операция':<40}{'p50':>8}{'p95':>9}{'p99':>9}{'CV,%':>7}{'отк':>5}")
    for r in rows:
        print(f"  {r['operation']:<40}{float(r['p50_ms']):>8.1f}{float(r['p95_ms']):>9.1f}"
              f"{float(r['p99_ms']):>9.1f}{float(r['cv']) * 100:>7.1f}{r['failures']:>5}")

    ops = [wrap(r["operation"]) for r in rows]
    p50 = [float(r["p50_ms"]) for r in rows]
    p95 = [float(r["p95_ms"]) for r in rows]
    x = np.arange(len(ops))
    fig, ax = plt.subplots(figsize=(6.8, 3.6))
    ax.bar(x - .19, p50, .38, label="медиана (p50)", color="#7ea8d6")
    ax.bar(x + .19, p95, .38, label="95-й процентиль", color="#1f4e79")
    for i, (a, b) in enumerate(zip(p50, p95)):
        ax.text(i - .19, a + 25, f"{a:.0f}", ha="center", fontsize=7)
        ax.text(i + .19, b + 25, f"{b:.0f}", ha="center", fontsize=7)
    ax.axhline(1500, color="firebrick", ls="--", lw=1.2)
    ax.text(len(ops) - .45, 1540, "проектное ограничение 1 500 мс",
            color="firebrick", fontsize=7.5, ha="right")
    ax.set_xticks(x)
    ax.set_xticklabels(ops, fontsize=7.5)
    ax.set_ylabel("Время отклика, мс")
    ax.set_ylim(0, 1800)
    ax.grid(axis="y", alpha=.3, ls=":")
    ax.legend(fontsize=8, loc="upper left")
    fig.tight_layout()
    fig.savefig(RES / "fig31.png", dpi=220)
    plt.close(fig)
    print("  -> results/fig31.png (рисунок 3.1)")


# --------------------------------------------------------------- рисунок 3.2
def fig32():
    path = RES / "e2.csv"
    if not path.exists():
        print("  ! нет файла results/e2.csv — рисунок 3.2 пропущен")
        return
    data = json.load(open(path, encoding="utf-8-sig"))
    direct, reuse = data.get("direct", {}), data.get("reuse", {})
    if not direct or not reuse:
        return
    ops = [o for o in direct if o in reuse]
    print("\nТАБЛИЦА 3.4 — способы доступа к данным, p50, мс:")
    print(f"  {'операция':<40}{'новое':>9}{'пул':>9}{'K':>7}{'выигрыш':>9}")
    for o in ops:
        a, b = direct[o]["p50"], reuse[o]["p50"]
        print(f"  {o:<40}{a:>9.1f}{b:>9.1f}{a / b:>7.2f}{a - b:>9.0f}")

    x = np.arange(len(ops))
    a = [direct[o]["p50"] for o in ops]
    b = [reuse[o]["p50"] for o in ops]
    fig, ax = plt.subplots(figsize=(6.8, 3.6))
    ax.bar(x - .19, a, .38, label="новое соединение на каждый запрос", color="#b18f6a")
    ax.bar(x + .19, b, .38, label="переиспользование из пула", color="#1f4e79")
    for i, (v1, v2) in enumerate(zip(a, b)):
        ax.text(i - .19, v1 + 20, f"{v1:.0f}", ha="center", fontsize=7)
        ax.text(i + .19, v2 + 20, f"{v2:.0f}", ha="center", fontsize=7)
        ax.text(i, max(v1, v2) + 110, f"K = {v1 / v2:.2f}", ha="center", fontsize=7.5)
    ax.set_xticks(x)
    ax.set_xticklabels([wrap(o) for o in ops], fontsize=7.5)
    ax.set_ylabel("Время отклика, мс")
    ax.set_ylim(0, 1500)
    ax.grid(axis="y", alpha=.3, ls=":")
    ax.legend(fontsize=8, loc="upper right")
    fig.tight_layout()
    fig.savefig(RES / "fig32.png", dpi=220)
    plt.close(fig)
    print("  -> results/fig32.png (рисунок 3.2)")


# --------------------------------------------------------------- рисунок 3.5
def fig35():
    rows = read_csv(PROTOCOL)
    rows = [r for r in rows
            if r.get("manual_min") and r.get("system_min")
            and not r["operation"].lower().startswith("итого")]
    if not rows:
        print("\n  ! protocol_e4.csv не заполнен — рисунок 3.5 и таблица 3.7 пропущены")
        return
    print("\nТАБЛИЦА 3.7 — трудозатраты, мин:")
    for r in rows:
        m, s = float(r["manual_min"]), float(r["system_min"])
        print(f"  {r['operation']:<40}{m:>8.2f} /{s:>7.2f}   K = {m / s:.1f}")
    sm = sum(float(r["manual_min"]) for r in rows)
    ss = sum(float(r["system_min"]) for r in rows)
    print(f"  {'ИТОГО':<40}{sm:>8.2f} /{ss:>7.2f}   K = {sm / ss:.2f}")

    ops = [wrap(r["operation"], 30) for r in rows][::-1]
    manual = [float(r["manual_min"]) for r in rows][::-1]
    system = [float(r["system_min"]) for r in rows][::-1]
    y = np.arange(len(ops))
    fig, ax = plt.subplots(figsize=(6.8, 3.6))
    ax.barh(y + .19, manual, .38, label="Ручной учёт (MS Excel)", color="#b18f6a")
    ax.barh(y - .19, system, .38, label="Разработанная ИС", color="#1f4e79")
    for i, (m, s) in enumerate(zip(manual, system)):
        ax.text(m * 1.12, i + .19, f"{m:g}", va="center", fontsize=7)
        ax.text(s * 1.12, i - .19, f"{s:g}", va="center", fontsize=7)
    ax.set_xscale("log")
    ax.set_xlim(.08, 3000)
    ax.set_yticks(y)
    ax.set_yticklabels(ops, fontsize=7.5)
    ax.set_xlabel("Трудозатраты на операцию, мин (логарифмическая шкала)")
    ax.grid(axis="x", alpha=.3, ls=":")
    ax.legend(fontsize=8, loc="lower right")
    fig.tight_layout()
    fig.savefig(RES / "fig35.png", dpi=220)
    plt.close(fig)
    print("  -> results/fig35.png (рисунок 3.5)")


def report_missing():
    print("\nРисунки 3.3 и 3.4 не пересчитываются: в комплект они включены готовыми")
    print("изображениями в 01_Документы/рисунки_главы (см. СООТВЕТСТВИЕ_ДАННЫХ.md).")


if __name__ == "__main__":
    fig31()
    fig32()
    fig35()
    report_missing()
    print("\nГотово. Рисунки в папке results/.")
