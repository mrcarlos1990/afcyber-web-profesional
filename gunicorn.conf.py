"""Hilos para que una descarga lenta no bloquee al resto de visitantes."""
import os

worker_class = "gthread"
workers = int(os.getenv("WEB_CONCURRENCY", "1"))
threads = int(os.getenv("GUNICORN_THREADS", "8"))
timeout = 120
graceful_timeout = 30
keepalive = 5
