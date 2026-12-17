# -*- coding: utf-8 -*-
"""Серия Э2. Нагрузочный профиль: 60/25/10/5.

Запуск:
    locust -f locustfile.py --headless -u 100 -r 10 -t 30m \
           --host http://127.0.0.1:8000 --csv results/locust --html results/locust.html
"""
import random

from locust import HttpUser, between, task

MSG_LIST = "Просмотр списка"
MSG_CARD = "Получение карточки"
MSG_CREATE = "Создание черновика"
MSG_REPORT = "Задание на отчёт"


class RegistryUser(HttpUser):
    wait_time = between(4, 6)          # пауза между запросами одного пользователя
    host = "http://127.0.0.1:8000"

    def on_start(self):
        self.object_ids = []

    @task(60)
    def list_objects(self):
        self.client.get("/objects", params={"limit": 50, "offset": 0},
                        name=MSG_LIST)

    @task(25)
    def card(self):
        oid = random.randint(1, 10000)
        self.client.get(f"/objects/{oid}", name=MSG_CARD)

    @task(10)
    def create(self):
        n = random.randint(1, 10 ** 6)
        self.client.post("/objects",
                         json={"title": f"Тестовая запись нагрузки №{n}",
                               "object_type": "software",
                               "department": "Кафедра ИТ"},
                         name=MSG_CREATE)

    @task(5)
    def report(self):
        self.client.post("/reports",
                         json={"type": "objects", "format": "pdf", "limit": 100},
                         name=MSG_REPORT)
