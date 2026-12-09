"""Threaded loopback-only HTTP server and the command-line entry point."""
from __future__ import annotations

import argparse
import errno
import socket
import sys
import threading
import webbrowser
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer

from .config import ConfigError, load_settings
from .queries import SQL_FILE, SqlFileError, load_queries
from .web import make_app

HOST = "127.0.0.1"
DEFAULT_PORT = 8600
SOCKET_TIMEOUT = 10
RUN_COMMAND = "app_v2/.venv/bin/python app_v2/server.py"


class PortBusy(Exception):
    """Something is already listening on the port."""


class Handler(WSGIRequestHandler):
    timeout = SOCKET_TIMEOUT

    def log_message(self, format, *args):
        pass


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    """One daemon thread per connection, so one stalled client cannot block the others."""

    daemon_threads = True
    block_on_close = False

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (TimeoutError, ConnectionError)):
            return
        super().handle_error(request, client_address)


def port_in_use(port: int) -> bool:
    """True if anything accepts connections on 127.0.0.1:port (a bind alone can miss wildcard listeners)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.3)
        return probe.connect_ex((HOST, port)) == 0


def build_server(port: int, app) -> ThreadingWSGIServer:
    """Bind 127.0.0.1:port. Raises PortBusy if the port is taken."""
    if port_in_use(port):
        raise PortBusy(port)
    try:
        server = ThreadingWSGIServer((HOST, port), Handler)
    except OSError as err:
        if err.errno == errno.EADDRINUSE:
            raise PortBusy(port) from None
        raise
    server.set_app(app)
    return server


def _port_number(text: str) -> int:
    try:
        port = int(text)
    except ValueError:
        port = 0
    if not 1024 <= port <= 65535:
        raise argparse.ArgumentTypeError("the port must be a number from 1024 to 65535")
    return port


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog=RUN_COMMAND, description="CareTrack v2: a local page for the Team 9 health database.")
    parser.add_argument("--port", type=_port_number, default=DEFAULT_PORT,
                        help=f"port on {HOST} (default {DEFAULT_PORT})")
    parser.add_argument("--database", help="database name (overrides app_v2/db.ini and TEAM9_DB_NAME)")
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser")
    args = parser.parse_args(argv)

    try:
        settings = load_settings(args.database)
    except ConfigError as err:
        print("\n".join([err.title, *err.hints]))
        return 1
    try:
        catalog = load_queries()
    except SqlFileError as err:
        print(err)
        return 1
    app = make_app(args.port, args.database, catalog)
    try:
        server = build_server(args.port, app)
    except PortBusy:
        print(f"Port {args.port} on {HOST} is already in use. Stop the program using it, or start on "
              f"another port: {RUN_COMMAND} --port {args.port + 1}")
        return 2

    url = f"http://{HOST}:{args.port}/"
    pw = "set" if settings.password else "not set"
    print(f"CareTrack v2 is running at {url}")
    print(f"Live data: {settings.database} on {settings.host}:{settings.port} "
          f"(user {settings.user}, password {pw})")
    print("Settings from: " + "; ".join(settings.sources))
    print(f"Team SQL: {SQL_FILE} (Q1-Q6 loaded)")
    print("Press Ctrl+C to stop.", flush=True)
    if not args.no_browser:
        threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")
    finally:
        server.server_close()
    return 0
