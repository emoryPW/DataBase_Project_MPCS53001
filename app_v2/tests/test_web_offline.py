"""The WSGI app and the server (no database needed: database calls are mocked)."""
import contextlib
import http.client
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from support import APP_DIR, PORT, IsolatedEnv, call_app, real_catalog

import check
from caretrack import queries, readings, serving, web
from caretrack.config import DbSettings
from caretrack.db import FriendlyDbError, explain_error
from caretrack.queries import SqlFileError

SECURITY = {"cache-control": "no-store", "x-content-type-options": "nosniff", "referrer-policy": "no-referrer",
            "x-frame-options": "DENY", "cross-origin-opener-policy": "same-origin",
            "cross-origin-resource-policy": "same-origin"}
READING = {"device_id": "2", "metric_code": "pulse", "value": "120", "date": "2026-01-05", "time": "08:30"}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class WebCase(IsolatedEnv):
    def setUp(self):
        super().setUp()
        os.environ["TEAM9_DB_NAME"] = "team9_app_selftest_v2_unit"
        self.app = web.make_app(PORT, catalog=real_catalog())
        stderr = contextlib.redirect_stderr(io.StringIO())
        stderr.__enter__()
        self.addCleanup(stderr.__exit__, None, None, None)

    def call(self, method, path, body=None, **kw):
        return call_app(self.app, method, path, body, **kw)

    def post(self, path, body=None, **kw):
        return self.call("POST", path, body, **kw)

    def assertError(self, result, status, kind):
        code, headers, doc = result
        self.assertEqual(code, status, doc)
        self.assertEqual(headers["content-type"], "application/json; charset=utf-8")
        self.assertFalse(doc["ok"])
        self.assertEqual(doc["error"]["kind"], kind)
        for key in ("kind", "title", "hints", "fields", "errno"):
            self.assertIn(key, doc["error"])
        self.assertTrue(doc["error"]["title"])
        return doc["error"]


class Headers(WebCase):
    def test_security_headers_on_every_status(self):
        os.environ["TEAM9_DB_NAME"] = "x"
        results = {
            200: self.call("GET", "/api/status"),
            204: self.call("GET", "/favicon.ico"),
            403: self.call("GET", "/api/status", host="attacker.example"),
            404: self.call("GET", "/nope"),
            405: self.call("GET", "/api/query"),
            411: self.post("/api/query", {"qid": "Q1"}, content_length=False),
            413: self.post("/api/query", raw=b" " * (web.MAX_BODY + 1)),
            415: self.post("/api/query", {"qid": "Q1"}, content_type="text/plain"),
            422: self.post("/api/params/check", {"qid": "Q5", "params": {"cutoff_date": "x"}}),
        }
        del os.environ["TEAM9_DB_NAME"]
        results[503] = self.post("/api/query", {"qid": "Q1"})
        with mock.patch.object(web.questions, "metadata_json", side_effect=RuntimeError("boom")):
            results[500] = self.call("GET", "/api/questions")
        for status, (code, headers, _) in results.items():
            self.assertEqual(code, status)
            for name, value in SECURITY.items():
                self.assertEqual(headers.get(name), value, f"{status} {name}")
            csp = headers["content-security-policy"]
            for part in ("default-src 'self'", "frame-ancestors 'none'", "object-src 'none'", "base-uri 'none'"):
                self.assertIn(part, csp)
            self.assertNotIn("unsafe", csp)
            self.assertNotIn("'unsafe-inline'", csp)
            self.assertIn("content-length", headers)
            self.assertFalse([h for h in headers if h.startswith("access-control-")], status)

    def test_content_length_matches_the_body(self):
        for method, path in (("GET", "/api/questions"), ("GET", "/api/status"), ("GET", "/nope")):
            code, headers, doc = self.call(method, path)
            self.assertEqual(int(headers["content-length"]), len(json.dumps(doc, ensure_ascii=False).encode()))


class Gates(WebCase):
    def test_host_gate(self):
        for host in ("attacker.example", f"attacker.example:{PORT}", "127.0.0.1:9999", "127.0.0.1", None,
                     f"localhost.evil.example:{PORT}", f"127.0.0.1:{PORT}.evil.example"):
            error = self.assertError(self.call("GET", "/api/status", host=host), 403, "forbidden")
            self.assertEqual(error["fields"], {})
        for path in ("/", "/static/app.js", "/nope", "/favicon.ico"):
            self.assertEqual(self.call("GET", path, host="attacker.example")[0], 403, path)
        self.assertEqual(self.call("GET", "/api/status", host=f"localhost:{PORT}")[0], 200)
        self.assertEqual(self.call("GET", "/api/status", host=f"LOCALHOST:{PORT}")[0], 200)

    def test_forbidden_response_does_not_name_the_database(self):
        _, _, doc = self.call("GET", "/api/status", host="attacker.example")
        self.assertNotIn("team9_app_selftest_v2_unit", json.dumps(doc))
        self.assertIsNone(doc["connection"])

    def test_origin_gate(self):
        for origin in ("http://attacker.example", "null", f"http://127.0.0.1:{PORT + 1}", f"https://127.0.0.1:{PORT}"):
            self.assertError(self.post("/api/params/check", {"qid": "Q5"}, headers={"Origin": origin}), 403, "forbidden")
        for origin in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"):
            self.assertEqual(self.post("/api/params/check", {"qid": "Q5"}, headers={"Origin": origin})[0], 200)

    def test_content_type_gate(self):
        body = {"qid": "Q5"}
        for ctype in ("text/plain", "application/x-www-form-urlencoded", None, "application/jsonp",
                      "application/json; charset=latin-1", "application/json; charset=utf-16"):
            self.assertError(self.post("/api/params/check", body, content_type=ctype), 415, "unsupported_media_type")
        for ctype in ("APPLICATION/JSON; charset=utf-8", "application/json", "Application/Json;charset=UTF-8",
                      'application/json; charset="utf-8"'):
            self.assertEqual(self.post("/api/params/check", body, content_type=ctype)[0], 200, ctype)

    def test_length_required_and_too_large(self):
        self.assertError(self.post("/api/query", {"qid": "Q1"}, content_length=False), 411, "length_required")
        code, _, _ = call_app(self.app, "POST", "/api/query", raw=b"{}", headers={"Transfer-Encoding": "chunked"},
                              content_length=False)
        self.assertEqual(code, 411)
        self.assertError(self.post("/api/query", raw=b"{}", declared_length="abc"), 400, "bad_request")

    def test_too_large_is_rejected_without_reading_the_body(self):
        class Tripwire(io.BytesIO):
            def read(self, *args):
                raise AssertionError("the body must not be read")

        error = self.assertError(self.post("/api/query", stream=Tripwire(b"x"), declared_length=web.MAX_BODY + 1),
                                 413, "too_large")
        self.assertIn(str(web.MAX_BODY), error["title"])
        self.assertEqual(self.post("/api/params/check", raw=b'{"qid":"Q1","pad":"' + b"a" * 1000 + b'"}')[0], 200)

    def test_incomplete_body(self):
        error = self.assertError(self.post("/api/query", stream=io.BytesIO(b'{"qid"'), declared_length=100), 400, "bad_request")
        self.assertEqual(error["title"], "The request body was incomplete.")

    def test_body_decoding(self):
        deep = b"[" * 8000 + b"]" * 8000
        cases = {"not utf-8": b'{"qid": "\xff"}', "invalid json": b"{nope", "array": b"[1]", "null": b"null",
                 "string": b'"x"', "number": b"1", "NaN": b'{"x": NaN}', "Infinity": b'{"x": Infinity}',
                 "deep nesting": deep, "empty": b""}
        for label, raw in cases.items():
            self.assertError(self.post("/api/query", raw=raw), 400, "bad_request")
        self.assertEqual(self.call("GET", "/api/status")[0], 200, "the app stays alive after deep nesting")

    def test_routes_404_and_405(self):
        self.assertError(self.call("GET", "/api/nothing"), 404, "not_found")
        self.assertError(self.call("GET", "/api"), 404, "not_found")
        code, headers, doc = self.call("GET", "/api/query")
        self.assertEqual((code, headers["allow"]), (405, "POST"))
        self.assertEqual(doc["error"]["kind"], "method_not_allowed")
        code, headers, _ = self.call("POST", "/api/status", {})
        self.assertEqual((code, headers["allow"]), (405, "GET"))
        for method in ("HEAD", "PUT", "DELETE", "PATCH", "OPTIONS"):
            code, headers, _ = self.call(method, "/api/status")
            self.assertEqual(code, 405, method)
            self.assertEqual(headers["allow"], "GET")
        self.assertEqual(self.call("HEAD", "/nope")[0], 404)
        self.assertEqual(self.call("POST", "/", {})[0], 405)

    def test_no_cors_even_with_an_origin(self):
        _, headers, _ = self.call("GET", "/api/status", headers={"Origin": f"http://127.0.0.1:{PORT}"})
        self.assertFalse([h for h in headers if h.startswith("access-control-")])


class StaticFiles(WebCase):
    def test_whitelist_types_and_missing_files(self):
        expected = {"/": "text/html; charset=utf-8", "/static/app.css": "text/css; charset=utf-8",
                    "/static/app.js": "text/javascript; charset=utf-8",
                    "/static/fonts/AtkinsonHyperlegibleNext-Variable.woff2": "font/woff2",
                    "/static/fonts/AtkinsonHyperlegibleMono-Variable.woff2": "font/woff2"}
        for path, ctype in expected.items():
            code, headers, _ = self.call("GET", path)
            if (web.STATIC_DIR / web.STATIC_FILES[path][0]).exists():
                self.assertEqual((code, headers["content-type"]), (200, ctype), path)
            else:
                self.assertEqual(code, 404, path)
        self.assertEqual(self.call("GET", "/static/app.js?v=3")[0], self.call("GET", "/static/app.js")[0])

    def test_served_bytes_equal_the_file(self):
        with tempfile_static() as static_dir:
            (static_dir / "app.js").write_text("console.log(1)\n", encoding="utf-8")
            with mock.patch.object(web, "STATIC_DIR", static_dir):
                code, headers, body = self.call("GET", "/static/app.js")
            self.assertEqual((code, body, headers["content-type"]), (200, "console.log(1)\n", "text/javascript; charset=utf-8"))
            self.assertEqual(headers["content-length"], "15")

    def test_everything_else_is_404(self):
        for path in ("/static/../caretrack/web.py", "/static/%2e%2e/caretrack/web.py", "/static/fonts/OFL.txt",
                     "/static/", "/static", "/static/app.js/", "/static//app.js", "/index.html", "/server.py",
                     "/static/fonts/", "/caretrack/web.py", "/.git/config", "/static/..%2fserver.py"):
            self.assertEqual(self.call("GET", path)[0], 404, path)

    def test_favicon(self):
        code, headers, body = self.call("GET", "/favicon.ico")
        self.assertEqual((code, body), (204, ""))
        self.assertEqual(headers["content-length"], "0")


@contextlib.contextmanager
def tempfile_static():
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as tmp:
        yield Path(tmp)


class ApiShapes(WebCase):
    def test_status_and_questions_need_no_database(self):
        os.environ["TEAM9_DB_PASSWORD"] = "hunter2"
        code, _, doc = self.call("GET", "/api/status")
        self.assertEqual(code, 200)
        self.assertEqual(doc["connection"], {"database": "team9_app_selftest_v2_unit", "host": "127.0.0.1", "port": 3306})
        self.assertEqual((doc["user"], doc["password_set"], doc["sql_file"]),
                         ("root", True, "Team9_Health_Synthea/06_queries.sql"))
        self.assertIn("environment: TEAM9_DB_PASSWORD, TEAM9_DB_NAME", doc["sources"])
        code, _, doc = self.call("GET", "/api/questions")
        self.assertEqual([q["qid"] for q in doc["questions"]], ["Q1", "Q2", "Q3", "Q4", "Q5", "Q6"])
        self.assertEqual(doc["questions"][4]["inputs"][0]["default"], "2026-01-10")
        self.assertEqual(doc["questions"][4]["source_label"], "Project demo data")
        self.assertEqual([q["depends_on_readings"] for q in doc["questions"]],
                         [False, False, False, True, False, False])

    def test_password_never_appears_in_any_body(self):
        os.environ["TEAM9_DB_PASSWORD"] = "hunter2"
        bodies = [self.call("GET", "/api/status")[2], self.call("GET", "/api/questions")[2]]
        err = explain_error(Exception("access denied for hunter2"), self.settings())
        with mock.patch.object(web, "check_database", side_effect=err):
            bodies.append(self.call("GET", "/api/connection/test")[2])
        with mock.patch.object(web.questions, "run_question", side_effect=err):
            bodies.append(self.post("/api/query", {"qid": "Q1"})[2])
        with mock.patch.object(web.readings, "save_reading", side_effect=err):
            bodies.append(self.post("/api/reading/save", READING)[2])
        for doc in bodies:
            self.assertNotIn("hunter2", json.dumps(doc))

    def settings(self):
        return DbSettings("127.0.0.1", 3306, "root", "hunter2", "x", (), "")

    def test_no_default_database_gives_config_responses(self):
        del os.environ["TEAM9_DB_NAME"]
        code, _, doc = self.call("GET", "/api/status")
        self.assertEqual((code, doc["ok"], doc["connection"]), (200, True, None))
        self.assertEqual(doc["config_error"]["title"], "No database name is configured.")
        self.assertIn("app_v2/db.ini", " ".join(doc["config_error"]["hints"]))
        code, _, doc = self.call("GET", "/api/questions")
        self.assertEqual((code, len(doc["questions"]), doc["connection"]), (200, 6, None))
        self.assertTrue(doc["config_error"])
        for method, path, body in (("POST", "/api/query", {"qid": "Q4"}), ("GET", "/api/alerts", None),
                                   ("GET", "/api/reading/options", None), ("GET", "/api/connection/test", None),
                                   ("POST", "/api/reading/check", READING), ("POST", "/api/reading/save", READING),
                                   ("POST", "/api/reading/demo", {"example": "demo"})):
            error = self.assertError(self.call(method, path, body), 503, "config")
            self.assertIn("app_v2/db.ini", error["title"] + " ".join(error["hints"]))

    def test_database_errors_give_503(self):
        err = FriendlyDbError("Can't reach MySQL at 127.0.0.1:3999.", ["Is MySQL running?"], 2003)
        for method, path, body, target in (
                ("GET", "/api/connection/test", None, (web, "check_database")),
                ("GET", "/api/alerts", None, (web.questions, "load_alerts")),
                ("GET", "/api/reading/options", None, (web.readings, "options")),
                ("POST", "/api/query", {"qid": "Q4"}, (web.questions, "run_question")),
                ("POST", "/api/reading/check", READING, (web.readings, "check_reading")),
                ("POST", "/api/reading/demo", {"example": "demo"}, (web.readings, "demo_fill"))):
            with mock.patch.object(*target, side_effect=err):
                error = self.assertError(self.call(method, path, body), 503, "database")
            self.assertEqual((error["title"], error["hints"], error["errno"]),
                             (err.title, err.hints, 2003), path)
        with mock.patch.object(web.readings, "save_reading", side_effect=err):
            error = self.assertError(self.post("/api/reading/save", READING), 503, "database")
        self.assertTrue(error["rolled_back"])

    def test_unexpected_exception_is_internal_and_not_leaked(self):
        with mock.patch.object(web.questions, "metadata_json", side_effect=RuntimeError("secret detail")):
            code, _, doc = self.call("GET", "/api/questions")
        self.assertEqual(code, 500)
        self.assertEqual(doc["error"]["kind"], "internal")
        self.assertEqual(doc["error"]["title"], "Something went wrong in the app. The terminal shows the details.")
        self.assertNotIn("secret detail", json.dumps(doc))

    def test_query_structure_errors_are_400(self):
        for body in ({}, {"qid": 4}, {"qid": "Q9"}, {"qid": "q4"}, {"qid": "Q4", "params": []}, {"qid": ["Q4"]},
                     {"qid": "Q5", "params": {"cutoff_date": 20260110}}):
            self.assertError(self.post("/api/query", body), 400, "bad_request")
            self.assertError(self.post("/api/params/check", body), 400, "bad_request")

    def test_q5_validation_messages_through_the_api(self):
        error = self.assertError(self.post("/api/params/check", {"qid": "Q5", "params": {"cutoff_date": ""}}), 422, "validation")
        self.assertEqual(error["fields"], {"cutoff_date": "Enter a follow-up date."})
        self.assertEqual(error["title"], "Check the follow-up date.")
        error = self.assertError(self.post("/api/query", {"qid": "Q5", "params": {"cutoff_date": "2026/01/10"}}), 422, "validation")
        self.assertEqual(error["fields"], {"cutoff_date": "Enter the follow-up date as YYYY-MM-DD, for example 2026-01-10."})
        error = self.assertError(self.post("/api/query", {"qid": "Q6", "params": {"alert_id": "x"}}), 422, "validation")
        self.assertEqual(error["title"], "Choose an alert from the list.")
        self.assertEqual(error["fields"], {"alert_id": "Choose an alert from the list."})

    def test_params_check_notes(self):
        code, _, doc = self.post("/api/params/check", {"qid": "Q5", "params": {"cutoff_date": "2026-02-15"}})
        self.assertEqual((code, doc["note"]), (200, "Reviews counted: 2026-01-16 up to, not including, 2026-02-15."))
        self.assertIsNone(self.post("/api/params/check", {"qid": "Q4"})[2]["note"])
        self.assertIsNone(self.post("/api/params/check", {"qid": "Q6", "params": {"alert_id": "1"}})[2]["note"])

    def test_reading_check_is_always_200_with_field_messages(self):
        bad = {**READING, "value": "abc", "time": "abc", "date": "2026-02-30", "seq": 5}
        code, _, doc = self.post("/api/reading/check", bad)
        self.assertEqual(code, 200)
        self.assertFalse(doc["valid"])
        self.assertEqual(doc["seq"], 5)
        self.assertEqual(doc["fields"]["value"], "Enter a plain number such as 120 or 72.5.")
        self.assertEqual(doc["fields"]["time"], "Enter the time as HH:MM on a 24-hour clock, for example 08:30 (UTC).")
        self.assertEqual(doc["fields"]["date"], "2026-02-30 is not a real calendar date.")
        self.assertEqual(doc["input"], {k: bad[k] for k in READING})
        self.assertIsNone(doc["will_store"])
        for over in ({"date": "2099-01-01"}, {"date": "1999-12-31", "time": "23:59"}, {"time": "08:30+08:00"}):
            code, _, doc = self.post("/api/reading/check", {**READING, **over})
            self.assertEqual(code, 200)
            self.assertFalse(doc["valid"], over)

    def test_lone_surrogates_in_the_body_are_a_400_not_a_500(self):
        for path in ("/api/reading/check", "/api/reading/save"):
            raw = json.dumps(READING).replace(READING["metric_code"], "\\ud800").encode("utf-8")
            self.assertIn(b"\\ud800", raw)
            self.assertError(self.post(path, raw=raw), 400, "bad_request")
        self.assertEqual(self.post("/api/query", raw=b'{"qid": "\\udfff"}')[2]["error"]["title"],
                         "The request body is not valid JSON.")

    def test_huge_ids_get_the_field_message(self):
        code, _, doc = self.post("/api/query", {"qid": "Q6", "params": {"alert_id": "1" * 4400}})
        self.assertEqual(code, 422)
        self.assertEqual(doc["error"]["fields"], {"alert_id": "Choose an alert from the list."})
        code, _, doc = self.post("/api/reading/check", {**READING, "device_id": "1" * 4400})
        self.assertEqual(code, 200)
        self.assertEqual(doc["fields"]["device_id"], "Choose a device from the list.")
        self.assertNotIn("digits", json.dumps(doc))

    def test_reading_check_structure_errors_are_400(self):
        for body in ({**READING, "value": 120}, {k: v for k, v in READING.items() if k != "date"},
                     {**READING, "seq": "1"}, {**READING, "seq": True}, {**READING, "last_saved": "x"}):
            self.assertError(self.post("/api/reading/check", body), 400, "bad_request")

    def test_reading_check_without_seq_echoes_null(self):
        with mock.patch.object(web.readings, "check_reading", return_value={"valid": False, "fields": {}}):
            self.assertIsNone(self.post("/api/reading/check", READING)[2]["seq"])

    def test_save_rejects_bad_input_before_any_insert(self):
        with mock.patch.object(readings, "insert_reading") as insert:
            for over, field in (({"date": "2099-01-01"}, "observed_at"), ({"date": "1900-01-01"}, "observed_at"),
                                ({"metric_code": ""}, "metric_code"), ({"time": "08:30+08:00"}, "time"),
                                ({"value": "1e3"}, "value"), ({"device_id": "x"}, "device_id"),
                                ({"date": "2026-01-03T09:00:00+08:00"}, "date")):
                error = self.assertError(self.post("/api/reading/save", {**READING, **over}), 422, "validation")
                self.assertEqual(error["title"], "Not saved. Fix the highlighted fields.")
                self.assertIn(field, error["fields"], over)
            insert.assert_not_called()

    def test_uppercase_metric_code_is_not_changed_by_the_parser(self):
        parsed = readings.parse_reading_input({**READING, "metric_code": "PULSE"})
        self.assertEqual(parsed.metric_code, "PULSE")

    def test_save_error_mapping(self):
        dup = readings.DuplicateReading("Not saved: dup", 2, readings.Decimal("110.0000"))
        with mock.patch.object(web.readings, "save_reading", side_effect=dup):
            error = self.assertError(self.post("/api/reading/save", READING), 409, "duplicate")
        self.assertEqual(error["existing"], {"reading_id": "2", "value": "110"})
        self.assertEqual(error["title"], "Not saved: dup")
        saved = {"status": "saved", "reading_id": "7"}
        with mock.patch.object(web.readings, "save_reading", return_value=saved) as save:
            code, _, doc = self.post("/api/reading/save", {**READING, "last_saved": {"reading_id": "7"}})
        self.assertEqual((code, doc["status"], doc["reading_id"]), (200, "saved", "7"))
        self.assertEqual(save.call_args.args[2], {"reading_id": "7"})

    def test_demo(self):
        for body in ({}, {"example": "other"}, {"example": 1}):
            self.assertError(self.post("/api/reading/demo", body), 400, "bad_request")
        with mock.patch.object(web.readings, "demo_fill", side_effect=readings.DemoDataMissing("No device 2.")):
            error = self.assertError(self.post("/api/reading/demo", {"example": "demo"}), 409, "demo_data_missing")
        self.assertEqual(error["title"], "No device 2.")
        fill = {"fill": {"device_id": "2"}, "message": "m"}
        with mock.patch.object(web.readings, "demo_fill", return_value=fill) as demo:
            code, _, doc = self.post("/api/reading/demo", {"example": "duplicate"})
        self.assertEqual((code, doc["fill"], demo.call_args.args[1]), (200, {"device_id": "2"}, "duplicate"))

    def test_query_success_envelope(self):
        payload = {"qid": "Q4", "rows": []}
        with mock.patch.object(web.questions, "run_question", return_value=payload) as run:
            code, headers, doc = self.post("/api/query", {"qid": "Q4"})
        self.assertEqual(code, 200)
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["connection"]["database"], "team9_app_selftest_v2_unit")
        self.assertEqual(run.call_args.args[2:], ("Q4", {}))

    def test_connection_test_payload(self):
        info = {"version": "26.10.0", "port": 3306, "lower_case_table_names": 2, "database": "d",
                "missing_tables": []}
        with mock.patch.object(web, "check_database", return_value=info):
            code, _, doc = self.call("GET", "/api/connection/test")
        self.assertEqual(code, 200)
        self.assertEqual(doc["messages"][0]["text"], "Connected to MySQL 26.10.0 (port 3306).")
        self.assertEqual(doc["lower_case_table_names"], 2)

    def test_database_override_wins(self):
        app = web.make_app(PORT, "from_cli", real_catalog())
        self.assertEqual(call_app(app, "GET", "/api/status")[2]["connection"]["database"], "from_cli")

    def test_make_app_reads_the_team_file_once(self):
        with mock.patch.object(web, "load_queries", return_value=real_catalog()) as load:
            app = web.make_app(PORT)
            for _ in range(3):
                call_app(app, "GET", "/api/status")
        self.assertEqual(load.call_count, 1)

    def test_make_app_raises_sql_file_error_for_a_missing_file(self):
        with mock.patch.object(queries, "SQL_FILE", APP_DIR / "no_such_file.sql"):
            with self.assertRaises(SqlFileError):
                web.make_app(PORT)


class Serving(IsolatedEnv):
    def setUp(self):
        super().setUp()
        os.environ["TEAM9_DB_NAME"] = "team9_app_selftest_v2_unit"
        self.servers = []

    def tearDown(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()

    def start(self, port=None):
        port = port or free_port()
        with contextlib.redirect_stderr(io.StringIO()):
            server = serving.build_server(port, web.make_app(port, catalog=real_catalog()))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.servers.append(server)
        return port, server

    def get(self, port, path="/api/status"):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", path)
        resp = conn.getresponse()
        resp.read()
        conn.close()
        return resp.status

    def test_binds_loopback_only(self):
        port, server = self.start()
        self.assertEqual(server.server_address[0], "127.0.0.1")
        self.assertEqual(self.get(port), 200)

    def test_busy_port_makes_main_exit_2_with_one_line(self):
        for bind_host in ("127.0.0.1", "0.0.0.0"):
            with socket.socket() as holder:
                holder.bind((bind_host, 0))
                holder.listen()
                port = holder.getsockname()[1]
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    code = serving.main(["--port", str(port), "--no-browser"])
            self.assertEqual(code, 2, bind_host)
            lines = out.getvalue().strip().splitlines()
            self.assertEqual(len(lines), 1)
            self.assertIn(f"Port {port} on 127.0.0.1 is already in use", lines[0])
            self.assertIn(f"--port {port + 1}", lines[0])

    def test_port_argument_is_validated(self):
        for bad in ("80", "70000", "abc", "0"):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                serving.main(["--port", bad])

    def test_main_stops_before_binding_on_config_and_sql_errors(self):
        del os.environ["TEAM9_DB_NAME"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(serving.main(["--port", str(free_port()), "--no-browser"]), 1)
        self.assertIn("No database name is configured.", out.getvalue())
        self.assertIn("app_v2/db.ini", out.getvalue())
        os.environ["TEAM9_DB_NAME"] = "x"
        out = io.StringIO()
        missing = APP_DIR / "no_such_file.sql"
        with mock.patch.object(queries, "SQL_FILE", missing), contextlib.redirect_stdout(out):
            self.assertEqual(serving.main(["--port", str(free_port()), "--no-browser"]), 1)
        self.assertIn(str(missing.resolve()), out.getvalue())

    def test_check_py_reports_a_missing_sql_file(self):
        missing = APP_DIR / "no_such_file.sql"
        out = io.StringIO()
        with mock.patch.object(queries, "SQL_FILE", missing), mock.patch.object(sys, "argv", ["check.py"]), \
                contextlib.redirect_stdout(out):
            self.assertEqual(check.main(), 1)
        self.assertIn(str(missing.resolve()), out.getvalue())

    def test_check_py_reports_a_missing_database_name(self):
        del os.environ["TEAM9_DB_NAME"]
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["check.py"]), contextlib.redirect_stdout(out):
            self.assertEqual(check.main(), 1)
        self.assertIn("CONFIG ERROR", out.getvalue())

    def test_a_stalled_client_does_not_block_others(self):
        port, _ = self.start()
        stalled = socket.create_connection(("127.0.0.1", port))
        self.addCleanup(stalled.close)
        stalled.sendall(b"POST /api/query HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nContent-Type: application/json\r\n"
                        b"Content-Length: 100\r\n\r\n{" % port)
        silent = socket.create_connection(("127.0.0.1", port))
        self.addCleanup(silent.close)
        started = time.monotonic()
        self.assertEqual(self.get(port), 200)
        self.assertLess(time.monotonic() - started, 3)

    def test_a_stalled_socket_is_closed_after_the_timeout(self):
        port, _ = self.start()
        with mock.patch.object(serving.Handler, "timeout", 1):
            stalled = socket.create_connection(("127.0.0.1", port))
            self.addCleanup(stalled.close)
            stalled.sendall(b"POST /api/query HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nContent-Type: application/json\r\n"
                            b"Content-Length: 100\r\n\r\n{" % port)
            stalled.settimeout(6)
            started = time.monotonic()
            data = b""
            with contextlib.suppress(ConnectionError):
                while chunk := stalled.recv(4096):
                    data += chunk
            self.assertLess(time.monotonic() - started, 5)
        self.assertIn(b"400", data.split(b"\r\n")[0])

    def test_port_can_be_rebound_immediately_after_shutdown(self):
        port, server = self.start()
        self.assertEqual(self.get(port), 200)
        server.shutdown()
        server.server_close()
        self.servers.remove(server)
        again, server2 = self.start(port)
        self.assertEqual(again, port)
        self.assertEqual(self.get(port), 200)

    def test_probe_sees_a_listener_and_a_free_port(self):
        port = free_port()
        self.assertFalse(serving.port_in_use(port))
        with socket.socket() as holder:
            holder.bind(("127.0.0.1", port))
            holder.listen()
            self.assertTrue(serving.port_in_use(port))


class Subprocess(IsolatedEnv):
    def test_server_py_banner_first_response_and_clean_stop(self):
        port = free_port()
        os.environ["TEAM9_DB_PASSWORD"] = "hunter2"
        os.environ["TEAM9_DB_NAME"] = "team9_app_selftest_v2_unit"
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        started = time.monotonic()
        proc = subprocess.Popen([sys.executable, str(APP_DIR / "server.py"), "--port", str(port), "--no-browser"],
                                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            status = None
            while time.monotonic() - started < 10:
                try:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                    conn.request("GET", "/api/status")
                    status = conn.getresponse().status
                    break
                except OSError:
                    time.sleep(0.05)
            self.assertEqual(status, 200)
            self.assertLess(time.monotonic() - started, 5)
        finally:
            proc.send_signal(2)
            out, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0, err)
        self.assertIn(f"CareTrack v2 is running at http://127.0.0.1:{port}/", out)
        self.assertIn("Live data: team9_app_selftest_v2_unit on 127.0.0.1:3306 (user root, password set)", out)
        self.assertIn("Team SQL: ", out)
        self.assertIn("(Q1-Q6 loaded)", out)
        self.assertIn("Stopped.", out)
        self.assertNotIn("hunter2", out + err)


if __name__ == "__main__":
    unittest.main()
