"""Answer sentences, figure specs and gauge maths (no database needed)."""
import contextlib
import io
import unittest
from datetime import date, datetime
from decimal import Decimal

from support import AUDIT

from caretrack import gauge
from caretrack.answers import build_answer, sentence_text

Q1C = ["patients", "visits", "first_visit", "last_visit"]
Q2C = ["DrugName", "prescriptions", "patients"]
Q3C = ["encounter", "patient", "StartsAt", "conditions", "prescriptions", "procedures"]
Q4C = ["MetricCode", "in_range", "out_of_range"]
Q5C = ["SourceSubject", "primary_clinician"]
Q6C = ["AlertID", "plan", "DrugName", "prescriber", "coordinator", "BilledAmount", "claim_status",
       "ProviderName", "PlanName"]
Q6_FULL = [(1, "Demo plan", "Fictional item", "Demo Specialist", "Demo Coordinator", Decimal("45.00"),
            "submitted", "Sample insurer", "Shared demo plan")]
Q6_NONE = [(2, None, None, None, None, None, None, None, None)]
Q6_NOCLAIM = [(3, "Plan", "Drug", "Dr X", None, None, None, None, None)]
ALERT = {"AlertID": 1, "RaisedAt": datetime(2026, 1, 2, 9, 2), "MetricCode": "pulse", "Severity": "demo-high",
         "Status": "open", "Name": "Demo A", "SourceSubject": "u01"}
WINDOW = {"window_start": date(2025, 12, 11), "window_end": date(2026, 1, 10), "empty_message": "Nobody."}
Q4_ROWS = [("pulse", Decimal(1), Decimal(2))]


def quiet(fn, *args):
    with contextlib.redirect_stderr(io.StringIO()) as err:
        return fn(*args), err.getvalue()


def audit_rows(n):
    return [tuple(r) for r in AUDIT[n - 1]["rows"]]


class Sentences(unittest.TestCase):
    def text(self, qid, columns, rows, ctx=None):
        return sentence_text(build_answer(qid, columns, rows, ctx)["answer"]["segments"])

    def test_answers(self):
        self.assertEqual(self.text("Q1", Q1C, [(112, 7548, datetime(1943, 3, 27), datetime(2026, 11, 23))]),
                         "112 patients and 7,548 visits, from 1943 to 2026.")
        self.assertEqual(self.text("Q1", Q1C, [(1, 1, None, None)]), "1 patient and 1 visit.")
        self.assertEqual(self.text("Q2", Q2C, [("Epogen", 1823, 5)]), "Epogen leads with 1,823 prescriptions for 5 patients.")
        self.assertEqual(self.text("Q2", Q2C, [("Epogen", 1, 1)]), "Epogen leads with 1 prescription for 1 patient.")
        self.assertEqual(self.text("Q3", Q3C, [("e", "p", datetime(2020, 1, 1), 0, 0, 124)]),
                         "The busiest visit recorded 124 procedures.")
        self.assertEqual(self.text("Q5", Q5C, [("u02", "Demo Primary")], WINDOW),
                         "1 demo patient is due for follow-up: u02.")
        self.assertEqual(self.text("Q5", Q5C, [("u01", "A"), ("u02", "B")], WINDOW),
                         "2 demo patients are due for follow-up: u01, u02.")
        self.assertEqual(self.text("Q6", Q6C, Q6_FULL), "Alert 1 led to a claim of 45.00, status submitted.")
        self.assertIn("no prescription or claim is linked", self.text("Q6", Q6C, Q6_NONE))
        self.assertIn("no claim has been filed yet", self.text("Q6", Q6C, Q6_NOCLAIM))
        two = Q6_FULL + Q6_FULL
        self.assertEqual(self.text("Q6", Q6C, two), "Alert 1 led to 2 claims, 90.00 in total.")

    def test_q4_tone_is_bad_only_for_out_of_range(self):
        segs = build_answer("Q4", Q4C, Q4_ROWS)["answer"]["segments"]
        self.assertEqual(segs, [{"text": "2", "tone": "bad"}, {"text": " of 3 pulse readings were out of range."}])
        none_out = build_answer("Q4", Q4C, [("pulse", Decimal(3), Decimal(0))])["answer"]["segments"]
        self.assertTrue(all("tone" not in s for s in none_out))
        self.assertEqual(sentence_text(none_out), "0 of 3 pulse readings were out of range.")
        for qid, cols, rows in (("Q1", Q1C, [(1, 2, datetime(2000, 1, 1), datetime(2001, 1, 1))]),
                                ("Q2", Q2C, [("d", 1, 1)])):
            self.assertTrue(all("tone" not in s for s in build_answer(qid, cols, rows)["answer"]["segments"]))

    def test_q4_singular_and_several_metrics(self):
        one = build_answer("Q4", Q4C, [("pulse", Decimal(0), Decimal(1))])["answer"]["segments"]
        self.assertEqual(sentence_text(one), "1 of 1 pulse reading was out of range.")

    def test_q4_one_row_keeps_the_per_metric_sentence(self):
        segs = build_answer("Q4", Q4C, [("pulse", Decimal(1), Decimal(2))])["answer"]["segments"]
        self.assertEqual(sentence_text(segs), "2 of 3 pulse readings were out of range.")

    def test_q4_several_rows_give_one_summary_sentence(self):
        rows = [("heart_rate", Decimal(40), Decimal(25)), ("glucose", Decimal(30), Decimal(10)),
                ("steps", Decimal(500), Decimal(0)), ("pulse", Decimal(1), Decimal(2))]
        answer = build_answer("Q4", Q4C, rows)["answer"]
        self.assertEqual(sentence_text(answer["segments"]),
                         "37 of 608 goal-covered readings across 4 metrics were out of range; heart_rate has the most (25).")
        self.assertEqual(answer["segments"][0], {"text": "37", "tone": "bad"})
        self.assertEqual(len(build_answer("Q4", Q4C, rows)["figure"]["bars"]), 4)

    def test_q4_summary_uses_thousands_separators(self):
        rows = [("diastolic_bp", Decimal(1126), Decimal(1651)), ("pulse", Decimal(1), Decimal(2))]
        segs = build_answer("Q4", Q4C, rows)["answer"]["segments"]
        self.assertEqual(sentence_text(segs), "1,653 of 2,780 goal-covered readings across 2 metrics were out of "
                                              "range; diastolic_bp has the most (1,651).")

    def test_q4_several_rows_all_in_range_say_so(self):
        rows = [("heart_rate", Decimal(40), Decimal(0)), ("steps", Decimal(28), Decimal(0))]
        segs = build_answer("Q4", Q4C, rows)["answer"]["segments"]
        self.assertEqual(sentence_text(segs), "0 of 68 goal-covered readings across 2 metrics were out of "
                                              "range; every reading was inside its goal range.")
        self.assertTrue(all("tone" not in s for s in segs))

    def test_empty_rows_give_no_answer(self):
        for qid, cols in (("Q1", Q1C), ("Q2", Q2C), ("Q3", Q3C), ("Q4", Q4C), ("Q6", Q6C)):
            self.assertEqual(build_answer(qid, cols, []), {"answer": None, "figure": None, "notice": None})
        q5 = build_answer("Q5", Q5C, [], WINDOW)
        self.assertIsNone(q5["answer"])
        self.assertEqual(q5["figure"]["people"], [])
        self.assertEqual(q5["figure"]["empty_text"], "Nobody.")

    def test_hostile_strings_stay_literal_text(self):
        evil = "<script>alert(1)</script>"
        out = build_answer("Q2", Q2C, [(evil, 5, 2)])
        self.assertEqual(out["answer"]["segments"][0]["text"], f"{evil} leads with 5 prescriptions for 2 patients.")
        self.assertEqual(out["figure"]["bars"][0]["label"], evil)
        chain = build_answer("Q6", Q6C, [(1, evil, evil, evil, evil, Decimal("1.00"), evil, evil, evil)])
        self.assertEqual(chain["figure"]["chains"][0]["nodes"][1]["main"], evil)


class Fallback(unittest.TestCase):
    CASES = {
        "Q1": (["n", "visits", "first_visit", "last_visit"], [(1, 2, datetime(2000, 1, 1), datetime(2001, 1, 1))]),
        "Q2": (["Drug", "prescriptions", "patients"], [("d", 1, 1)]),
        "Q3": (["encounter", "patient", "StartsAt", "conditions", "prescriptions", "procs"],
               [("e", "p", datetime(2020, 1, 1), 1, 1, 1)]),
        "Q4": (["MetricCode", "in_range", "out"], [("pulse", 1, 2)]),
        "Q5": (["SourceSubject", "clinician"], [("u02", "x")]),
        "Q6": (["AlertID", "plan"], [(1, "x")]),
    }

    def test_renamed_alias_gives_generic_sentence_and_table_only(self):
        for qid, (cols, rows) in self.CASES.items():
            out, err = quiet(build_answer, qid, cols, rows, WINDOW)
            self.assertEqual(sentence_text(out["answer"]["segments"]), "Fetched 1 row.", qid)
            self.assertTrue(out["answer"]["fallback"], qid)
            self.assertIsNone(out["figure"], qid)
            self.assertEqual(out["notice"], "The columns of this query changed, so only the table is shown.", qid)
            self.assertIn("KeyError", err, qid)

    def test_none_counts_do_not_raise(self):
        out = build_answer("Q4", Q4C, [("pulse", None, None)])
        self.assertEqual(sentence_text(out["answer"]["segments"]), "0 of 0 pulse readings were out of range.")
        self.assertEqual(out["figure"]["bars"][0]["parts"], [])

    def test_bad_value_types_fall_back_instead_of_raising(self):
        out, _ = quiet(build_answer, "Q2", Q2C, [("d", "many", 1)])
        self.assertTrue(out["answer"]["fallback"])
        self.assertEqual(sentence_text(out["answer"]["segments"]), "Fetched 1 row.")
        out, _ = quiet(build_answer, "Q5", Q5C, [("u", "c"), ("v", "d")])
        self.assertEqual(sentence_text(out["answer"]["segments"]), "Fetched 2 rows.")


class Figures(unittest.TestCase):
    def test_q1_kpi_and_ticks(self):
        rows = [(112, 7548, datetime(1943, 3, 27, 17, 50, 39), datetime(2026, 11, 23, 16, 0, 5))]
        fig = build_answer("Q1", Q1C, rows)["figure"]
        self.assertEqual(fig["type"], "kpi_span")
        self.assertEqual(fig["tiles"], [{"label": "Patients", "display": "112"}, {"label": "Visits", "display": "7,548"}])
        self.assertEqual((fig["span"]["start_label"], fig["span"]["end_label"]), ("Mar 27, 1943", "Nov 23, 2026"))
        ticks = fig["span"]["ticks"]
        self.assertEqual([t["label"] for t in ticks], [str(y) for y in range(1950, 2021, 10)])
        self.assertEqual({t["label"]: t["minor"] for t in ticks}["1960"], False)
        self.assertEqual({t["label"]: t["minor"] for t in ticks}["1950"], True)
        self.assertTrue(all(0 <= t["pos"] <= 1 for t in ticks))
        self.assertEqual(ticks, sorted(ticks, key=lambda t: t["pos"]))
        self.assertIn("Visits span from Mar 27, 1943 to Nov 23, 2026.", fig["alt"])

    def test_q1_without_dates_has_no_span(self):
        self.assertIsNone(build_answer("Q1", Q1C, [(0, 0, None, None)])["figure"]["span"])

    def test_q2_on_the_audit_rows(self):
        fig = build_answer("Q2", Q2C, audit_rows(2))["figure"]
        self.assertEqual(fig["type"], "ranked_bars")
        self.assertNotIn("surface", fig)
        self.assertEqual([g["label"] for g in fig["grid"]], ["0", "500", "1,000", "1,500", "2,000"])
        self.assertEqual([g["pos"] for g in fig["grid"]], [0, 0.25, 0.5, 0.75, 1])
        self.assertTrue(all(0 <= b["frac"] <= 1 for b in fig["bars"]))
        self.assertAlmostEqual(fig["bars"][0]["frac"], 1823 / 2000, places=4)
        self.assertEqual([b["display"] for b in fig["bars"]][0], "1,823")
        self.assertEqual(fig["bars"][0]["secondary"], "5 patients")
        counts = [int(r[1]) for r in audit_rows(2)]
        self.assertEqual(counts, sorted(counts, reverse=True))

    def test_q2_tooltip_does_not_repeat_the_bar_number(self):
        fig = build_answer("Q2", Q2C, [("1 ML Epoetin Alfa 4000 UNT/ML Injectable Solution [Epogen]", 12, 5)])["figure"]
        self.assertEqual(fig["bars"][0]["title"], "1 ML Epoetin Alfa 4000 UNT/ML Injectable Solution [Epogen]. 5 patients.")

    def test_q6_claim_node_does_not_repeat_the_status(self):
        nodes = build_answer("Q6", Q6C, Q6_FULL, {"alert": ALERT})["figure"]["chains"][0]["nodes"]
        self.assertNotIn("Status", nodes[3]["sub"])
        no_coordinator = [Q6_FULL[0][:4] + (None,) + Q6_FULL[0][5:]]
        nodes = build_answer("Q6", Q6C, no_coordinator, {"alert": ALERT})["figure"]["chains"][0]["nodes"]
        self.assertIsNone(nodes[3]["sub"])

    def test_q2_domain_is_a_multiple_of_the_step(self):
        for top, domain_label in ((1823, "2,000"), (480, "500"), (500, "500"), (501, "600"), (3, "3"), (1, "1")):
            fig = build_answer("Q2", Q2C, [("d", top, 1)])["figure"]
            self.assertEqual(fig["grid"][-1]["label"], domain_label, top)
            self.assertEqual(fig["grid"][-1]["pos"], 1)
            self.assertLessEqual(fig["bars"][0]["frac"], 1)

    def test_q3_ranked_bars_with_secondary_text(self):
        rows = [tuple(r[:2]) + (datetime.strptime(r[2], "%Y-%m-%d %H:%M:%S"),) + tuple(int(v) for v in r[3:])
                for r in audit_rows(3)]
        fig = build_answer("Q3", Q3C, rows)["figure"]
        self.assertEqual(fig["type"], "ranked_bars")
        self.assertNotIn("columns", fig)
        first = fig["bars"][0]
        self.assertEqual(first["label"], "2020-09-08, 9bcae05d")
        self.assertEqual(first["secondary"], f"{rows[0][4]} prescriptions, {rows[0][3]} conditions")
        self.assertEqual(first["display"], "124")
        enc, pat = rows[0][0], rows[0][1]
        self.assertEqual(first["title"], f"Visit {rows[0][2]:%Y-%m-%d %H:%M}. {rows[0][4]} prescriptions, "
                                         f"{rows[0][3]} conditions. Encounter {enc[:8]}…{enc[-4:]}. "
                                         f"Patient {pat[:8]}…{pat[-4:]}.")
        self.assertNotIn(enc, first["title"])
        self.assertFalse(first["title"].startswith(first["display"]))
        self.assertTrue(all(0 <= b["frac"] <= 1 for b in fig["bars"]))

    def test_q3_all_zero_rows_and_singular_text(self):
        fig = build_answer("Q3", Q3C, [("e" * 36, "p", datetime(2020, 9, 8, 1), 1, 1, 0)])["figure"]
        self.assertEqual(fig["bars"][0]["frac"], 0)
        self.assertEqual(fig["bars"][0]["secondary"], "1 prescription, 1 condition")
        self.assertGreater(len(fig["grid"]), 1)

    def test_q4_parts_and_accessible_name(self):
        fig = build_answer("Q4", Q4C, Q4_ROWS)["figure"]
        self.assertEqual(fig["type"], "segmented")
        self.assertEqual(fig["alt"], "pulse: 1 in range (33%), 2 out of range (67%).")
        parts = fig["bars"][0]["parts"]
        self.assertEqual([(p["key"], p["value"], p["display"], p["title"]) for p in parts],
                         [("in", 1, "1", "1 in range (33%)"), ("out", 2, "2", "2 out of range (67%)")])
        self.assertEqual([p["share"] for p in parts], [0.3333, 0.6667])
        self.assertEqual([x["key"] for x in fig["legend"]], ["in", "out"])

    def test_q4_zero_part_is_omitted(self):
        fig = build_answer("Q4", Q4C, [("pulse", Decimal(3), Decimal(0))])["figure"]
        self.assertEqual([p["key"] for p in fig["bars"][0]["parts"]], ["in"])
        self.assertEqual(fig["alt"], "pulse: 3 in range (100%).")
        fig = build_answer("Q4", Q4C, [("pulse", Decimal(0), Decimal(4))])["figure"]
        self.assertEqual([p["key"] for p in fig["bars"][0]["parts"]], ["out"])

    def test_q5_window_and_people(self):
        fig = build_answer("Q5", Q5C, [("u02", "Demo Primary")], WINDOW)["figure"]
        self.assertEqual(fig["type"], "window_list")
        self.assertEqual(fig["window"], {
            "start_label": "Dec 11, 2025", "end_label": "Jan 10, 2026 (not included)",
            "band_label": "Reviews in this window count",
            "aria": "Review window from Dec 11, 2025 up to, not including, Jan 10, 2026"})
        self.assertEqual(fig["people"], [{"name": "u02", "detail": "primary clinician Demo Primary"}])
        self.assertIsNone(fig["empty_text"])

    def test_q6_full_chain_and_card(self):
        fig = build_answer("Q6", Q6C, Q6_FULL, {"alert": ALERT})["figure"]
        self.assertEqual(fig["type"], "chain")
        nodes = fig["chains"][0]["nodes"]
        self.assertEqual([n["role"] for n in nodes], ["alert", "plan", "prescription", "claim", "insurance"])
        self.assertEqual(nodes[0]["main"], "pulse, severity demo-high")
        self.assertEqual(nodes[0]["sub"], "Status open. Raised 2026-01-02 09:02 UTC. Patient Demo A.")
        self.assertEqual(nodes[2]["sub"], "Prescribed by Demo Specialist")
        self.assertEqual((nodes[3]["main"], nodes[3]["status"], nodes[3]["amount"]), ("45.00", "submitted", True))
        self.assertEqual(nodes[3]["sub"], "Coordinator Demo Coordinator.")
        self.assertEqual((nodes[4]["main"], nodes[4]["sub"]), ("Sample insurer", "Plan Shared demo plan"))
        self.assertFalse(any(n["missing"] for n in nodes))
        self.assertEqual(fig["card"], {"amount": "45.00", "status": "submitted", "count": 1, "total": "45.00"})

    def test_q6_missing_links_stop_the_chain(self):
        nodes = build_answer("Q6", Q6C, Q6_NONE)["figure"]["chains"][0]["nodes"]
        self.assertEqual([n["role"] for n in nodes], ["alert", "prescription"])
        self.assertEqual((nodes[1]["main"], nodes[1]["missing"]), ("No prescription linked yet", True))
        self.assertEqual(nodes[0]["main"], "Alert")
        fig = build_answer("Q6", Q6C, Q6_NOCLAIM)["figure"]
        nodes = fig["chains"][0]["nodes"]
        self.assertEqual([n["role"] for n in nodes], ["alert", "plan", "prescription", "claim"])
        self.assertEqual((nodes[3]["main"], nodes[3]["missing"]), ("No claim yet", True))
        self.assertIsNone(fig["card"])

    def test_q6_several_claims_give_one_chain_each_and_a_total(self):
        second = (1, "Demo plan", "Other item", "Demo Specialist", "Demo Coordinator", Decimal("5.50"),
                  "paid", "Sample insurer", "Shared demo plan")
        fig = build_answer("Q6", Q6C, Q6_FULL + [second])["figure"]
        self.assertEqual(len(fig["chains"]), 2)
        self.assertEqual((fig["card"]["count"], fig["card"]["total"]), (2, "50.50"))

    def test_every_figure_has_a_type_and_an_alt_and_no_surface(self):
        cases = [("Q1", Q1C, [(1, 1, datetime(2000, 1, 1), datetime(2001, 1, 1))]), ("Q2", Q2C, [("d", 1, 1)]),
                 ("Q3", Q3C, [("e", "p", datetime(2020, 1, 1), 1, 1, 1)]), ("Q4", Q4C, Q4_ROWS),
                 ("Q5", Q5C, [("u", "c")]), ("Q6", Q6C, Q6_FULL)]
        for qid, cols, rows in cases:
            fig = build_answer(qid, cols, rows, WINDOW)["figure"]
            self.assertIn(fig["type"], {"kpi_span", "ranked_bars", "segmented", "window_list", "chain"}, qid)
            self.assertTrue(fig["alt"], qid)
            self.assertNotIn("surface", fig, qid)


class Gauge(unittest.TestCase):
    def geo(self, value, lo=Decimal(50), hi=Decimal(100)):
        return gauge.gauge_geometry(lo, hi, Decimal(value))

    def test_marker_position_and_inside_flag(self):
        for value, inside in ((120, False), (30, False), (75, True), (50, True), (100, True)):
            g = self.geo(value)
            self.assertEqual(g["inside"], inside, value)
            self.assertTrue(24 <= g["marker_x"] <= 456, value)
            self.assertLess(g["band_x1"], g["band_x2"])
        self.assertLess(self.geo(30)["marker_x"], self.geo(30)["band_x1"])
        self.assertGreater(self.geo(120)["marker_x"], self.geo(120)["band_x2"])
        g = self.geo(75)
        self.assertAlmostEqual(g["marker_x"], (g["band_x1"] + g["band_x2"]) / 2, places=3)

    def test_nice_ticks(self):
        self.assertEqual(gauge.nice_ticks(40, 130)[:3], [40, 60, 80])
        self.assertTrue(all(t % 20 == 0 for t in gauge.nice_ticks(40, 130)))
        self.assertEqual(gauge.nice_step(1823), 500)

    def test_spec_outside_goal(self):
        spec = gauge.gauge_spec(Decimal(50), Decimal(100), Decimal("120.0000"), "bpm")
        self.assertEqual(spec["marker"]["text"], "120 bpm, outside goal")
        self.assertTrue(spec["marker"]["outside"])
        self.assertEqual(spec["band"]["label"], "Goal 50–100 bpm")
        self.assertTrue(spec["band"]["inside"])
        self.assertEqual((spec["axis"]["x1"], spec["axis"]["x2"], spec["width"]), (24, 456, 480))
        inside = gauge.gauge_spec(Decimal(50), Decimal(100), Decimal(75), "bpm")
        self.assertFalse(inside["marker"]["outside"])
        self.assertEqual(inside["marker"]["text"], "75 bpm")

    def test_narrow_band_label_goes_below(self):
        spec = gauge.gauge_spec(Decimal(70), Decimal(72), Decimal(200), "bpm")
        self.assertFalse(spec["band"]["inside"])
        self.assertEqual(spec["band"]["label_y"], 138)
        self.assertEqual(spec["band"]["label"], "Goal 70–72 bpm")
        wide = gauge.gauge_spec(Decimal(50), Decimal(100), Decimal(75), "bpm")
        self.assertEqual(wide["band"]["label_y"], 98)

    def test_no_goal_has_marker_only(self):
        spec = gauge.gauge_spec(None, None, Decimal(120), "bpm")
        self.assertIsNone(spec["band"])
        self.assertEqual(spec["marker"]["text"], "120 bpm")
        self.assertFalse(spec["marker"]["outside"])

    def test_estimates_are_at_least_the_measured_glyph_widths(self):


        self.assertGreaterEqual(gauge.MARKER_DIGIT_W, 17.1)
        self.assertGreaterEqual(gauge.TICK_CHAR_W, 11.1)

    def test_long_values_keep_ticks_inside_and_apart(self):
        for value in ("120", "12345.6789", "8000000000.0008", "9999999999.9999"):
            for lo, hi in ((Decimal(50), Decimal(100)), (None, None)):
                variants = gauge.gauge_variants(lo, hi, Decimal(value), "bpm")
                for name in ("wide", "narrow"):
                    spec = variants[name]
                    boxes = []
                    for t in spec["ticks"]:
                        w = len(t["label"]) * gauge.TICK_CHAR_W
                        left = {"start": t["x"], "end": t["x"] - w}.get(t["anchor"], t["x"] - w / 2)
                        self.assertGreaterEqual(left, 0, (name, value, t))
                        self.assertLessEqual(left + w, spec["width"], (name, value, t))
                        boxes.append((left, left + w))
                    for a, b in zip(boxes, boxes[1:]):
                        self.assertLess(a[1], b[0], (name, value, "ticks overlap"))

    def test_long_values_keep_marker_label_inside(self):
        for value in ("8000000000.0008", "4444444444.4444", "6666666666.6666", "8888888888.8888"):
            for lo, hi in ((Decimal(50), Decimal(100)), (None, None)):
                variants = gauge.gauge_variants(lo, hi, Decimal(value), "bpm")
                for name in ("wide", "narrow"):
                    spec, marker = variants[name], variants[name]["marker"]
                    box = gauge.marker_width(marker["text"])
                    left = marker["text_x"] - (box / 2 if marker["anchor"] == "middle" else 0)
                    self.assertGreaterEqual(left, gauge.EDGE - 0.1, (name, value))
                    self.assertLessEqual(left + box, spec["width"] - gauge.EDGE + 0.1, (name, value))

    def test_variants_and_bounds(self):
        for lo, hi, value in ((Decimal(50), Decimal(100), Decimal(120)), (Decimal(50), Decimal(100), Decimal(30)),
                              (Decimal(70), Decimal(72), Decimal(200)), (None, None, Decimal(120)),
                              (Decimal(50), Decimal(100), Decimal("9999999999.9999"))):
            variants = gauge.gauge_variants(lo, hi, value, "bpm")
            self.assertEqual((variants["wide"]["width"], variants["narrow"]["width"]), (480, 340))
            for name in ("wide", "narrow"):
                spec = variants[name]
                width = spec["width"]
                self.assertEqual(spec["axis"]["x2"], width - spec["axis"]["x1"])
                self.assertTrue(0 <= spec["marker"]["x"] <= width, (name, value))
                self.assertTrue(all(0 <= t["x"] <= width for t in spec["ticks"]), name)
                if spec["band"]:
                    self.assertTrue(0 <= spec["band"]["x"] and spec["band"]["x"] + spec["band"]["w"] <= width + 0.2)
                    self.assertTrue(96 <= spec["band"]["label_x"] <= width - 96 or spec["band"]["inside"])
        self.assertEqual(gauge.gauge_variants(Decimal(50), Decimal(100), Decimal(120), "bpm")["alt"],
                         "Value 120 bpm, outside goal. Goal range 50 to 100 bpm.")
        self.assertEqual(gauge.gauge_variants(None, None, Decimal(75), "bpm")["alt"],
                         "Value 75 bpm. No goal covers this time.")

    def test_marker_text_anchor_stays_in_view(self):
        spec = gauge.gauge_spec(Decimal(50), Decimal(100), Decimal(200), "bpm", 340)
        self.assertIn(spec["marker"]["anchor"], ("start", "middle", "end"))
        near_left = gauge.gauge_spec(Decimal(50), Decimal(100), Decimal(0), "bpm")
        self.assertEqual(near_left["marker"]["anchor"], "start")

    VALUES = ("120", "110.75", "49.9999", "12345.6789", "123456789", "9999999999.9999")


    def test_marker_label_and_ticks_fit_for_extreme_values(self):
        for lo, hi in ((Decimal(50), Decimal(100)), (None, None)):
            for value in self.VALUES:
                variants = gauge.gauge_variants(lo, hi, Decimal(value), "bpm")
                for name in ("wide", "narrow"):
                    spec = variants[name]
                    width, marker = spec["width"], spec["marker"]
                    box = gauge.marker_width(marker["text"])
                    left = {"start": marker["text_x"], "middle": marker["text_x"] - box / 2,
                            "end": marker["text_x"] - box}[marker["anchor"]]
                    ctx = (name, value, lo, marker["text"])
                    self.assertGreaterEqual(left, 4 - 0.1, ctx)
                    self.assertLessEqual(left + box, width - 4 + 0.1, ctx)
                    boxes = []
                    for t in spec["ticks"]:
                        w = len(t["label"]) * gauge.TICK_CHAR_W
                        left_edge = {"start": t["x"], "middle": t["x"] - w / 2, "end": t["x"] - w}[t["anchor"]]
                        boxes.append((left_edge, left_edge + w))
                    self.assertTrue(all(0 <= a and b <= width for a, b in boxes), ctx)
                    for a, b in zip(boxes, boxes[1:]):
                        self.assertLessEqual(a[1], b[0], ctx)

    def test_edge_tick_labels_are_anchored_inward(self):
        spec = gauge.gauge_spec(None, None, Decimal("12345.6789"), "bpm", 340)
        self.assertEqual(spec["ticks"][-1]["anchor"], "end")
        for t in gauge.gauge_spec(Decimal(50), Decimal(100), Decimal(75), "bpm")["ticks"]:
            self.assertEqual(t["anchor"], "middle")

    def test_tick_thinning_keeps_the_end_ticks(self):
        crowded = [(f"{n}", 20 + n * 10.0) for n in range(7)]
        kept = gauge._thin_ticks(crowded)
        self.assertEqual((kept[0], kept[-1]), (crowded[0], crowded[-1]))
        self.assertLess(len(kept), len(crowded))
        spread = [("1", 20.0), ("2", 200.0), ("3", 400.0)]
        self.assertEqual(gauge._thin_ticks(spread), spread)

    def test_marker_wording_shortens_only_when_it_cannot_fit(self):
        wide = gauge.gauge_spec(Decimal(50), Decimal(100), Decimal(120), "bpm", 480)
        self.assertEqual(wide["marker"]["text"], "120 bpm, outside goal")
        narrow = gauge.gauge_spec(Decimal(50), Decimal(100), Decimal(120), "bpm", 340)
        self.assertEqual(narrow["marker"]["text"], "120 bpm, outside goal")
        tight = gauge.gauge_spec(Decimal(50), Decimal(100), Decimal("12345.6789"), "bpm", 340)
        self.assertEqual(tight["marker"]["text"], "12345.6789 bpm")
        huge = gauge.gauge_spec(Decimal(50), Decimal(100), Decimal("9999999999.9999"), "bpm", 340)
        self.assertEqual(huge["marker"]["text"], "9999999999.9999 bpm")


if __name__ == "__main__":
    unittest.main()
