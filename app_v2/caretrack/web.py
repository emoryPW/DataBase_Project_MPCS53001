"""The WSGI application: security gates, routing, static files and the JSON API."""
from __future__ import annotations

import json
import sys
import time
import traceback
from http import HTTPStatus

from . import questions, readings
from .config import APP_DIR, ConfigError, load_settings
from .db import FriendlyDbError, check_database, connection_messages
from .display import plain_decimal
from .queries import load_queries
from .validation import BadRequest, ValidationError

MAX_BODY = 16384
SQL_FILE_LABEL = "Team9_Health_Synthea/06_queries.sql"
STATIC_DIR = APP_DIR / "static"
FONT_DIR = "fonts/"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/static/app.css": ("app.css", "text/css; charset=utf-8"),
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/static/fonts/AtkinsonHyperlegibleNext-Variable.woff2":
        (FONT_DIR + "AtkinsonHyperlegibleNext-Variable.woff2", "font/woff2"),
    "/static/fonts/AtkinsonHyperlegibleMono-Variable.woff2":
        (FONT_DIR + "AtkinsonHyperlegibleMono-Variable.woff2", "font/woff2"),
}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
       "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
       "frame-ancestors 'none'")
SECURITY_HEADERS = [
    ("Cache-Control", "no-store"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("X-Frame-Options", "DENY"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Content-Security-Policy", CSP),
]
JSON_TYPE = "application/json; charset=utf-8"
KINDS = {400: "bad_request", 403: "forbidden", 404: "not_found", 405: "method_not_allowed",
         411: "length_required", 413: "too_large", 415: "unsupported_media_type", 422: "validation",
         409: "duplicate", 503: "database", 500: "internal"}
INTERNAL_TITLE = "Something went wrong in the app. The terminal shows the details."


class HttpError(Exception):
    """A request problem found by a gate or a handler, answered with the given status."""

    def __init__(self, status: int, title: str, *, kind: str | None = None, hints=(), fields=None,
                 headers=(), **extra):
        super().__init__(title)
        self.status = status
        self.error = {"kind": kind or KINDS[status], "title": title, "hints": list(hints),
                      "fields": dict(fields or {}), "errno": None, **extra}
        self.headers = list(headers)


def _reject_constant(name):
    raise ValueError(f"constant {name} is not allowed")


def make_app(port: int, database_override: str | None = None, catalog: dict | None = None):
    """Build the WSGI callable. The team SQL is loaded here, once (raises SqlFileError)."""
    catalog = load_queries() if catalog is None else catalog
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {f"http://{h}" for h in hosts}

    def settings():
        return load_settings(database_override)

    def connection_of(current) -> dict | None:
        return {"database": current.database, "host": current.host, "port": current.port}


    def h_status(body):
        s = settings()
        return 200, {"user": s.user, "password_set": bool(s.password), "sources": list(s.sources),
                     "sql_file": SQL_FILE_LABEL}

    def h_questions(body):
        settings()
        return 200, {"questions": questions.metadata_json(catalog)}

    def h_alerts(body):
        return 200, {"alerts": questions.load_alerts(settings())}

    def qid_and_params(body):
        qid = body.get("qid")
        if not isinstance(qid, str):
            raise HttpError(400, "Missing required field 'qid'.")
        if questions.get_question(qid) is None:
            raise HttpError(400, f"Unknown question '{qid}'. Use Q1 to Q6.")
        params = body.get("params", {})
        if not isinstance(params, dict):
            raise HttpError(400, "Field 'params' must be an object.")
        return qid, params

    def h_params_check(body):
        qid, params = qid_and_params(body)
        built = questions.build_params(qid, params, catalog)
        note = None
        if qid == "Q5":
            note = questions.window_text(built["cutoff_date"], questions.window_days(catalog))
        return 200, {"note": note}

    def h_query(body):
        qid, params = qid_and_params(body)
        return 200, questions.run_question(settings(), catalog, qid, params)

    def h_options(body):
        return 200, readings.options(settings())

    def last_saved_of(body):
        last = body.get("last_saved")
        if last is not None and not isinstance(last, dict):
            raise HttpError(400, "Field 'last_saved' must be an object or null.")
        return last

    def h_check(body):
        seq = body.get("seq")
        if seq is not None and (isinstance(seq, bool) or not isinstance(seq, int)):
            raise HttpError(400, "Field 'seq' must be an integer.")
        result = readings.check_reading(settings(), body, last_saved_of(body))
        return 200, {"seq": seq, **result}

    def h_save(body):
        last = last_saved_of(body)
        try:
            return 200, readings.save_reading(settings(), body, last)
        except readings.DuplicateReading as dup:
            raise HttpError(409, dup.title, kind="duplicate",
                            existing={"reading_id": str(dup.reading_id),
                                      "value": plain_decimal(dup.value)}) from None
        except FriendlyDbError as err:
            raise HttpError(503, err.title, kind="database", hints=err.hints, errno=err.errno,
                            rolled_back=True) from None

    def h_demo(body):
        example = body.get("example")
        if example not in ("demo", "duplicate"):
            raise HttpError(400, "Field 'example' must be \"demo\" or \"duplicate\".")
        try:
            return 200, readings.demo_fill(settings(), example)
        except readings.DemoDataMissing as err:
            raise HttpError(409, err.title, kind="demo_data_missing") from None

    def h_connection_test(body):
        info = check_database(settings())
        return 200, {**info, "messages": connection_messages(info)}


    api = {
        "/api/status": {"GET": (h_status, False)},
        "/api/questions": {"GET": (h_questions, False)},
        "/api/alerts": {"GET": (h_alerts, False)},
        "/api/params/check": {"POST": (h_params_check, True)},
        "/api/query": {"POST": (h_query, True)},
        "/api/reading/options": {"GET": (h_options, False)},
        "/api/reading/check": {"POST": (h_check, True)},
        "/api/reading/save": {"POST": (h_save, True)},
        "/api/reading/demo": {"POST": (h_demo, True)},
        "/api/connection/test": {"GET": (h_connection_test, False)},
    }
    config_tolerant = {"/api/status", "/api/questions"}


    def read_body(environ) -> dict:
        media, _, rest = environ.get("CONTENT_TYPE", "").partition(";")
        if media.strip().lower() != "application/json":
            raise HttpError(415, "Send the request as application/json.")
        for param in rest.split(";"):
            key, _, value = param.partition("=")
            if key.strip().lower() == "charset" and value.strip().strip('"').lower() != "utf-8":
                raise HttpError(415, "The request must be UTF-8 encoded JSON.")
        length = environ.get("CONTENT_LENGTH", "").strip()
        if environ.get("HTTP_TRANSFER_ENCODING") or not length:
            raise HttpError(411, "The request needs a Content-Length header.")
        if not (length.isascii() and length.isdigit()):
            raise HttpError(400, "The Content-Length header is not a number.")
        size = int(length)
        if size > MAX_BODY:
            raise HttpError(413, f"The request body is too large (the limit is {MAX_BODY} bytes).")
        try:
            raw = environ["wsgi.input"].read(size)
        except OSError:
            raw = b""
        if len(raw) < size:
            raise HttpError(400, "The request body was incomplete.")
        try:
            body = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
            json.dumps(body, ensure_ascii=False).encode("utf-8")
        except (UnicodeError, ValueError, RecursionError):
            raise HttpError(400, "The request body is not valid JSON.") from None
        if not isinstance(body, dict):
            raise HttpError(400, "The request body must be a JSON object.")
        return body

    def static_response(path: str):
        name, content_type = STATIC_FILES[path]
        try:
            data = (STATIC_DIR / name).read_bytes()
        except OSError:
            raise HttpError(404, "That file is not available.") from None
        return 200, content_type, data

    def dispatch(environ) -> tuple:
        """Return (status, content_type, body_bytes, extra_headers). Raises HttpError."""
        if environ.get("HTTP_HOST", "").lower() not in hosts:
            raise HttpError(403, "This server only answers requests addressed to 127.0.0.1 or localhost "
                                 f"on port {port}.")
        origin = environ.get("HTTP_ORIGIN")
        if origin is not None and origin.lower() not in origins:
            raise HttpError(403, "Cross-origin requests are not allowed.")
        path, method = environ.get("PATH_INFO", ""), environ.get("REQUEST_METHOD", "GET")
        if path == "/favicon.ico":
            if method != "GET":
                raise HttpError(405, "Use GET for this address.", headers=[("Allow", "GET")])
            return 204, "text/plain; charset=utf-8", b"", []
        if path in STATIC_FILES:
            if method != "GET":
                raise HttpError(405, "Use GET for this address.", headers=[("Allow", "GET")])
            status, content_type, data = static_response(path)
            return status, content_type, data, []
        if path not in api:
            raise HttpError(404, "There is nothing at this address.")
        route = api[path].get(method)
        if route is None:
            raise HttpError(405, f"Use {' or '.join(api[path])} for this address.",
                            headers=[("Allow", ", ".join(api[path]))])
        handler, needs_body = route
        body = read_body(environ) if needs_body else None
        try:
            status, payload = handler(body)
        except ConfigError as err:
            if path not in config_tolerant:
                raise HttpError(503, err.title, kind="config", hints=err.hints) from None
            status, payload = 200, {"config_error": {"title": err.title, "hints": err.hints},
                                    "sql_file": SQL_FILE_LABEL}
            if path == "/api/questions":
                payload = {**payload, "questions": questions.metadata_json(catalog)}
        return status, JSON_TYPE, envelope(True, payload), []

    def envelope(ok: bool, payload: dict, error: dict | None = None) -> bytes:
        try:
            connection = connection_of(settings())
        except ConfigError:
            connection = None
        doc = {"ok": ok, "connection": connection}
        doc.update(payload)
        if error is not None:
            doc["error"] = error
        return json.dumps(doc, ensure_ascii=False, allow_nan=False).encode("utf-8")

    def application(environ, start_response):
        started = time.perf_counter()
        extra: list = []
        try:
            status, content_type, data, extra = dispatch(environ)
        except HttpError as err:
            status, content_type, extra = err.status, JSON_TYPE, err.headers
            data = _error_body(err.error, hide_connection=err.status == 403, envelope=envelope)
        except ValidationError as err:
            status, content_type = 422, JSON_TYPE
            data = envelope(False, {}, {"kind": "validation", "title": err.title, "hints": [],
                                        "fields": err.fields, "errno": None})
        except BadRequest as err:
            status, content_type = 400, JSON_TYPE
            data = envelope(False, {}, HttpError(400, str(err)).error)
        except FriendlyDbError as err:
            status, content_type = 503, JSON_TYPE
            data = envelope(False, {}, {**err.to_error(), "fields": {}})
        except Exception:
            traceback.print_exc(file=sys.stderr)
            status, content_type = 500, JSON_TYPE
            data = envelope(False, {}, {"kind": "internal", "title": INTERNAL_TITLE, "hints": [],
                                        "fields": {}, "errno": None})
        phrase = HTTPStatus(status).phrase
        headers = [("Content-Type", content_type), ("Content-Length", str(len(data))),
                   *SECURITY_HEADERS, *extra]
        start_response(f"{status} {phrase}", headers)
        print(f"{environ.get('REQUEST_METHOD', '-')} {environ.get('PATH_INFO', '-')} {status} "
              f"{(time.perf_counter() - started) * 1000:.0f}ms", file=sys.stderr)
        return [data]

    return application


def _error_body(error: dict, *, hide_connection: bool, envelope) -> bytes:
    if hide_connection:
        return json.dumps({"ok": False, "connection": None, "error": error},
                          ensure_ascii=False, allow_nan=False).encode("utf-8")
    return envelope(False, {}, error)
