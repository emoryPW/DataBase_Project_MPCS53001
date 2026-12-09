"""The strict loader for Team9_Health_Synthea/06_queries.sql (no database needed)."""
import re
import tempfile
import unittest
from datetime import date
from pathlib import Path

from mysql.connector.cursor import _bytestr_format_dict

from support import AUDIT, SQL_FILE, real_catalog

from caretrack import queries
from caretrack.queries import SqlFileError, load_queries, parse_queries

Q5_BODY = ("SELECT u.SourceSubject FROM `User` u WHERE u.PrimarySince<='2026-01-10' AND NOT EXISTS "
           "(SELECT 1 FROM Review r WHERE r.ReviewedAt>='2025-12-11' AND r.ReviewedAt<'2026-01-10')")
Q6_BODY = "SELECT a.AlertID FROM Alert a WHERE a.AlertID=1 ORDER BY a.AlertID"
BODIES = {1: "SELECT 1", 2: "SELECT 2", 3: "WITH x AS (SELECT 3) SELECT * FROM x", 4: "SELECT 4",
          5: Q5_BODY, 6: Q6_BODY}


def build(overrides=None, order=(1, 2, 3, 4, 5, 6), header="-- Q{n}: Title {n}\n", extra_before=""):
    """A small valid file; `overrides` replaces whole blocks by number."""
    overrides = overrides or {}
    blocks = [extra_before]
    for n in order:
        blocks.append(overrides.get(n, header.format(n=n) + BODIES[n] + ";\n") + "\n")
    return "".join(blocks)


def problems(text):
    with unittest.TestCase().assertRaises(SqlFileError) as cm:
        parse_queries(text)
    return str(cm.exception)


def squash(sql):
    return re.sub(r"\s+", " ", sql).strip()


class RealFile(unittest.TestCase):
    def test_loads_q1_to_q6(self):
        self.assertEqual(sorted(real_catalog()), ["Q1", "Q2", "Q3", "Q4", "Q5", "Q6"])

    def test_headers_equal_audit_headers(self):
        for entry in AUDIT:
            qid = "Q" + re.match(r"--\s*Q(\d+)", entry["query"]).group(1)
            self.assertEqual(real_catalog()[qid].header, entry["query"], qid)

    def test_q1_to_q4_are_verbatim(self):
        text = SQL_FILE.read_text(encoding="utf-8")
        for qid in ("Q1", "Q2", "Q3", "Q4"):
            q = real_catalog()[qid]
            self.assertIn(q.original_sql + ";", text)
            self.assertEqual(q.sql, q.original_sql)
            self.assertEqual(q.display_sql, q.sql)
            self.assertEqual(q.param_names, ())

    def test_q5_q6_round_trip_to_the_original(self):
        q5, q6 = real_catalog()["Q5"], real_catalog()["Q6"]
        self.assertEqual(q5.param_names, ("cutoff_date", "window_start", "window_end"))
        self.assertEqual(q6.param_names, ("alert_id",))
        back = q5.sql
        for name, literal in (("cutoff_date", "'2026-01-10'"), ("window_start", "'2025-12-11'"),
                              ("window_end", "'2026-01-10'")):
            self.assertEqual(back.count(f"%({name})s"), 1, name)
            back = back.replace(f"%({name})s", literal)
        self.assertEqual(back, q5.original_sql)
        self.assertEqual(q6.sql.count("%(alert_id)s"), 1)
        self.assertEqual(q6.sql.replace("%(alert_id)s", "1"), q6.original_sql)
        self.assertIn("WHERE a.AlertID = %(alert_id)s\nORDER BY p.PrescriptionID, cl.ClaimID", q6.sql)
        self.assertEqual(q6.defaults, {"alert_id": "1"})
        self.assertEqual(q5.defaults, {"cutoff_date": date(2026, 1, 10), "window_days": 30})
        self.assertEqual(q6.sql.count("LEFT JOIN"), 7)

    def test_sql_equals_display_sql_for_every_query(self):
        for qid, q in real_catalog().items():
            self.assertEqual(q.sql, q.display_sql, qid)

    def test_no_percent_doubling_and_driver_round_trip(self):
        for qid, values in (("Q5", {b"cutoff_date": b"'2026-01-10'", b"window_start": b"'2025-12-11'",
                                    b"window_end": b"'2026-01-10'"}),
                            ("Q6", {b"alert_id": b"1"})):
            q = real_catalog()[qid]
            self.assertNotIn("%%", q.sql)
            result = _bytestr_format_dict(q.sql.encode(), values)
            self.assertEqual(result, q.original_sql.encode(), qid)

    def test_driver_round_trip_with_a_percent_in_the_statement(self):
        text = build({5: "-- Q5: t\n" + Q5_BODY.replace("SELECT u.SourceSubject", "SELECT u.SourceSubject, 'a%' AS pct")
                      + " AND u.Name LIKE 'a%';\n"})
        q5 = parse_queries(text)["Q5"]
        self.assertIn("LIKE 'a%'", q5.sql)
        self.assertNotIn("%%", q5.sql)
        values = {b"cutoff_date": b"'2026-01-10'", b"window_start": b"'2025-12-11'", b"window_end": b"'2026-01-10'"}
        self.assertEqual(_bytestr_format_dict(q5.sql.encode(), values), q5.original_sql.encode())

    def test_percent_paren_outside_placeholders_is_refused(self):
        text = build({6: "-- Q6: t\nSELECT a.AlertID, DATE_FORMAT(NOW(), '%(x)s') FROM Alert a WHERE a.AlertID=1;\n"})
        self.assertIn("'%('", problems(text))

    def test_missing_file_names_the_absolute_path(self):
        missing = Path(tempfile.gettempdir()) / "team9_no_such_dir" / "06_queries.sql"
        with self.assertRaises(SqlFileError) as cm:
            load_queries(missing)
        self.assertIn(str(missing.resolve()), str(cm.exception))

    def test_undecodable_file_is_an_sql_file_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "q.sql"
            path.write_bytes(b"\xff\xfe\x00bad")
            with self.assertRaises(SqlFileError) as cm:
                load_queries(path)
            self.assertIn(str(path.resolve()), str(cm.exception))

    def test_default_path_is_the_team_file_next_to_app_v2(self):
        self.assertEqual(queries.SQL_FILE, SQL_FILE)
        self.assertFalse(hasattr(queries, "Catalog"))


class Parsing(unittest.TestCase):
    def test_semicolon_in_header_comment(self):
        text = build(header="-- Q{n}: first; second\n")
        self.assertEqual(parse_queries(text)["Q2"].header, "-- Q2: first; second")

    def test_semicolon_in_string_backtick_and_block_comment(self):
        text = build({1: "-- Q1: t\nSELECT 'a;b' AS x, `c;d` /* e;f */ FROM t;\n"})
        self.assertEqual(parse_queries(text)["Q1"].original_sql, "SELECT 'a;b' AS x, `c;d` /* e;f */ FROM t")

    def test_hash_and_dash_comments(self):
        text = build({1: "# note; with semicolon\n-- Q1: t\nSELECT 1 -- trailing; note\n;\n"})
        self.assertEqual(parse_queries(text)["Q1"].original_sql, "SELECT 1 -- trailing; note")

    def test_doubled_quote_and_backslash_escape(self):
        text = build({1: "-- Q1: t\nSELECT 'it''s; ok', 'a\\';b' FROM t;\n"})
        self.assertEqual(parse_queries(text)["Q1"].original_sql, "SELECT 'it''s; ok', 'a\\';b' FROM t")

    def test_reordered_file_maps_by_label(self):
        found = parse_queries(build(order=(6, 4, 2, 5, 1, 3)))
        self.assertEqual(found["Q1"].original_sql, "SELECT 1")
        self.assertEqual(found["Q6"].param_names, ("alert_id",))

    def test_crlf_and_bom(self):
        text = "﻿" + build().replace("\n", "\r\n")
        self.assertEqual(parse_queries(text)["Q4"].original_sql, "SELECT 4")

    def test_alert_id_with_spaces_is_accepted(self):
        text = build({6: "-- Q6: t\nSELECT a.AlertID FROM Alert a WHERE a.AlertID = 1;\n"})
        self.assertEqual(parse_queries(text)["Q6"].sql, "SELECT a.AlertID FROM Alert a WHERE a.AlertID = %(alert_id)s")

    def test_q6_filter_spacing_variants_bind_and_keep_the_team_spacing(self):
        for literal in ("a.AlertID=1", "a.AlertID = 1", "a.AlertID\n   =  1", "A.ALERTID =1"):
            body = f"SELECT a.AlertID FROM Alert a WHERE {literal} ORDER BY a.AlertID"
            q6 = parse_queries(build({6: f"-- Q6: t\n{body};\n"}))["Q6"]
            self.assertEqual(q6.sql.count("%(alert_id)s"), 1, literal)
            self.assertEqual(q6.sql.replace("%(alert_id)s", "1"), body, literal)
            self.assertEqual(q6.defaults, {"alert_id": "1"})

    def test_q6_default_alert_id_is_the_literal_in_the_file(self):
        body = "SELECT a.AlertID FROM Alert a WHERE a.AlertID = 7"
        q6 = parse_queries(build({6: f"-- Q6: t\n{body};\n"}))["Q6"]
        self.assertEqual(q6.defaults, {"alert_id": "7"})
        self.assertEqual(q6.sql, "SELECT a.AlertID FROM Alert a WHERE a.AlertID = %(alert_id)s")

    def test_q5_defaults_come_from_the_file(self):
        body = Q5_BODY.replace("2026-01-10", "2026-02-01").replace("2025-12-11", "2026-01-02")
        q5 = parse_queries(build({5: f"-- Q5: t\n{body};\n"}))["Q5"]
        self.assertEqual(q5.defaults, {"cutoff_date": date(2026, 2, 1), "window_days": 30})
        self.assertEqual(q5.sql.count("%(cutoff_date)s") + q5.sql.count("%(window_end)s"), 2)
        self.assertEqual(q5.sql.count("%(window_start)s"), 1)

    def test_q5_window_length_is_taken_from_the_file(self):
        body = Q5_BODY.replace("2025-12-11", "2025-12-27")
        self.assertEqual(parse_queries(build({5: f"-- Q5: t\n{body};\n"}))["Q5"].defaults["window_days"], 14)

    def test_line_numbers_are_those_of_the_label(self):
        self.assertEqual(parse_queries(build())["Q2"].line, 4)

    def test_trailing_plain_comment_is_fine(self):
        self.assertEqual(len(parse_queries(build() + "-- end of file\n")), 6)


class Errors(unittest.TestCase):
    def assertProblem(self, text, *needles):
        message = problems(text)
        for needle in needles:
            self.assertIn(needle, message)
        self.assertIn("Fix the file", message)

    def test_statement_before_q1(self):
        self.assertProblem("SET @x=1;\n" + build(), "line 1", "no '-- Qn:' header")
        self.assertProblem("USE db;\n" + build(), "line 1", "no '-- Qn:' header")

    def test_missing_duplicate_and_unexpected_labels(self):
        self.assertProblem(build(order=(1, 2, 3, 4, 5)), "label Q6 is missing")
        self.assertProblem(build() + "-- Q2: again\nSELECT 2;\n", "label Q2 appears twice (lines 4 and ")
        self.assertProblem(build() + "-- Q7: extra\nSELECT 7;\n", "unexpected label Q7 at line", "only Q1-Q6")

    def test_label_without_statement(self):
        self.assertProblem(build() + "-- Q3: nothing follows\n", "label Q3 has no statement after it")

    def test_unterminated_last_statement(self):
        self.assertProblem(build() + "-- Q1: x\nSELECT 1\n", "the last statement is not terminated by ';'")

    def test_double_semicolon(self):
        self.assertProblem(build({1: "-- Q1: t\nSELECT 1;;\n"}), "empty statement (a stray ';'?)")

    def test_label_inside_a_statement(self):
        self.assertProblem(build({1: "-- Q1: t\nSELECT 1\n-- Q2: forgot the semicolon\nSELECT 2;\n", 2: ""}),
                           "label Q2 is inside the statement that starts at line 2", "';' missing")

    def test_two_labels_before_one_statement(self):
        self.assertProblem(build({1: "-- Q1: a\n-- Q1: b\nSELECT 1;\n"}), "two labels before one statement")

    def test_unclosed_string_comment_and_executable_comment(self):
        self.assertProblem(build({1: "-- Q1: t\nSELECT 'oops;\n"}), "string/comment starting here is not closed")
        self.assertProblem(build({1: "-- Q1: t\nSELECT 1 /* oops;\n"}), "string/comment starting here is not closed")
        self.assertProblem(build({1: "-- Q1: t\nSELECT 1 /*!50000 , 2 */;\n"}), "executable comments")

    def test_non_select_body(self):
        self.assertProblem(build({1: "-- Q1: t\nUPDATE t SET a=1;\n"}), "Q1 (line 1) must be a SELECT or WITH statement; found UPDATE")

    def test_label_needs_a_space_after_dashes_only_as_comment(self):
        self.assertProblem(build({1: "--Q1: t\nSELECT 1;\n"}), "no '-- Qn:' header")

    def test_q5_literal_sets_must_be_one_date_twice_and_one_earlier_date_once(self):
        cases = {
            "three different dates": Q5_BODY.replace("'2026-01-10'", "'2027-01-10'", 1),
            "an extra literal": Q5_BODY + " AND x='2026-01-10'",
            "one literal missing": Q5_BODY.replace(" AND r.ReviewedAt<'2026-01-10'", ""),
            "start after end": Q5_BODY.replace("'2025-12-11'", "'2026-02-11'"),
            "start equals end": Q5_BODY.replace("'2025-12-11'", "'2026-01-10'"),
            "window over 366 days": Q5_BODY.replace("'2025-12-11'", "'2024-12-01'"),
            "not a calendar date": Q5_BODY.replace("'2025-12-11'", "'2025-13-45'"),
        }
        for name, body in cases.items():
            self.assertProblem(build({5: f"-- Q5: t\n{body};\n"}), "Q5 (line", "expected three single-quoted")

    def test_q5_window_of_366_days_is_accepted(self):
        body = Q5_BODY.replace("'2025-12-11'", "'2025-01-09'")
        self.assertEqual(parse_queries(build({5: f"-- Q5: t\n{body};\n"}))["Q5"].defaults["window_days"], 366)

    def test_q5_literal_in_a_comment_is_not_counted(self):
        body = Q5_BODY.replace(" AND r.ReviewedAt<'2026-01-10'", " /* AND r.ReviewedAt<'2026-01-10' */")
        self.assertProblem(build({5: f"-- Q5: t\n{body};\n"}), "found 2 literal(s)")

    def test_q5_other_quoted_forms_of_the_dates_are_rejected(self):
        for stray in ('"2026-01-10"', "'2026-01-10 00:00:00'", '"2025-12-11"'):
            body = Q5_BODY + f" AND r.Note={stray}"
            self.assertProblem(build({5: f"-- Q5: t\n{body};\n"}), "Q5 (line", "contains a date the app binds")

    def test_q6_alert_id_must_not_be_a_longer_number_or_decimal(self):
        for tail in ("1a", "1_0", "1.5"):
            self.assertProblem(build({6: f"-- Q6: t\nSELECT a.AlertID FROM Alert a WHERE a.AlertID={tail};\n"}),
                               "found 0")

    def test_reads_readings_flag(self):
        body = "SELECT 1 FROM Reading r JOIN x ON 1=1"
        text = build({1: f"-- Q1: t\n{body};\n",
                      2: "-- Q2: t\nSELECT 'Reading' AS a, \"Reading\" AS b FROM t /* Reading */ -- Reading\n;\n",
                      3: "-- Q3: t\nSELECT ReadingID, Readings FROM t;\n"})
        found = parse_queries(text)
        self.assertEqual({q: l.reads_readings for q, l in found.items()},
                         {"Q1": True, "Q2": False, "Q3": False, "Q4": False, "Q5": False, "Q6": False})
        self.assertEqual({q: l.reads_readings for q, l in real_catalog().items()},
                         {"Q1": False, "Q2": False, "Q3": False, "Q4": True, "Q5": False, "Q6": False})

    def test_backtick_quoted_reading_counts_as_code(self):
        found = parse_queries(build({1: "-- Q1: t\nSELECT 1 FROM `Reading` r;\n",
                                     2: "-- Q2: t\nSELECT /* Reading */ 1 FROM t;\n"}))
        self.assertTrue(found["Q1"].reads_readings)
        self.assertFalse(found["Q2"].reads_readings)

    def test_q6_filter_ignores_backtick_identifiers(self):
        body = "SELECT a.AlertID AS `a.AlertID=1` FROM Alert a WHERE a.AlertID=1"
        q6 = parse_queries(build({6: f"-- Q6: t\n{body};\n"}))["Q6"]
        self.assertEqual(q6.sql, "SELECT a.AlertID AS `a.AlertID=1` FROM Alert a WHERE a.AlertID=%(alert_id)s")
        self.assertEqual(q6.param_names, ("alert_id",))

    def test_q6_match_counts(self):
        wording = "expected one filter of the form 'a.AlertID = <number>'; found "
        for body, count in (("SELECT a.AlertID FROM Alert a", 0),
                            ("SELECT a.AlertID FROM Alert a WHERE a.AlertID = 1 OR a.AlertID = 2", 2),
                            ("SELECT a.AlertID FROM Alert a WHERE a.AlertID=1.5", 0),
                            ("SELECT a.AlertID FROM Alert a WHERE a.AlertID=12x", 0)):
            self.assertProblem(build({6: f"-- Q6: t\n{body};\n"}), wording + str(count))

    def test_q6_alert_id_in_a_string_or_comment_is_not_counted(self):
        body = "SELECT 'a.AlertID=1' FROM Alert a /* a.AlertID=1 */ WHERE a.AlertID=1"
        self.assertEqual(parse_queries(build({6: f"-- Q6: t\n{body};\n"}))["Q6"].sql.count("%(alert_id)s"), 1)

    def test_every_problem_is_listed(self):
        message = problems("SET @x=1;\n" + build(order=(1, 2, 3, 4, 5)))
        self.assertIn("no '-- Qn:' header", message)
        self.assertIn("label Q6 is missing", message)


if __name__ == "__main__":
    unittest.main()
