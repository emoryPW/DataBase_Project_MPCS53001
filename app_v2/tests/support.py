"""Shared helpers for the tests: import path, environment isolation and an in-process WSGI caller."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = APP_DIR.parent
sys.path.insert(0, str(APP_DIR))

from caretrack import queries

PORT = 8610
HOST = f"127.0.0.1:{PORT}"
ENV_NAMES = ["TEAM9_DB_CONFIG", "TEAM9_DB_HOST", "TEAM9_DB_PORT", "TEAM9_DB_USER",
             "TEAM9_DB_PASSWORD", "TEAM9_DB_NAME"]
SQL_FILE = REPO_DIR / "Team9_Health_Synthea" / "06_queries.sql"
AUDIT = json.loads((REPO_DIR / "Team9_Health_Synthea" / "audit.json").read_text(encoding="utf-8"))["queries"]
_CATALOG = None


def real_catalog() -> dict:
    """The team file, parsed once per test run."""
    global _CATALOG
    if _CATALOG is None:
        _CATALOG = queries.load_queries()
    return _CATALOG


class IsolatedEnv(unittest.TestCase):
    """Clears TEAM9_DB_* and points TEAM9_DB_CONFIG at an empty ini, so no real db.ini is ever read."""

    def setUp(self):
        self._saved = {k: os.environ.pop(k, None) for k in ENV_NAMES}
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.ini = self.tmp / "db.ini"
        self.ini.write_text("[client]\n", encoding="utf-8")
        os.environ["TEAM9_DB_CONFIG"] = str(self.ini)
        self.addCleanup(self._restore)

    def _restore(self):
        for k in ENV_NAMES:
            os.environ.pop(k, None)
            if self._saved[k] is not None:
                os.environ[k] = self._saved[k]
        self._tmp.cleanup()


def call_app(app, method, path, body=None, headers=None, raw=None, host=HOST, content_type="application/json",
             content_length=True, stream=None, declared_length=None):
    """Call a WSGI app in-process. Returns (status, headers dict with lower-case keys, parsed body)."""
    payload = raw if raw is not None else (json.dumps(body).encode("utf-8") if body is not None else b"")
    path, _, query = path.partition("?")
    environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query, "SERVER_NAME": "127.0.0.1",
               "SERVER_PORT": str(PORT), "wsgi.input": stream or io.BytesIO(payload), "wsgi.errors": io.StringIO(),
               "wsgi.url_scheme": "http"}
    if host is not None:
        environ["HTTP_HOST"] = host
    if method == "POST":
        if content_type is not None:
            environ["CONTENT_TYPE"] = content_type
        if content_length:
            environ["CONTENT_LENGTH"] = str(len(payload) if declared_length is None else declared_length)
    for key, value in (headers or {}).items():
        environ["HTTP_" + key.upper().replace("-", "_")] = value
    captured = {}

    def start_response(status, response_headers, exc_info=None):
        captured["status"] = int(status.split()[0])
        captured["headers"] = {k.lower(): v for k, v in response_headers}

    chunks = app(environ, start_response)
    data = b"".join(chunks)
    ctype = captured["headers"].get("content-type", "")
    if ctype.startswith("application/json"):
        parsed = json.loads(data.decode("utf-8"))
    else:
        parsed = data.decode("utf-8") if ctype.startswith("text/") else data
    return captured["status"], captured["headers"], parsed
