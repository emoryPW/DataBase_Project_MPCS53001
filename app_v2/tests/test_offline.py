"""Offline tests (no database needed). Run from the repo root:
    PYTHONDONTWRITEBYTECODE=1 app_v2/.venv/bin/python -m unittest discover -s app_v2/tests -v
"""
import os
import re
import unittest
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest import mock

from support import APP_DIR, REPO_DIR, SQL_FILE, IsolatedEnv, real_catalog

from caretrack import config, db, display, questions, readings, serving, validation
from caretrack.queries import parse_queries
from caretrack.validation import ValidationError, parse_date, parse_id, parse_time, parse_value


class Config(IsolatedEnv):
    def test_ini_then_env_then_override(self):
        self.ini.write_text("[client]\nhost = 10.0.0.5\nport = 3310\nuser = bob\npassword = \"s3cret\"\n"
                            "[team9_app]\ndatabase = mydb\n", encoding="utf-8")
        s = config.load_settings()
        self.assertEqual((s.host, s.port, s.user, s.password, s.database),
                         ("10.0.0.5", 3310, "bob", "s3cret", "mydb"))
        os.environ["TEAM9_DB_PORT"] = "3311"
        os.environ["TEAM9_DB_NAME"] = "other"
        s = config.load_settings()
        self.assertEqual((s.port, s.database), (3311, "other"))
        s = config.load_settings("from_cli")
        self.assertEqual(s.database, "from_cli")
        self.assertIn("command-line --database", s.sources)

    def test_reread_between_calls(self):
        os.environ["TEAM9_DB_NAME"] = "first"
        self.assertEqual(config.load_settings().database, "first")
        os.environ["TEAM9_DB_NAME"] = "second"
        self.assertEqual(config.load_settings().database, "second")

    def test_describe_and_public_hide_password(self):
        os.environ["TEAM9_DB_NAME"] = "d"
        os.environ["TEAM9_DB_PASSWORD"] = "hunter2"
        s = config.load_settings()
        for text in (s.describe(), repr(s), str(s.public())):
            self.assertNotIn("hunter2", text)
        self.assertIn("password: set", s.describe())
        self.assertEqual(s.public()["password_set"], True)
        self.assertEqual(set(s.public()), {"host", "port", "user", "database", "password_set", "sources"})

    def test_defaults_without_file(self):
        os.environ["TEAM9_DB_NAME"] = "d"
        os.environ.pop("TEAM9_DB_CONFIG", None)
        with mock.patch.object(config, "DEFAULT_CONFIG_PATH", self.tmp / "absent.ini"):
            s = config.load_settings()
        self.assertFalse(s.config_loaded)
        self.assertFalse(any("config file" in src for src in s.sources), s.sources)
        self.assertEqual((s.host, s.port, s.user, s.password), ("127.0.0.1", 3306, "root", ""))
        self.assertIn("password: not set", s.describe())

    def test_default_ini_path_is_in_app_v2(self):
        self.assertEqual(config.DEFAULT_CONFIG_PATH, APP_DIR / "db.ini")

    def test_invalid_port_and_missing_db(self):
        os.environ["TEAM9_DB_NAME"] = "d"
        os.environ["TEAM9_DB_PORT"] = "abc"
        with self.assertRaises(config.ConfigError):
            config.load_settings()
        os.environ["TEAM9_DB_PORT"] = "3306"
        del os.environ["TEAM9_DB_NAME"]
        with self.assertRaises(config.ConfigError) as cm:
            config.load_settings()
        self.assertIn("app_v2/db.ini", str(cm.exception))
        self.assertNotIn("app/db.ini", str(cm.exception).replace("app_v2/db.ini", ""))
        self.assertEqual(cm.exception.title, "No database name is configured.")
        self.assertTrue(cm.exception.hints)

    def test_missing_config_file_from_env_is_an_error(self):
        os.environ["TEAM9_DB_NAME"] = "d"
        os.environ["TEAM9_DB_CONFIG"] = str(self.tmp / "nope.ini")
        with self.assertRaises(config.ConfigError) as cm:
            config.load_settings()
        self.assertIn("nope.ini", str(cm.exception))
        self.assertIn("TEAM9_DB_CONFIG", str(cm.exception))

    def test_config_path_that_is_a_directory(self):
        os.environ["TEAM9_DB_NAME"] = "d"
        os.environ["TEAM9_DB_CONFIG"] = str(self.tmp)
        with self.assertRaises(config.ConfigError) as cm:
            config.load_settings()
        self.assertIn("is not an existing file", str(cm.exception))

    def test_unreadable_config_file_is_an_error(self):
        if os.name == "nt" or os.geteuid() == 0:
            self.skipTest("cannot make a file unreadable here")
        self.ini.chmod(0)
        try:
            with self.assertRaises(config.ConfigError):
                config.load_settings()
        finally:
            self.ini.chmod(0o600)


class FakeErr(Exception):
    def __init__(self, errno, msg):
        super().__init__(msg)
        self.errno, self.msg = errno, msg


class ExplainError(unittest.TestCase):
    def settings(self, port=3306):
        return config.DbSettings("127.0.0.1", port, "root", "hunter2", "mydb", (), "app_v2/db.ini")

    def test_titles(self):
        s = self.settings()
        self.assertIn("Can't reach MySQL at 127.0.0.1:3306", db.explain_error(FakeErr(2003, "x"), s).title)
        self.assertIn("rejected user 'root'", db.explain_error(FakeErr(1045, "x"), s).title)
        self.assertIn("'mydb' does not exist", db.explain_error(FakeErr(1049, "x"), s).title)
        self.assertIn("Team 9 tables", db.explain_error(FakeErr(1146, "x"), s).title)
        self.assertIn("app_v2/README.md section 5", " ".join(db.explain_error(FakeErr(1146, "x"), s).hints))

    def test_never_contains_password(self):
        s = self.settings()
        for no in (2003, 1045, 1049, 1146, 1044, 2013, 9999):
            e = db.explain_error(FakeErr(no, "bad hunter2 thing"), s)
            self.assertNotIn("hunter2", e.title + " ".join(e.hints), no)
        self.assertIn("app_v2/db.example.ini", " ".join(db.explain_error(FakeErr(2003, "x"), self.settings()).hints))

    def test_to_error_shape(self):
        e = db.explain_error(FakeErr(2003, "x"), self.settings())
        self.assertEqual(e.to_error(), {"kind": "database", "title": e.title, "hints": e.hints, "errno": 2003})

    def test_hints_without_loaded_file_do_not_point_at_it(self):
        s = config.DbSettings("127.0.0.1", 3306, "root", "hunter2", "mydb", (), "/tmp/missing/db.ini", False)
        for no in (2003, 2005, 1045, 1049):
            e = db.explain_error(FakeErr(no, "x"), s)
            text = e.title + " ".join(e.hints)
            self.assertNotIn("/tmp/missing/db.ini", text, no)
            self.assertNotIn("--defaults-file", text, no)
            self.assertIn("app_v2/db.example.ini", text, no)
        loaded = config.DbSettings("127.0.0.1", 3306, "root", "hunter2", "mydb", (), "/x/db.ini", True)
        self.assertIn("--defaults-file=/x/db.ini", " ".join(db.explain_error(FakeErr(1049, "x"), loaded).hints))

    def test_lost_connection_hint_has_details_and_no_password(self):
        e = db.explain_error(FakeErr(2013, "Lost connection, hunter2 was sent"), self.settings())
        text = " ".join(e.hints)
        self.assertIn("Details: Lost connection", text)
        self.assertIn("really a MySQL server", text)
        self.assertNotIn("hunter2", text + e.title)

    def test_teammate_port_hint_only_for_port_33539(self):
        self.assertNotIn("33539", " ".join(db.explain_error(FakeErr(2003, "x"), self.settings()).hints))
        self.assertIn("33539", " ".join(db.explain_error(FakeErr(2003, "x"), self.settings(33539)).hints))

    def test_connection_messages(self):
        info = {"version": "26.10.0", "port": 3306, "lower_case_table_names": 2, "database": "d",
                "missing_tables": []}
        msgs = db.connection_messages(info)
        self.assertEqual(msgs[0], {"level": "success", "text": "Connected to MySQL 26.10.0 (port 3306)."})
        self.assertEqual(msgs[1]["text"], "Database d. lower_case_table_names is 2.")
        self.assertEqual(msgs[-1]["text"], "All expected Team 9 tables are present.")
        self.assertEqual(len(msgs), 3)
        bad = db.connection_messages({**info, "lower_case_table_names": 0, "missing_tables": ["reading", "goal"]})
        self.assertEqual([m["level"] for m in bad], ["success", "info", "warning", "warning"])
        self.assertIn("app_v2/README.md", bad[2]["text"])
        self.assertEqual(bad[3]["text"], "Missing tables: reading, goal")


class Value(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(parse_value(" 120 "), Decimal("120"))
        self.assertEqual(parse_value("72.5"), Decimal("72.5"))
        self.assertEqual(parse_value("0"), Decimal("0"))
        self.assertEqual(parse_value("0.0001"), Decimal("0.0001"))
        self.assertEqual(parse_value("9999999999.9999"), Decimal("9999999999.9999"))

    def test_rejects_with_exact_messages(self):
        plain = "Enter a plain number such as 120 or 72.5."
        noexp = "Enter a plain number such as 120 or 72.5 (no exponent, NaN or infinity)."
        cases = {"": "Enter a value.", "  ": "Enter a value.", "-5": "The value cannot be negative.",
                 "1e3": noexp, "1E3": noexp, "NaN": noexp, "inf": noexp, "Infinity": noexp, "+inf": noexp,
                 "1.23456": "Use at most 4 digits after the decimal point.",
                 "10000000000": "That number is too large to store (maximum 9999999999.9999).",
                 "abc": plain, "1,5": plain, ".5": plain, "5.": plain, "+5": plain, "1 2": plain,
                 "1_000": plain, "7.": plain, "0x10": plain, "120\n5": plain,
                 "٣٣": plain, "１２０": plain, "१२०": plain, "1.١": plain}
        for text, message in cases.items():
            with self.assertRaises(ValueError, msg=repr(text)) as cm:
                parse_value(text)
            self.assertEqual(str(cm.exception), message, repr(text))

    def test_trailing_newline_is_whitespace_not_part_of_the_number(self):
        self.assertEqual(parse_value("115\n"), Decimal("115"))


class DateAndTime(unittest.TestCase):
    def test_dates(self):
        self.assertEqual(parse_date("2026-01-05", empty_msg="x"), date(2026, 1, 5))
        for text in ("2026-1-5", "20260105", "2026/01/05", "2026-01-05T09:00:00+08:00", "12026-01-05",
                     "١٢٣٤-٠١-٠٥", "2026-01-05 ", "05-01-2026"):
            if text == "2026-01-05 ":
                self.assertEqual(parse_date(text, empty_msg="x"), date(2026, 1, 5))
                continue
            with self.assertRaises(ValueError, msg=text) as cm:
                parse_date(text, empty_msg="x")
            self.assertEqual(str(cm.exception), "Enter the date as YYYY-MM-DD, for example 2026-01-05.", text)
        with self.assertRaises(ValueError) as cm:
            parse_date("2026-02-30", empty_msg="x")
        self.assertEqual(str(cm.exception), "2026-02-30 is not a real calendar date.")
        with self.assertRaises(ValueError) as cm:
            parse_date("", empty_msg="Enter the date please.")
        self.assertEqual(str(cm.exception), "Enter the date please.")

    def test_times(self):
        self.assertEqual(parse_time("08:30"), time(8, 30))
        self.assertEqual(parse_time("23:59"), time(23, 59))
        for text in ("8:30", "24:00", "08:60", "08:30:15", "08:30Z", "08:30+08:00", "0830", "08.30", "٠٨:٣٠"):
            with self.assertRaises(ValueError, msg=text) as cm:
                parse_time(text)
            self.assertEqual(str(cm.exception),
                             "Enter the time as HH:MM on a 24-hour clock, for example 08:30 (UTC).", text)
        with self.assertRaises(ValueError) as cm:
            parse_time("")
        self.assertEqual(str(cm.exception), "Enter the observation time.")

    def test_observed_range(self):
        now = datetime(2026, 1, 5, 12, 0)
        validation.check_observed_range(datetime(2000, 1, 1, 0, 0), now)
        validation.check_observed_range(now + timedelta(minutes=5), now)
        for bad in (datetime(1999, 12, 31, 23, 59), datetime(1900, 1, 1), now + timedelta(minutes=6),
                    datetime(2099, 1, 1)):
            with self.assertRaises(ValueError, msg=str(bad)):
                validation.check_observed_range(bad, now)
        with self.assertRaises(ValueError) as cm:
            validation.check_observed_range(now + timedelta(minutes=6), now)
        self.assertEqual(str(cm.exception), "The observation time can't be more than 5 minutes in the future "
                                            "(times are UTC; it is now 2026-01-05 12:00 UTC).")
        with self.assertRaises(ValueError) as cm:
            validation.check_observed_range(datetime(1999, 12, 31, 23, 59), now)
        self.assertEqual(str(cm.exception), "The observation time must be on or after 2000-01-01 00:00 UTC.")

    def test_parse_id(self):
        self.assertEqual(parse_id(3, "m"), 3)
        self.assertEqual(parse_id("3", "m"), 3)
        self.assertEqual(parse_id(" 7 ", "m"), 7)
        for bad in (True, False, 1.5, "1.5", [1], "", 0, -1, "0", "-1", "١", None, {}, 18446744073709551616, "x1",
                    "9" * 21, "0" * 25 + "1" * 4400, "1" * 4400):
            with self.assertRaises(ValueError, msg=repr(bad)) as cm:
                parse_id(bad, "msg")
            self.assertEqual(str(cm.exception), "msg")


class Questions(unittest.TestCase):
    def test_six_questions_with_sources(self):
        self.assertEqual([q.qid for q in questions.QUESTIONS], ["Q1", "Q2", "Q3", "Q4", "Q5", "Q6"])
        self.assertEqual([q.source for q in questions.QUESTIONS], ["synthea"] * 3 + ["all", "demo", "all"])
        self.assertEqual([q.short_title for q in questions.QUESTIONS],
                         ["Cohort size and visit dates", "Top 10 medications", "Busiest 10 visits",
                          "Readings inside vs outside goal", "Patients due for follow-up",
                          "From alert to insurance claim"])
        self.assertIn("Add a reading view", questions.BY_ID["Q4"].scope)
        self.assertEqual(questions.BY_ID["Q4"].source_label, "All data sources")
        for qid in ("Q4", "Q6"):
            scope = questions.BY_ID[qid].scope
            self.assertNotRegex(scope, r"\d{3}")
            self.assertNotIn("are demo fixtures", scope)
            self.assertNotIn("are project-generated demo data", scope)
        self.assertIn("load_data.py", questions.BY_ID["Q4"].scope)
        self.assertIn("LEFT JOIN", questions.BY_ID["Q6"].scope)
        self.assertNotIn("Add Device Reading page", questions.BY_ID["Q4"].scope)

    def test_q5_default_and_window(self):
        catalog = real_catalog()
        self.assertEqual(questions.default_cutoff(catalog), date(2026, 1, 10))
        self.assertEqual(questions.window_days(catalog), 30)
        p = questions.build_params("Q5", {}, catalog)
        self.assertEqual(p, {"cutoff_date": date(2026, 1, 10), "window_start": date(2025, 12, 11),
                             "window_end": date(2026, 1, 10)})
        p = questions.build_params("Q5", {"cutoff_date": "2026-02-15"}, catalog)
        self.assertEqual((p["window_start"], p["window_end"]), questions.q5_window(date(2026, 2, 15), 30))
        self.assertEqual(p["window_start"], date(2026, 1, 16))

    def test_q5_defaults_follow_the_file(self):
        text = SQL_FILE.read_text(encoding="utf-8").replace("2026-01-10", "2026-02-01").replace("2025-12-11", "2026-01-02")
        catalog = parse_queries(text)
        self.assertEqual(questions.default_cutoff(catalog), date(2026, 2, 1))
        self.assertEqual(questions.window_days(catalog), 30)
        self.assertEqual(questions.build_params("Q5", {}, catalog)["window_start"], date(2026, 1, 2))
        meta = questions.metadata_json(catalog)[4]["inputs"][0]
        self.assertEqual((meta["default"], meta["note"]),
                         ("2026-02-01", "Reviews counted: 2026-01-02 up to, not including, 2026-02-01."))

    def test_window_text(self):
        self.assertEqual(questions.window_text(date(2026, 1, 10), 30),
                         "Reviews counted: 2025-12-11 up to, not including, 2026-01-10.")

    def test_q5_bad_dates_each_have_a_specific_message(self):
        cases = {"": "Enter a follow-up date.",
                 "abc": "Enter the follow-up date as YYYY-MM-DD, for example 2026-01-10.",
                 "2026-02-30": "2026-02-30 is not a real calendar date.",
                 "1999-12-31": "Choose a follow-up date between 2000-01-01 and 2099-12-31.",
                 "2100-01-01": "Choose a follow-up date between 2000-01-01 and 2099-12-31.",
                 "2026-01-10T00:00:00Z": "Enter the follow-up date as YYYY-MM-DD, for example 2026-01-10."}
        for text, message in cases.items():
            with self.assertRaises(ValidationError, msg=text) as cm:
                questions.build_params("Q5", {"cutoff_date": text}, real_catalog())
            self.assertEqual(cm.exception.fields, {"cutoff_date": message}, text)
            self.assertEqual(cm.exception.title, "Check the follow-up date.")

    def test_q6_alert_id(self):
        self.assertEqual(questions.build_params("Q6", {"alert_id": "3"}, real_catalog()), {"alert_id": 3})
        self.assertEqual(questions.build_params("Q6", {"alert_id": 3}, real_catalog()), {"alert_id": 3})
        for bad in (True, 1.5, "1.5", [1], "", 0, -1, None):
            with self.assertRaises(ValidationError, msg=repr(bad)) as cm:
                questions.build_params("Q6", {"alert_id": bad}, real_catalog())
            self.assertEqual(cm.exception.fields, {"alert_id": "Choose an alert from the list."})
            self.assertEqual(cm.exception.title, "Choose an alert from the list.")
        with self.assertRaises(ValidationError):
            questions.build_params("Q6", {}, real_catalog())

    def test_q1_to_q4_have_no_params(self):
        for qid in ("Q1", "Q2", "Q3", "Q4"):
            self.assertIsNone(questions.build_params(qid, {}, real_catalog()))

    def test_group_alerts_puts_treatment_first_then_metric_groups_by_id(self):
        def row(alert_id, metric, followup):
            return {"AlertID": alert_id, "Name": f"P{alert_id}", "SourceSubject": f"s{alert_id}", "MetricCode": metric,
                    "RaisedAt": datetime(2026, 1, 2, 9, 2), "Status": "open", "has_followup": followup}
        rows = [row(1, "steps", 0), row(2, "glucose", 1), row(3, "glucose", 0), row(4, "steps", 0), row(5, "pulse", 1),
                row(6, "glucose", 0)]
        out = questions.group_alerts(rows)
        self.assertEqual([(a["alert_id"], a["group"]) for a in out],
                         [("2", questions.TREATMENT_GROUP), ("5", questions.TREATMENT_GROUP),
                          ("3", "glucose alerts"), ("6", "glucose alerts"),
                          ("1", "steps alerts"), ("4", "steps alerts")])
        self.assertEqual(out[0]["short_label"], "Alert 2: P2 (s2), glucose, 2026-01-02")
        self.assertIn("status open", out[0]["label"])
        self.assertEqual(questions.group_alerts([]), [])

    def test_alert_label(self):
        row = {"AlertID": 1, "Name": "Demo A", "SourceSubject": "u01", "MetricCode": "pulse",
               "RaisedAt": datetime(2026, 1, 2, 9, 2), "Status": "open"}
        self.assertEqual(questions.alert_label(row),
                         "Alert 1: Demo A (u01), pulse, raised 2026-01-02 09:02 UTC, status open")

    def test_metadata(self):
        meta = questions.metadata_json(real_catalog())
        self.assertEqual(meta[4]["inputs"][0]["note"], "Reviews counted: 2025-12-11 up to, not including, 2026-01-10.")
        self.assertEqual(meta[4]["inputs"][0]["default"], "2026-01-10")
        self.assertEqual(meta[5]["inputs"], [{"name": "alert_id", "kind": "alert", "label": "Alert", "default": "1"}])
        self.assertEqual(meta[3]["source_label"], "All data sources")
        self.assertEqual(meta[4]["source_label"], "Project demo data")
        self.assertEqual(meta[0]["source_label"], "Synthea import")

    def test_depends_on_readings_comes_from_the_loaded_sql(self):
        meta = questions.metadata_json(real_catalog())
        self.assertEqual([m["depends_on_readings"] for m in meta], [False, False, False, True, False, False])
        text = SQL_FILE.read_text(encoding="utf-8")
        first = text.index("SELECT ", text.index("-- Q1:")) + len("SELECT ")
        edited = parse_queries(text[:first] + "/* Reading */ " + text[first:])
        self.assertFalse(edited["Q1"].reads_readings)
        self.assertEqual([m["depends_on_readings"] for m in questions.metadata_json(edited)],
                         [False, False, False, True, False, False])

    def test_alert_sql_has_where_before_order_by(self):
        self.assertLess(questions.ALERT_ONE_SQL.index("WHERE"), questions.ALERT_ONE_SQL.index("ORDER BY"))
        self.assertIn("WHERE a.AlertID=%(alert_id)s", questions.ALERT_ONE_SQL)
        self.assertLess(readings.DEVICE_ONE_SQL.index("WHERE"), readings.DEVICE_ONE_SQL.index("ORDER BY"))


class Display(unittest.TestCase):
    def test_jsonable_matches_audit_style(self):
        self.assertEqual(display.jsonable(Decimal("45.00")), "45.00")
        self.assertEqual(display.jsonable(datetime(2026, 1, 2, 9, 1)), "2026-01-02 09:01:00")
        self.assertEqual(display.jsonable(date(2026, 1, 2)), "2026-01-02")
        self.assertEqual(display.jsonable(b"caf\xc3\xa9\xff"), "café�")
        self.assertEqual(display.jsonable(7), 7)
        self.assertIsNone(display.jsonable(None))

    def test_cell_text_and_formats(self):
        self.assertEqual(display.cell_text(None), "—")
        self.assertEqual(display.cell_text(Decimal("45.00")), "45.00")
        self.assertEqual(display.fmt_int(7548), "7,548")
        self.assertEqual(display.fmt_date(date(2025, 12, 11)), "Dec 11, 2025")
        self.assertEqual(display.plural(1, "row"), "1 row")
        self.assertEqual(display.plural(2, "row"), "2 rows")
        self.assertEqual(display.plain_decimal(Decimal("120.0000")), "120")
        self.assertEqual(display.plain_decimal(Decimal("72.50")), "72.5")
        self.assertEqual(display.plain_decimal(Decimal("100")), "100")

    def test_receipt(self):
        self.assertEqual(display.receipt(1, datetime(2026, 1, 1, 14, 2, 11), 12.4),
                         "Fetched 1 row live from MySQL at 14:02:11 UTC in 12 ms.")
        self.assertEqual(display.receipt(0, datetime(2026, 1, 1, 14, 2, 11), 3), 
                         "Fetched 0 rows live from MySQL at 14:02:11 UTC in 3 ms.")

    def test_table_json(self):
        t = display.table_json(["a", "b", "c", "d"],
                               [(Decimal("2"), "x", None, 5), (Decimal("3"), "y", None, None)], {"a": "A"})
        self.assertEqual([c["label"] for c in t["columns"]], ["A", "b", "c", "d"])
        self.assertEqual([c["numeric"] for c in t["columns"]], [True, False, False, True])
        self.assertEqual(t["cells"], [["2", "x", "—", "5"], ["3", "y", "—", "—"]])


class ReadingMessages(unittest.TestCase):
    AT = datetime(2026, 1, 5, 8, 30)

    def test_builders_are_exact(self):
        self.assertEqual(readings.will_store_sentence(Decimal("120.0000"), "bpm", "Pulse", 2, self.AT),
                         "Saving will store: 120 bpm Pulse for Device 2 at 2026-01-05 08:30 UTC.")
        at = datetime(2026, 1, 2, 9, 1)
        self.assertEqual(readings.duplicate_warning(1, "Pulse", at, 2, Decimal("110.0000")),
                         "Device 1 already has a Pulse reading at 2026-01-02 09:01 UTC (ReadingID 2, value 110). "
                         "Saving will be rejected. Choose a different time.")
        self.assertEqual(readings.duplicate_rejection(1, "Pulse", at, 2, Decimal("110.0000")),
                         "Not saved: Device 1 already has a Pulse reading at 2026-01-02 09:01 UTC (ReadingID 2, "
                         "value 110). Each device can record a metric only once per timestamp. "
                         "Choose a different time.")
        self.assertEqual(readings.just_saved_note(524288), "This is the reading you just saved (ReadingID 524288).")
        self.assertEqual(readings.goal_message("Demo B", "Pulse", Decimal("50.0000"), Decimal("100.0000"), "bpm",
                                               2, Decimal("120")),
                         "Demo B has a Pulse goal of 50–100 bpm at that time (Goal 2). 120 is outside the "
                         "range, so question 4 will count it as out of range.")
        self.assertIn("inside the range, so question 4 will count it as in range.",
                      readings.goal_message("Demo B", "Pulse", Decimal("50"), Decimal("100"), "bpm", 2, Decimal("75")))
        self.assertEqual(readings.no_goal_message("Pulse", "Demo B"),
                         "No Pulse goal covers this time for Demo B, so question 4 will not count this reading.")
        device = {"DeviceID": 2, "IssueDate": date(2026, 1, 1), "EndDate": None}
        self.assertEqual(readings.device_window_warning(device),
                         "This date is outside Device 2's issue/end dates (issued 2026-01-01, no end date). "
                         "The database allows it, but check that it is what you intend.")
        self.assertIn("issued 2026-01-01, ends 2026-06-30",
                      readings.device_window_warning({**device, "EndDate": date(2026, 6, 30)}))
        self.assertEqual(readings.saved_message(524288), "Saved! New ReadingID 524288.")
        self.assertEqual(readings.already_saved_message(524288),
                         "Already saved as ReadingID 524288. Nothing new was added.")

    def test_stored_row_fields_keep_the_stored_scale(self):
        row = {"ReadingID": 524288, "DeviceID": 2, "UserID": 2, "MetricCode": "pulse", "ObservedAt": self.AT,
               "Value": Decimal("120.0000"), "TimeBasis": "UTC"}
        self.assertEqual([(f["name"], f["value"]) for f in readings.stored_row_fields(row)],
                         [("ReadingID", "524288"), ("DeviceID", "2"), ("UserID", "2"), ("MetricCode", "pulse"),
                          ("ObservedAt", "2026-01-05 08:30:00"), ("Value", "120.0000"), ("TimeBasis", "UTC")])

    def test_classify_duplicate_truth_table(self):
        s = config.DbSettings("127.0.0.1", 3306, "root", "", "db1")
        existing = {"ReadingID": 7, "Value": Decimal("120.0000")}
        last = {"reading_id": "7", "database": "db1", "host": "127.0.0.1", "port": 3306}
        classify = readings.classify_duplicate
        self.assertEqual(classify(existing, Decimal("120"), last, s), "already_saved")
        self.assertEqual(classify(existing, Decimal("120"), {**last, "reading_id": 7, "port": "3306"}, s),
                         "already_saved")
        self.assertEqual(classify(existing, Decimal("121"), last, s), "duplicate")
        self.assertEqual(classify(existing, Decimal("120"), None, s), "duplicate")
        self.assertEqual(classify(existing, Decimal("120"), {**last, "reading_id": "8"}, s), "duplicate")
        self.assertEqual(classify(existing, Decimal("120"), {**last, "database": "db2"}, s), "duplicate")
        self.assertEqual(classify(existing, Decimal("120"), {**last, "host": "10.0.0.1"}, s), "duplicate")
        self.assertEqual(classify(existing, Decimal("120"), {**last, "port": 3307}, s), "duplicate")
        self.assertEqual(classify(existing, Decimal("120"), "7", s), "duplicate")

    def test_pick_free_minute(self):
        self.assertEqual(readings.pick_free_minute(set()), time(8, 30))
        self.assertEqual(readings.pick_free_minute({time(8, 30)}), time(8, 31))
        self.assertEqual(readings.pick_free_minute({time(8, 30), time(8, 31), time(8, 33)}), time(8, 32))
        everything = {time(h, m) for h in range(24) for m in range(60)}
        self.assertIsNone(readings.pick_free_minute(everything))
        self.assertEqual(readings.pick_free_minute(everything - {time(23, 59)}), time(23, 59))

    def test_parse_reading_input_collects_every_field(self):
        raw = {"device_id": "x", "metric_code": " ", "value": "abc", "date": "2026-02-30", "time": "8:30"}
        with self.assertRaises(ValidationError) as cm:
            readings.parse_reading_input(raw)
        self.assertEqual(set(cm.exception.fields), {"device_id", "metric_code", "value", "date", "time"})
        self.assertEqual(cm.exception.title, "Not saved. Fix the highlighted fields.")

    def test_parse_reading_input_never_substitutes(self):
        now = datetime(2026, 1, 5, 12, 0)
        base = {"device_id": "2", "metric_code": "pulse", "value": "120", "date": "2026-01-05", "time": "08:30"}
        r = readings.parse_reading_input(base, now)
        self.assertEqual((r.device_id, r.metric_code, r.value, r.observed_at),
                         (2, "pulse", Decimal("120"), datetime(2026, 1, 5, 8, 30)))
        for over, field in (({"date": "2099-01-01"}, "observed_at"), ({"date": "1900-01-01"}, "observed_at"),
                            ({"date": "1999-12-31", "time": "23:59"}, "observed_at"),
                            ({"time": "08:30+08:00"}, "time"), ({"date": "2026-01-03T09:00:00+08:00"}, "date"),
                            ({"value": "-1"}, "value")):
            with self.assertRaises(ValidationError, msg=str(over)) as cm:
                readings.parse_reading_input({**base, **over}, now)
            self.assertIn(field, cm.exception.fields, over)

    def test_structural_problems_are_bad_requests(self):
        base = {"device_id": "2", "metric_code": "pulse", "value": "120", "date": "2026-01-05", "time": "08:30"}
        for raw in ([], "x", {**base, "value": 120}, {**base, "device_id": 2}, {k: v for k, v in base.items() if k != "time"}):
            with self.assertRaises(validation.BadRequest, msg=repr(raw)):
                readings.parse_reading_input(raw)

    def test_revalidate_blocks_values_that_skipped_parsing(self):
        now = datetime(2026, 1, 5, 12, 0)
        ok = datetime(2026, 1, 5, 8, 30)
        for value, at in ((Decimal("-1"), ok), (Decimal("1.23456"), ok), (Decimal("NaN"), ok),
                          (Decimal("1E+20"), ok), (Decimal("1"), datetime(2099, 1, 1)),
                          (Decimal("1"), datetime(1900, 1, 1))):
            with self.assertRaises(ValidationError, msg=f"{value} {at}"):
                readings.insert_reading(None, readings.ReadingInput(2, "pulse", value, at, {}), now)


class ServingBasics(unittest.TestCase):
    def test_default_port_is_8600_and_never_8501(self):
        self.assertEqual(serving.DEFAULT_PORT, 8600)
        for path in (APP_DIR / "caretrack").glob("*.py"):
            self.assertNotIn("8501", path.read_text(encoding="utf-8"), path.name)

    def test_loopback_only(self):
        self.assertEqual(serving.HOST, "127.0.0.1")


class StaticScan(unittest.TestCase):
    STATIC = APP_DIR / "static"

    def py_sources(self):
        files = list((APP_DIR / "caretrack").glob("*.py")) + [APP_DIR / "server.py", APP_DIR / "check.py"]
        return {f.name: f.read_text(encoding="utf-8") for f in files}

    def test_one_dependency_and_no_frameworks(self):
        lines = [ln for ln in (APP_DIR / "requirements.txt").read_text().splitlines() if ln.strip()]
        self.assertEqual(lines, ["mysql-connector-python==26.10.0"])
        for name, text in self.py_sources().items():
            for bad in ("streamlit", "pandas", "altair", "cache_data", "lru_cache"):
                self.assertNotIn(bad, text, f"{name} mentions {bad}")

    def test_insert_uses_placeholders_and_touches_only_reading(self):
        self.assertEqual(readings.INSERT_SQL.count("%s"), 6)
        self.assertNotIn("{", readings.INSERT_SQL)
        src = (APP_DIR / "caretrack" / "readings.py").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"f[\"']\s*INSERT", src))
        self.assertNotIn("INSERT INTO Alert", src)
        self.assertNotIn("INSERT INTO Claim", src)
        self.assertEqual(len(re.findall(r"INSERT INTO", src)), 1)

    def test_only_read_modules_never_write(self):
        for name in ("questions.py", "queries.py", "answers.py", "db.py", "web.py"):
            text = (APP_DIR / "caretrack" / name).read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER)\s", text.replace("must be a SELECT", "")),
                              name)

    def test_db_ini_is_git_ignored(self):
        ignored = (APP_DIR / ".gitignore").read_text(encoding="utf-8").split()
        self.assertIn("db.ini", ignored)

    @unittest.skipUnless((STATIC / "app.js").exists(), "frontend not built yet")
    def test_app_js_has_no_html_sinks(self):
        js = (self.STATIC / "app.js").read_text(encoding="utf-8")
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function",
                    "setAttribute('style'", 'setAttribute("style"', "setAttribute('on", 'setAttribute("on'):
            self.assertNotIn(bad, js, bad)

    @unittest.skipUnless((STATIC / "index.html").exists(), "frontend not built yet")
    def test_index_html_has_nothing_inline(self):
        html = (self.STATIC / "index.html").read_text(encoding="utf-8")
        self.assertIn('<html lang="en"', html)
        self.assertIsNone(re.search(r"<script(?![^>]*\bsrc=)[^>]*>\s*\S", html), "inline script body")
        self.assertNotIn("<style", html)
        self.assertIsNone(re.search(r"\sstyle\s*=", html))
        self.assertIsNone(re.search(r"\son[a-z]+\s*=", html))

    @unittest.skipUnless((STATIC / "app.js").exists(), "frontend not built yet")
    def test_static_files_have_no_external_urls(self):
        for name in ("index.html", "app.css", "app.js"):
            text = (self.STATIC / name).read_text(encoding="utf-8")
            for url in re.findall(r"https?://[^\s\"')]+", text):
                self.assertEqual(url, "http://www.w3.org/2000/svg", f"{name}: {url}")

    @unittest.skipUnless((STATIC / "app.css").exists(), "frontend not built yet")
    def test_css_focus_and_motion_rules(self):
        css = (self.STATIC / "app.css").read_text(encoding="utf-8")
        self.assertIn(":focus-visible", css)
        self.assertIn("prefers-reduced-motion", css)
        for control in ("button", "input", "select", "summary", "a"):
            self.assertRegex(css, rf"{control}:focus-visible", control)
        self.assertIsNone(re.search(r"(code|pre)[^{]*\{[^}]*\bcolor\s*:", css), "colour rules on code/pre")

    @unittest.skipUnless((STATIC / "app.js").exists(), "frontend not built yet")
    def test_strip_class_only_in_the_three_drawing_functions(self):
        js = (self.STATIC / "app.js").read_text(encoding="utf-8")
        allowed = {"drawQ4", "drawGauge", "drawTrace"}
        pieces = re.split(r"\bfunction\s+(\w+)", js)
        assigns_strip = re.compile(r"""(?:class(?:Name)?\s*[:=]\s*|classList\.add\()\s*['"][^'"\n]*\bstrip\b""")
        for i in range(1, len(pieces), 2):
            if assigns_strip.search(pieces[i + 1]):
                self.assertIn(pieces[i], allowed, f"strip class used in {pieces[i]}")

    def test_readme_paths_exist(self):
        readme = APP_DIR / "README.md"
        if not readme.exists():
            self.skipTest("README not written yet")
        text = readme.read_text(encoding="utf-8")
        for rel in sorted(set(re.findall(r"\b((?:app_v2|Team9_Health_Synthea)/[A-Za-z0-9_./-]*[A-Za-z0-9_])", text))):
            if "<" in rel or rel.endswith("/db.ini") or "/.venv" in rel or "__pycache__" in rel:
                continue
            self.assertTrue((REPO_DIR / rel).exists(), f"README mentions {rel}, which does not exist")


if __name__ == "__main__":
    unittest.main()
