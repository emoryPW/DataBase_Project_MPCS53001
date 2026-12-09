"""Live tests against a disposable scratch database (opt-in).

Run from the repo root, for example:
    TEAM9_TEST_DB=team9_app_selftest_build TEAM9_TEST_ALLOW_WRITES=1 \
        app_v2/.venv/bin/python -m unittest discover -s app_v2/tests -v

Skipped unless TEAM9_TEST_DB starts with 'team9_app_selftest_' AND TEAM9_TEST_ALLOW_WRITES=1.
The tests INSERT readings, so never point them at a shared or real database.

They pass on a fresh restore of the old snapshot and on a database built with load_data.py (Step 3B).
Expectations come from the database itself; the comparisons with audit.json run only on the old snapshot.
"""
import contextlib
import dataclasses
import io
import os
import random
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest import mock

from support import AUDIT, PORT, call_app, real_catalog

TEST_DB = os.environ.get("TEAM9_TEST_DB", "")
ALLOWED = (TEST_DB.startswith("team9_app_selftest_") and os.environ.get("TEAM9_TEST_ALLOW_WRITES") == "1"
           and TEST_DB != "team9_app_selftest_main")

if ALLOWED:

    os.environ["TEAM9_DB_NAME"] = TEST_DB
    os.environ.setdefault("TEAM9_DB_HOST", "127.0.0.1")
    os.environ.setdefault("TEAM9_DB_PORT", "3306")
    os.environ.setdefault("TEAM9_DB_USER", "root")
    os.environ.setdefault("TEAM9_DB_PASSWORD", "")
    _EMPTY_INI = tempfile.NamedTemporaryFile("w", suffix=".ini", delete=True)
    _EMPTY_INI.write("[client]\n")
    _EMPTY_INI.flush()
    os.environ["TEAM9_DB_CONFIG"] = _EMPTY_INI.name

SKIP_MSG = ("live DB tests are opt-in: set TEAM9_TEST_DB=team9_app_selftest_<name> and "
            "TEAM9_TEST_ALLOW_WRITES=1")


@unittest.skipUnless(ALLOWED, SKIP_MSG)
class LiveBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from caretrack import config, db, questions, readings, web
        cls.db, cls.readings, cls.questions, cls.web = db, readings, questions, web
        cls.settings = config.load_settings()
        assert cls.settings.database == TEST_DB
        cls.app = staticmethod(web.make_app(PORT, catalog=real_catalog()))
        cls._stderr = contextlib.redirect_stderr(io.StringIO())
        cls._stderr.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls._stderr.__exit__(None, None, None)

    def sql(self, sql, params=None):
        return self.db.run_select(self.settings, sql, params).rows

    def count(self, table):
        return self.sql(f"SELECT COUNT(*) FROM `{table}`")[0][0]

    def api(self, method, path, body=None, **kw):
        return call_app(self.app, method, path, body, **kw)

    def query(self, qid, params=None):
        return self.api("POST", "/api/query", {"qid": qid, "params": params or {}})

    @property
    def step3b(self):
        """True for a load_data.py build; detected exactly as load_data.py does."""
        return self.sql("SELECT COUNT(*) FROM Metric WHERE MetricCode IN ('heart_rate', 'steps')")[0][0] > 0

    def only_old_snapshot(self):
        if self.step3b:
            self.skipTest("audit.json describes the old snapshot; this database holds Step 3B load_data.py rows")

    def defaults(self):
        return {"cutoff_date": self.questions.default_cutoff(real_catalog()).isoformat(),
                "alert_id": real_catalog()["Q6"].defaults["alert_id"]}

    def next_auto_increment(self, table):
        conn = self.db.connect(self.settings, autocommit=True)
        try:
            cur = conn.cursor()
            cur.execute("SET SESSION information_schema_stats_expiry = 0")
            cur.execute("SELECT AUTO_INCREMENT FROM information_schema.TABLES "
                        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s", (table,))
            return cur.fetchone()[0]
        finally:
            conn.close()

    def q4_counts(self):
        rows = self.sql(real_catalog()["Q4"].sql)
        return {r[0]: (int(r[1]), int(r[2])) for r in rows}

    def fresh_time(self):
        """A UTC minute inside Device 2's open-ended pulse goal that no reading uses yet."""
        while True:
            t = datetime(2026, 1, 5, 0, 0) + timedelta(minutes=random.randint(0, 150 * 24 * 60))
            if not self.sql("SELECT 1 FROM Reading WHERE DeviceID=2 AND MetricCode='pulse' AND ObservedAt=%s", (t,)):
                return t

    @staticmethod
    def body(observed, value="120", device="2", metric="pulse", **extra):
        return {"device_id": device, "metric_code": metric, "value": value, "date": f"{observed:%Y-%m-%d}",
                "time": f"{observed:%H:%M}", **extra}

    def save(self, observed, value="120", **kw):
        return self.api("POST", "/api/reading/save", self.body(observed, value, **kw))

    def last_saved(self, doc):
        return {"reading_id": doc["reading_id"], "database": TEST_DB, "host": self.settings.host,
                "port": self.settings.port}


class AuditQueriesLive(LiveBase):
    """Read-only. Named so it runs before the classes that insert readings (Q4 changes with every insert)."""

    def pristine(self):
        """True while the Reading table still holds exactly the snapshot's rows (audit.json's Q4 counts)."""
        return self.count("Reading") == 500004

    def test_app_sql_with_file_defaults_equals_the_original_on_any_data(self):
        for qid, loaded in real_catalog().items():
            original = self.db.run_select(self.settings, loaded.original_sql)
            bound = self.db.run_select(self.settings, loaded.sql,
                                       self.questions.build_params(qid, self.defaults(), real_catalog()))
            self.assertEqual((bound.columns, bound.rows), (original.columns, original.rows), qid)

    def test_originals_and_app_versions_match_audit(self):
        self.only_old_snapshot()
        for qid, loaded in real_catalog().items():
            if qid == "Q4" and not self.pristine():
                continue
            expected = AUDIT[int(qid[1:]) - 1]
            for sql, params in ((loaded.original_sql, None), (loaded.sql, self.questions.build_params(
                    qid, {"cutoff_date": "2026-01-10", "alert_id": "1"}, real_catalog()))):
                res = self.db.run_select(self.settings, sql, params)
                self.assertEqual(res.columns, expected["columns"], qid)
                self.assertEqual([[str(v) for v in r] for r in res.rows],
                                 [[str(v) for v in r] for r in expected["rows"]], qid)

    def test_api_rows_equal_audit_cell_for_cell(self):
        self.only_old_snapshot()
        for n in range(1, 7):
            if n == 4 and not self.pristine():
                continue
            code, _, doc = self.query(f"Q{n}", {"alert_id": "1"} if n == 6 else {})
            self.assertEqual(code, 200)
            self.assertEqual(doc["rows"], AUDIT[n - 1]["rows"], f"Q{n}")
            self.assertEqual(doc["table"]["cells"], [[str(v) if v is not None else "—" for v in r]
                                                     for r in AUDIT[n - 1]["rows"]])
            self.assertEqual(doc["connection"], {"database": TEST_DB, "host": "127.0.0.1", "port": 3306})
            self.assertTrue(doc["receipt"].startswith(f"Fetched {doc['row_count']} row"))
            self.assertTrue(doc["sql"])
            self.assertIsNone(doc["notice"])
            self.assertFalse(doc["answer"]["fallback"])

    def test_q4_summary_sentence_on_a_step3b_build(self):
        if not self.step3b:
            self.skipTest("the multi-metric summary needs a load_data.py build")
        _, _, doc = self.query("Q4")
        rows = doc["rows"]
        out, total = sum(int(r[2]) for r in rows), sum(int(r[1]) + int(r[2]) for r in rows)
        worst = max(rows, key=lambda r: int(r[2]))
        self.assertGreater(len(rows), 1)
        self.assertEqual("".join(seg["text"] for seg in doc["answer"]["segments"]),
                         f"{out:,} of {total:,} goal-covered readings across {len(rows)} metrics were out of range; "
                         f"{worst[0]} has the most ({int(worst[2]):,}).")
        self.assertEqual([b["label"] for b in doc["figure"]["bars"]], [r[0] for r in rows])
        self.assertEqual(len(doc["table"]["cells"]), len(rows))

    def test_q4_default_sentence_and_figure(self):
        self.only_old_snapshot()
        if not self.pristine():
            self.skipTest("readings were added after the snapshot")
        _, _, doc = self.query("Q4")
        self.assertEqual(doc["answer"]["segments"], [{"text": "2", "tone": "bad"},
                                                     {"text": " of 3 pulse readings were out of range."}])
        self.assertEqual(doc["figure"]["alt"], "pulse: 1 in range (33%), 2 out of range (67%).")

    def test_q1_and_q2_figures_on_the_real_rows(self):
        _, _, q1 = self.query("Q1")
        self.assertEqual(q1["answer"]["segments"][0]["text"], "112 patients and 7,548 visits, from 1943 to 2026.")
        _, _, q2 = self.query("Q2")
        self.assertEqual([g["label"] for g in q2["figure"]["grid"]], ["0", "500", "1,000", "1,500", "2,000"])
        self.assertTrue(all(b["frac"] <= 1 for b in q2["figure"]["bars"]))
        _, _, q3 = self.query("Q3")
        self.assertEqual(len(q3["figure"]["bars"]), 10)
        self.assertTrue(all(0 <= b["frac"] <= 1 for b in q3["figure"]["bars"]))

    def test_q5_window_and_empty_date(self):
        code, _, doc = self.query("Q5", {"cutoff_date": "2026-02-15"})
        self.assertEqual(sorted(r[0] for r in doc["rows"]), ["u01", "u02"])
        self.assertEqual(doc["note"], "Reviews counted: 2026-01-16 up to, not including, 2026-02-15.")
        self.assertEqual([p["name"] for p in doc["params"]], ["cutoff_date", "window_start", "window_end"])
        self.assertEqual([p["value"] for p in doc["params"]], ["2026-02-15", "2026-01-16", "2026-02-15"])
        code, _, empty = self.query("Q5", {"cutoff_date": "2020-01-01"})
        self.assertEqual((code, empty["rows"], empty["answer"]), (200, [], None))
        self.assertIn("No demo patient is due", empty["empty_message"])
        self.assertEqual(empty["figure"]["people"], [])

    def test_q5_two_dates_match_a_hand_written_query(self):
        hand = ("SELECT u.SourceSubject, c.Name FROM `User` u JOIN Clinician c ON c.ClinicianID = u.PrimaryClinicianID "
                "WHERE u.SourceDataset = 'fixture' AND u.PrimarySince <= %s AND NOT EXISTS ("
                "SELECT 1 FROM Review r WHERE r.UserID = u.UserID AND r.ReviewedAt >= %s AND r.ReviewedAt < %s) "
                "ORDER BY u.SourceSubject")
        for cutoff in (date(2026, 1, 10), date(2026, 2, 15)):
            start = cutoff - timedelta(days=30)
            _, _, doc = self.query("Q5", {"cutoff_date": cutoff.isoformat()})
            expected = [[str(v) for v in r] for r in self.sql(hand, (cutoff, start, cutoff))]
            self.assertEqual([[str(v) for v in r] for r in doc["rows"]], expected, cutoff)
            self.assertEqual([p["value"] for p in doc["params"]],
                             [cutoff.isoformat(), start.isoformat(), cutoff.isoformat()])
        first = self.query("Q5", {"cutoff_date": "2026-01-10"})[2]["rows"]
        second = self.query("Q5", {"cutoff_date": "2026-02-15"})[2]["rows"]
        self.assertNotEqual(first, second)

    def test_q6_two_existing_alerts_and_a_missing_one(self):
        fixture = self.query("Q6", {"alert_id": "1"})[2]
        self.assertEqual((fixture["row_count"], fixture["rows"][0][0]), (1, 1))
        self.assertIsNotNone(fixture["rows"][0][5])
        bare = self.sql("SELECT a.AlertID FROM Alert a WHERE NOT EXISTS "
                        "(SELECT 1 FROM Prescription p WHERE p.AlertID = a.AlertID) ORDER BY a.AlertID LIMIT 1")
        if bare:
            alert_id = bare[0][0]
            code, _, doc = self.query("Q6", {"alert_id": str(alert_id)})
            self.assertEqual((code, doc["row_count"]), (200, 1))
            self.assertEqual(doc["rows"], [[alert_id] + [None] * 8])
            self.assertIn("no follow-up", doc["answer"]["segments"][0]["text"])
            self.assertEqual(doc["params"], [{"name": "alert_id", "value": str(alert_id)}])
        else:
            self.assertFalse(self.step3b)
        missing = self.sql("SELECT MAX(AlertID) + 1000 FROM Alert")[0][0]
        code, _, none = self.query("Q6", {"alert_id": str(missing)})
        self.assertEqual((code, none["rows"], none["empty_message"]), (200, [], "No alert with that ID exists."))

    def test_q6_chain_and_card(self):
        _, _, doc = self.query("Q6", {"alert_id": "1"})
        nodes = doc["figure"]["chains"][0]["nodes"]
        self.assertTrue(nodes[0]["sub"].startswith("Status open"), nodes[0]["sub"])
        self.assertEqual((nodes[3]["main"], nodes[3]["status"]), ("45.00", "submitted"))
        self.assertEqual(doc["params"], [{"name": "alert_id", "value": "1"}])
        self.assertEqual(doc["figure"]["card"]["amount"], "45.00")

    def test_alerts_endpoint_has_descriptive_labels(self):
        code, _, doc = self.api("GET", "/api/alerts")
        self.assertEqual(code, 200)
        alerts = doc["alerts"]
        self.assertEqual(len(alerts), self.count("Alert"))
        self.assertEqual(alerts[0], {
            "alert_id": "1", "group": self.questions.TREATMENT_GROUP,
            "short_label": "Alert 1: Demo A (u01), pulse, 2026-01-02",
            "label": "Alert 1: Demo A (u01), pulse, raised 2026-01-02 09:02 UTC, status open"})
        linked = {str(r[0]) for r in self.sql("SELECT DISTINCT AlertID FROM Prescription WHERE AlertID IS NOT NULL")}
        in_group = [a["alert_id"] for a in alerts if a["group"] == self.questions.TREATMENT_GROUP]
        self.assertEqual(set(in_group), linked)
        self.assertEqual(alerts[:len(in_group)], [a for a in alerts if a["group"] == self.questions.TREATMENT_GROUP])
        for group in {a["group"] for a in alerts}:
            ids = [int(a["alert_id"]) for a in alerts if a["group"] == group]
            self.assertEqual(ids, sorted(ids), group)

    def test_reads_write_nothing(self):
        before = (self.count("Reading"), self.count("Alert"), self.next_auto_increment("Reading"),
                  self.next_auto_increment("Alert"))
        for path in ("/api/status", "/api/questions", "/api/alerts", "/api/reading/options",
                     "/api/connection/test", "/"):
            self.assertEqual(self.api("GET", path)[0], 200, path)
        for n in range(1, 7):
            self.assertEqual(self.query(f"Q{n}", self.defaults())[0], 200)
        self.assertEqual(self.api("POST", "/api/reading/check",
                                  {**self.body(self.fresh_time(), "120"), "seq": 1})[0], 200)
        after = (self.count("Reading"), self.count("Alert"), self.next_auto_increment("Reading"),
                 self.next_auto_increment("Alert"))
        self.assertEqual(after, before)

    def test_each_run_opens_a_new_connection(self):
        calls = []
        real = self.db.connect

        def counting(*a, **k):
            calls.append(1)
            return real(*a, **k)

        with mock.patch.object(self.db, "connect", counting):
            self.query("Q1")
            first = len(calls)
            self.query("Q1")
        self.assertEqual(len(calls), 2 * first)

    def test_a_write_through_run_select_is_refused_by_mysql(self):
        with self.assertRaises(self.db.FriendlyDbError) as cm:
            self.db.run_select(self.settings, "DELETE FROM Reading WHERE ReadingID=-1")
        self.assertEqual(cm.exception.errno, 1792)
        with self.assertRaises(self.db.FriendlyDbError) as cm:
            with self.db.read_session(self.settings) as select:
                select("UPDATE Reading SET Value=Value WHERE ReadingID=-1")
        self.assertEqual(cm.exception.errno, 1792)


class OptionsAndChecksLive(LiveBase):
    def test_options(self):
        code, _, doc = self.api("GET", "/api/reading/options")
        self.assertEqual(code, 200)
        self.assertEqual([d["device_id"] for d in doc["devices"]][:2], ["1", "2"])
        self.assertEqual(len(doc["devices"]), self.count("Device"))
        self.assertEqual(doc["devices"][1]["label"], "Device 2: Demo B (u02), issued 2026-01-01, no end date")
        self.assertEqual(doc["devices"][1]["short_label"], "Device 2: Demo B (u02)")
        self.assertEqual(doc["devices"][1]["end_date"], None)
        self.assertEqual(len(doc["metrics"]), self.count("Metric"))
        self.assertIn({"code": "pulse", "name": "Pulse", "unit": "bpm", "label": "Pulse (bpm)"}, doc["metrics"])
        self.assertRegex(doc["now_utc"]["date"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertRegex(doc["now_utc"]["time"], r"^\d{2}:\d{2}$")

    def check(self, observed, value="120", **kw):
        seq = kw.pop("seq", 1)
        code, _, doc = self.api("POST", "/api/reading/check", {**self.body(observed, value, **kw), "seq": seq})
        self.assertEqual(code, 200)
        self.assertEqual(doc["seq"], seq)
        return doc

    def test_in_goal_and_out_of_goal(self):
        at = self.fresh_time()
        out = self.check(at, "120")
        self.assertTrue(out["valid"])
        self.assertEqual(out["will_store"], f"Saving will store: 120 bpm Pulse for Device 2 at {at:%Y-%m-%d %H:%M} UTC.")
        self.assertEqual([m["code"] for m in out["messages"]], ["goal"])
        self.assertEqual(out["messages"][0]["text"],
                         "Demo B has a Pulse goal of 50–100 bpm at that time (Goal 2). 120 is outside the "
                         "range, so question 4 will count it as out of range.")
        self.assertTrue(out["gauge"]["wide"]["marker"]["outside"])
        self.assertEqual(out["gauge"]["alt"], "Value 120 bpm, outside goal. Goal range 50 to 100 bpm.")
        inside = self.check(at, "75")
        self.assertIn("inside the range, so question 4 will count it as in range.", inside["messages"][0]["text"])
        self.assertFalse(inside["gauge"]["wide"]["marker"]["outside"])

    def test_duplicate_and_unknown_slots(self):
        dup = self.check(datetime(2026, 1, 2, 9, 1), "110", device="1")
        self.assertEqual(dup["duplicate"], {"reading_id": "2", "value": "110", "is_last_saved": False})
        self.assertEqual(dup["messages"][-1]["code"], "duplicate")
        self.assertEqual(dup["messages"][-1]["text"],
                         "Device 1 already has a Pulse reading at 2026-01-02 09:01 UTC (ReadingID 2, value 110). "
                         "Saving will be rejected. Choose a different time.")
        self.assertNotIn("goal", [m["code"] for m in dup["messages"]])

    def test_no_goal_and_device_window(self):
        no_goal = self.check(datetime(2026, 3, 10, 8, 30), "75", device="1")
        self.assertEqual([m["code"] for m in no_goal["messages"]], ["no_goal"])
        self.assertIsNone(no_goal["gauge"]["wide"]["band"])
        early = self.check(datetime(2025, 12, 25, 8, 30), "75")
        self.assertEqual(early["messages"][0]["code"], "device_window")
        self.assertIn("issued 2026-01-01, no end date", early["messages"][0]["text"])

    def test_invalid_fields_and_unknown_ids(self):
        at = self.fresh_time()
        bad = self.check(at, "abc")
        self.assertFalse(bad["valid"])
        self.assertIn("value", bad["fields"])
        self.assertEqual(self.check(at, "5", device="999")["fields"],
                         {"device_id": "Device 999 does not exist in this database. Reload the page to refresh the list."})
        self.assertEqual(self.check(at, "5", metric="PULSE")["fields"],
                         {"metric_code": "'PULSE' is not a metric code in this database (codes are case-sensitive). "
                                         "Choose a metric from the list."})
        for observed in (datetime(2099, 1, 1, 8, 30), datetime(1999, 12, 31, 23, 59)):
            self.assertIn("observed_at", self.check(observed, "5")["fields"])

    def test_check_never_writes(self):
        before = self.count("Reading")
        self.check(self.fresh_time(), "120")
        self.assertEqual(self.count("Reading"), before)


class InsertLive(LiveBase):
    def test_save_then_already_saved_then_duplicate(self):
        observed = self.fresh_time()
        before = {t: self.count(t) for t in ("Reading", "Alert", "Claim")}
        q4_before = self.q4_counts()["pulse"]
        code, _, saved = self.save(observed, "120")
        self.assertEqual(code, 200, saved)
        self.assertEqual(saved["status"], "saved")
        rid = saved["reading_id"]
        self.assertEqual(saved["message"], f"Saved! New ReadingID {rid}.")
        stored = {f["name"]: f["value"] for f in saved["stored_row"]["fields"]}
        row = self.sql("SELECT ReadingID, DeviceID, UserID, MetricCode, ObservedAt, Value, TimeBasis "
                       "FROM Reading WHERE ReadingID=%s", (int(rid),))[0]
        self.assertEqual(stored, {"ReadingID": rid, "DeviceID": "2", "UserID": "2", "MetricCode": "pulse",
                                  "ObservedAt": f"{observed:%Y-%m-%d %H:%M}:00", "Value": "120.0000",
                                  "TimeBasis": "UTC"})
        self.assertEqual([str(v) for v in row], [stored[k] for k in stored if k != "ObservedAt"][:4]
                         + [str(row[4]), "120.0000", "UTC"])
        self.assertEqual(self.count("Reading"), before["Reading"] + 1)
        self.assertEqual((self.count("Alert"), self.count("Claim")), (before["Alert"], before["Claim"]))
        self.assertEqual(self.q4_counts()["pulse"][1], q4_before[1] + 1)

        self.assertIsInstance(rid, str)

        ls = self.last_saved(saved)
        code, _, again = self.save(observed, "120", last_saved=ls)
        self.assertEqual((code, again["status"], again["reading_id"]), (200, "already_saved", rid))
        self.assertEqual(again["message"], f"Already saved as ReadingID {rid}. Nothing new was added.")
        self.assertEqual(again["stored_row"], saved["stored_row"])
        self.assertEqual(self.count("Reading"), before["Reading"] + 1)

        code, _, doc = self.save(observed, "120")
        self.assertEqual(code, 409)
        self.assertEqual(doc["error"]["kind"], "duplicate")
        self.assertEqual(doc["error"]["existing"], {"reading_id": rid, "value": "120"})
        code, _, doc = self.save(observed, "121", last_saved=ls)
        self.assertEqual(code, 409)
        wrong_db = {**ls, "database": "team9_app_selftest_other"}
        self.assertEqual(self.save(observed, "120", last_saved=wrong_db)[0], 409)
        self.assertEqual(self.save(observed, "120", last_saved={**ls, "port": 3999})[0], 409)
        self.assertEqual(self.count("Reading"), before["Reading"] + 1)

        check = self.api("POST", "/api/reading/check", {**self.body(observed), "last_saved": ls, "seq": 3})[2]
        self.assertEqual(check["duplicate"], {"reading_id": rid, "value": "120", "is_last_saved": True})
        self.assertEqual(check["messages"][0]["text"], f"This is the reading you just saved (ReadingID {rid}).")
        blocked = self.api("POST", "/api/reading/check", {**self.body(observed, "121"), "last_saved": ls, "seq": 4})[2]
        self.assertFalse(blocked["duplicate"]["is_last_saved"])

    def test_duplicate_example_is_rejected_without_consuming_an_id(self):
        before = self.count("Reading")
        first = self.save(self.fresh_time(), "101")[2]
        code, _, doc = self.api("POST", "/api/reading/save",
                                self.body(datetime(2026, 1, 2, 9, 1), "110", device="1"))
        self.assertEqual(code, 409)
        self.assertIn("(ReadingID 2, value 110)", doc["error"]["title"])
        self.assertEqual(doc["error"]["title"],
                         "Not saved: Device 1 already has a Pulse reading at 2026-01-02 09:01 UTC (ReadingID 2, "
                         "value 110). Each device can record a metric only once per timestamp. "
                         "Choose a different time.")
        second = self.save(self.fresh_time(), "102")[2]
        self.assertEqual(int(second["reading_id"]), int(first["reading_id"]) + 1)
        self.assertEqual(self.count("Reading"), before + 2)

    def test_validation_matrix_changes_nothing(self):
        before = self.count("Reading")
        good = self.body(self.fresh_time())
        for over, field in (({"value": ""}, "value"), ({"value": "abc"}, "value"), ({"value": "-1"}, "value"),
                            ({"value": "1.23456"}, "value"), ({"value": "1e3"}, "value"),
                            ({"date": "2099-01-01"}, "observed_at"), ({"date": "1900-01-01"}, "observed_at"),
                            ({"date": "2026-02-30"}, "date"), ({"time": "25:00"}, "time"),
                            ({"time": "08:30+08:00"}, "time"), ({"date": "2026-01-03T09:00:00+08:00"}, "date"),
                            ({"metric_code": ""}, "metric_code"), ({"device_id": "abc"}, "device_id")):
            code, _, doc = self.api("POST", "/api/reading/save", {**good, **over})
            self.assertEqual(code, 422, over)
            self.assertIn(field, doc["error"]["fields"], over)
        future = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=2)
        self.assertEqual(self.save(future, "100")[0], 422)
        for over, field in (({"metric_code": "PULSE"}, "metric_code"), ({"metric_code": "no_such_metric"}, "metric_code"),
                            ({"device_id": "987654"}, "device_id")):
            code, _, doc = self.api("POST", "/api/reading/save", {**good, **over})
            self.assertEqual(code, 422, over)
            self.assertIn(field, doc["error"]["fields"], over)
        self.assertEqual(self.count("Reading"), before)

    def test_the_submitted_date_is_never_replaced(self):
        observed = self.fresh_time()
        code, _, doc = self.save(observed, "99")
        self.assertEqual(code, 200)
        self.assertEqual(doc["stored_row"]["fields"][4]["value"], f"{observed:%Y-%m-%d %H:%M}:00")

    def test_failure_before_commit_rolls_back(self):
        real = self.readings.connect
        observed = self.fresh_time()
        before = self.count("Reading")

        class Proxy:
            def __init__(self, conn):
                self._c = conn

            def commit(self):
                import mysql.connector
                raise mysql.connector.Error("simulated failure before commit", errno=2013)

            def __getattr__(self, name):
                return getattr(self._c, name)

        with mock.patch.object(self.readings, "connect", lambda *a, **k: Proxy(real(*a, **k))):
            code, _, doc = self.save(observed, "111")
        self.assertEqual(code, 503)
        self.assertEqual(doc["error"]["kind"], "database")
        self.assertTrue(doc["error"]["rolled_back"])
        self.assertEqual(doc["error"]["errno"], 2013)
        self.assertEqual(self.count("Reading"), before)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM Reading WHERE DeviceID=2 AND ObservedAt=%s", (observed,))[0][0], 0)

    def test_saved_even_if_the_reread_fails(self):
        observed = self.fresh_time()
        before = self.count("Reading")
        with mock.patch.object(self.readings, "fetch_reading",
                               side_effect=self.db.FriendlyDbError("Lost connection", [], 2013)):
            code, _, doc = self.save(observed, "120")
        self.assertEqual((code, doc["status"]), (200, "saved"))
        self.assertIsNone(doc["stored_row"])
        self.assertEqual(doc["note"], "The reading was committed, but the stored row could not be re-read just now.")
        self.assertEqual(self.count("Reading"), before + 1)

    def test_direct_insert_with_bypassed_values_is_still_validated(self):
        rd = self.readings
        before = self.count("Reading")
        at = self.fresh_time()
        for value, observed in ((Decimal("-5"), at), (Decimal("1.23456"), at), (Decimal("1"), datetime(2099, 1, 1)),
                                (Decimal("1"), datetime(1900, 1, 1))):
            with self.assertRaises(rd.ValidationError):
                rd.insert_reading(self.settings, rd.ReadingInput(2, "pulse", value, observed, {}))
        self.assertEqual(self.count("Reading"), before)
        self.assertEqual(rd.insert_reading(self.settings, rd.ReadingInput(987654, "pulse", Decimal(1), at, {})).status,
                         "device_missing")
        self.assertEqual(rd.insert_reading(self.settings, rd.ReadingInput(2, "PULSE", Decimal(1), at, {})).status,
                         "metric_missing")
        self.assertEqual(self.count("Reading"), before)

    def test_simultaneous_duplicate_is_reported_as_duplicate(self):
        """A 1062 raised by the INSERT itself (a race) still becomes a duplicate, not an error."""
        import mysql.connector
        rd = self.readings
        observed = self.fresh_time()
        winner = self.save(observed, "70")[2]
        r = rd.ReadingInput(2, "pulse", Decimal("70"), observed, {})
        real_connect = rd.connect

        class Racy:
            """Hides the existing row from the pre-insert SELECT so the INSERT hits the unique key."""

            def __init__(self, conn):
                self._c = conn
                self.hidden = False

            def cursor(self):
                cur = self._c.cursor()
                real_execute = cur.execute
                state = self

                class Cur:
                    def execute(_, sql, params=None):
                        if sql == rd.EXISTING_SQL and not state.hidden:
                            state.hidden = True
                            return real_execute("SELECT ReadingID, Value FROM Reading WHERE 1=0")
                        return real_execute(sql, params)

                    def __getattr__(_, name):
                        return getattr(cur, name)

                return Cur()

            def __getattr__(self, name):
                return getattr(self._c, name)

        with mock.patch.object(rd, "connect", lambda *a, **k: Racy(real_connect(*a, **k))):
            outcome = rd.insert_reading(self.settings, r)
        self.assertEqual((outcome.status, str(outcome.existing_reading_id)), ("duplicate", winner["reading_id"]))


class DemoLive(LiveBase):
    def test_demo_buttons_only_fill(self):
        before = self.count("Reading")
        code, _, dup = self.api("POST", "/api/reading/demo", {"example": "duplicate"})
        self.assertEqual(code, 200)
        self.assertEqual(dup["fill"], {"device_id": "1", "metric_code": "pulse", "value": "110",
                                       "date": "2026-01-02", "time": "09:01"})
        code, _, demo = self.api("POST", "/api/reading/demo", {"example": "demo"})
        self.assertEqual(code, 200)
        self.assertEqual({k: v for k, v in demo["fill"].items() if k != "time"},
                         {"device_id": "2", "metric_code": "pulse", "value": "120", "date": "2026-01-05"})
        self.assertGreaterEqual(demo["fill"]["time"], "08:30")
        self.assertEqual(demo["message"], "Filled in the demo example. Nothing is saved until you click Save reading.")
        self.assertEqual(self.count("Reading"), before)

    def test_demo_fill_moves_to_the_first_free_minute(self):
        first = self.api("POST", "/api/reading/demo", {"example": "demo"})[2]["fill"]
        self.assertEqual(self.sql("SELECT COUNT(*) FROM Reading WHERE DeviceID=2 AND MetricCode='pulse' AND "
                                  "ObservedAt=%s", (datetime.strptime(f"{first['date']} {first['time']}", "%Y-%m-%d %H:%M"),))[0][0], 0)
        self.assertEqual(self.api("POST", "/api/reading/save", first)[0], 200)
        second = self.api("POST", "/api/reading/demo", {"example": "demo"})[2]["fill"]
        self.assertGreater(second["time"], first["time"])

    def test_q4_grows_after_a_demo_insert(self):
        before = self.q4_counts()["pulse"][1]
        fill = self.api("POST", "/api/reading/demo", {"example": "demo"})[2]["fill"]
        self.api("POST", "/api/reading/save", fill)
        _, _, doc = self.query("Q4")
        self.assertEqual({r[0]: int(r[2]) for r in doc["rows"]}["pulse"], before + 1)

    def test_q4_demo_with_any_goal_in_the_database(self):
        """Run Q4, add one out-of-range reading inside an active goal, run Q4 again."""


        goals = self.sql(
            "SELECT g.MetricCode, g.UpperBound, g.StartsAt, g.EndsAt, d.DeviceID FROM Goal g "
            "JOIN Device d ON d.UserID = g.UserID JOIN `User` u ON u.UserID = g.UserID "
            "WHERE g.StartsAt < UTC_TIMESTAMP() AND g.UpperBound < 99999 "
            "AND (g.EndsAt IS NULL OR g.EndsAt > '2000-01-02') "
            "AND d.IssueDate <= GREATEST(g.StartsAt, TIMESTAMP('2000-01-01'))"
            "AND (d.EndDate IS NULL OR d.EndDate >= DATE(COALESCE(g.EndsAt, UTC_TIMESTAMP()))) "
            "ORDER BY u.SourceDataset = 'fixture', g.GoalID, d.DeviceID LIMIT 1")
        self.assertTrue(goals, "the database has no goal with a device in service for it")
        metric, upper, starts, ends, device = goals[0]
        starts = max(starts, datetime(2000, 1, 1))
        now = datetime.now(timezone.utc).replace(tzinfo=None, second=0, microsecond=0)
        last = min(ends or now, now) - timedelta(minutes=1)
        minutes = int((last - starts).total_seconds() // 60)
        while True:
            at = starts.replace(second=0, microsecond=0) + timedelta(minutes=random.randint(0, max(minutes, 0)))
            if not self.sql("SELECT 1 FROM Reading WHERE DeviceID=%s AND MetricCode=%s AND ObservedAt=%s",
                            (device, metric, at)):
                break
        before = self.q4_counts()[metric]
        _, _, first = self.query("Q4")
        code, _, saved = self.save(at, str(upper + 1), device=str(device), metric=metric)
        self.assertEqual(code, 200, saved)
        _, _, second = self.query("Q4")
        after = self.q4_counts()[metric]
        self.assertEqual(after, (before[0], before[1] + 1))
        row = {r[0]: (int(r[1]), int(r[2])) for r in second["rows"]}[metric]
        self.assertEqual(row, after)
        self.assertEqual(sum(int(r[2]) for r in second["rows"]), sum(int(r[2]) for r in first["rows"]) + 1)

    def test_missing_data_says_so(self):
        rd = self.readings
        with mock.patch.object(rd, "_device_row", return_value=None):
            code, _, doc = self.api("POST", "/api/reading/demo", {"example": "demo"})
        self.assertEqual((code, doc["error"]["kind"]), (409, "demo_data_missing"))
        self.assertEqual(doc["error"]["title"], "The demo example needs Device 2 and the Pulse metric, but this "
                                                "database has no Device 2. Fill in the form by hand.")
        with mock.patch.object(rd, "_existing_row", return_value=None):
            code, _, doc = self.api("POST", "/api/reading/demo", {"example": "duplicate"})
        self.assertEqual(code, 409)
        self.assertIn("would not be a duplicate", doc["error"]["title"])
        with mock.patch.object(rd, "pick_free_minute", return_value=None):
            code, _, doc = self.api("POST", "/api/reading/demo", {"example": "demo"})
        self.assertEqual(code, 409)
        self.assertIn("Every minute from 08:30 on 2026-01-05", doc["error"]["title"])


class ConnectionLive(LiveBase):
    def test_wrong_port_and_unknown_db_are_friendly(self):
        for changes, needle in (({"port": 1, "password": "topsecret"}, "Can't reach MySQL"),
                                ({"database": "team9_app_selftest_does_not_exist"}, "does not exist")):
            s = dataclasses.replace(self.settings, **changes)
            with self.assertRaises(self.db.FriendlyDbError) as cm:
                self.db.run_select(s, "SELECT 1")
            text = cm.exception.title + " ".join(cm.exception.hints)
            self.assertIn(needle, text)
            self.assertNotIn("topsecret", text)

    def test_api_503_when_mysql_is_unreachable(self):
        with mock.patch.dict(os.environ, {"TEAM9_DB_PORT": "1"}):
            code, _, doc = self.api("GET", "/api/connection/test")
            self.assertEqual((code, doc["error"]["kind"]), (503, "database"))
            self.assertEqual(self.api("POST", "/api/query", {"qid": "Q4"})[0], 503)
            self.assertEqual(self.api("GET", "/api/status")[0], 200)
            self.assertEqual(self.api("GET", "/api/questions")[0], 200)
            code, _, doc = self.api("POST", "/api/reading/save", self.body(self.fresh_time()))
            self.assertEqual((code, doc["error"]["rolled_back"]), (503, True))

    def test_connection_test_endpoint(self):
        code, _, doc = self.api("GET", "/api/connection/test")
        self.assertEqual(code, 200)
        self.assertEqual((doc["lower_case_table_names"], doc["missing_tables"], doc["database"]), (2, [], TEST_DB))
        self.assertEqual(doc["messages"][0]["level"], "success")
        self.assertEqual(doc["messages"][-1]["text"], "All expected Team 9 tables are present.")

    def test_header_database_is_in_every_response(self):
        for path in ("/api/status", "/api/alerts", "/api/reading/options"):
            self.assertEqual(self.api("GET", path)[2]["connection"]["database"], TEST_DB)


if __name__ == "__main__":
    unittest.main()
