#!/usr/bin/env python3
"""Entrypoint for Home Lab Dashboard HTTP server and background workers."""

from backend.config import HOST, PORT
from backend.db import init_db
from backend.http.router import DashboardRequestHandler, QuietThreadingHTTPServer
from backend.workers import start_workers, stop_workers


def run_server(host: str = HOST, port: int = PORT) -> None:
    """Initialize SQLite, start daemon workers, and serve HTTP requests."""
    init_db()
    start_workers()
    server = QuietThreadingHTTPServer((host, port), DashboardRequestHandler)
    print(f"Home Lab Dashboard running on http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        stop_workers()


if __name__ == "__main__":
    run_server()
