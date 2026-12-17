# -*- coding: utf-8 -*-
"""Проверка окружения: версии Python и библиотек.

Запуск:  python check_env.py
Пишет:   versions.txt  (для таблицы 3.1 отчёта)

Версии читаются через importlib.metadata — это надёжнее, чем импорт модуля:
некоторые пакеты (Locust) при импорте меняют настройки SSL, и проверка
окружения не должна из-за этого падать.
"""
import platform
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

print("=" * 60)
print("Python :", sys.version.split()[0])
print("Сборка :", platform.python_implementation(), platform.architecture()[0])
print("Система:", platform.system(), platform.release())
print("=" * 60)

# имя пакета в pip -> как называть в отчёте
PACKAGES = [
    ("fastapi", "FastAPI"),
    ("uvicorn", "Uvicorn"),
    ("pydantic", "Pydantic"),
    ("psycopg", "psycopg"),
    ("psycopg-pool", "psycopg_pool"),
    ("reportlab", "ReportLab"),
    ("openpyxl", "openpyxl"),
    ("lxml", "lxml"),
    ("requests", "requests"),
    ("locust", "Locust"),
    ("matplotlib", "matplotlib"),
    ("numpy", "numpy"),
]

lines = [f"Python {sys.version.split()[0]}"]
missing = []

for pkg, title in PACKAGES:
    try:
        v = version(pkg)
        print(f"{title:<14} {v}")
        lines.append(f"{title} {v}")
    except PackageNotFoundError:
        print(f"{title:<14} НЕ УСТАНОВЛЕН")
        missing.append(pkg)

print("=" * 60)

# главная проверка: есть ли шрифт с кириллицей для PDF
try:
    from matplotlib import font_manager
    font = font_manager.findfont("DejaVu Sans")
    if "DejaVu" in font:
        print("Шрифт с кириллицей для PDF: ок")
    else:
        print("Шрифт с кириллицей для PDF: НЕ НАЙДЕН")
        print("  PDF будет без русских букв. Выполните:")
        print("  python -m pip install --only-binary=:all: --force-reinstall matplotlib")
except ImportError:
    print("Шрифт для PDF: проверить нельзя — matplotlib не установлен")

Path("versions.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
print("Файл versions.txt записан — из него заполняется таблица 3.1 отчёта.")

if missing:
    print("\nНе хватает пакетов:", ", ".join(missing))
    print("Установите: python -m pip install --only-binary=:all: -r requirements.txt")
    sys.exit(1)
