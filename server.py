#!/usr/bin/env python3
"""Entrypoint for Home Lab Dashboard HTTP server, Wake-on-Demand proxies, and workers."""

import signal
import threading

from backend.config import HOST, PORT
from backend.db import init_db
from backend.http.router import DashboardRequestHandler, QuietThreadingHTTPServer
from backend.wake_on_demand import wake_manager
from backend.workers import start_workers, stop_workers


def run_server(host: str = HOST, port: int = PORT) -> None:
    """Initialize SQLite, start Wake-on-Demand proxies, daemon workers, and serve HTTP."""
    init_db()
    wake_manager.start_proxies()
    start_workers()
    server = QuietThreadingHTTPServer((host, port), DashboardRequestHandler)

    def _handle_sigterm(_signum, _frame) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    try:
        signal.signal(signal.SIGTERM, _handle_sigterm)
    except (ValueError, OSError):
        pass

    print(f"Home Lab Dashboard running on http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        wake_manager.stop_proxies()
        stop_workers()


if __name__ == "__main__":
    run_server()
