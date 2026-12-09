"""The six team questions: plain-English text, inputs, parameters and the run itself.

The SQL comes from the team file via caretrack.queries; this module holds only the wording.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import answers
from .config import DbSettings
from .db import FriendlyDbError, read_session, run_select
from .display import jsonable, receipt, table_json
from .validation import BadRequest, ValidationError, parse_date, parse_id

Q5_MIN = date(2000, 1, 1)
Q5_MAX = date(2099, 12, 31)
Q5_TITLE = "Check the follow-up date."
Q6_MESSAGE = "Choose an alert from the list."

SYNTHEA = "synthea"
DEMO = "demo"
ALL = "all"
SOURCE_LABELS = {SYNTHEA: "Synthea import", DEMO: "Project demo data", ALL: "All data sources"}
TREATMENT_GROUP = "Alerts with treatment or billing"

ALERT_OPTIONS_SQL = (
    "SELECT a.AlertID, a.RaisedAt, a.MetricCode, a.Severity, a.Status, u.Name, "
    "u.SourceSubject, u.SourceDataset, "
    "EXISTS (SELECT 1 FROM Prescription p WHERE p.AlertID = a.AlertID) AS has_followup "
    "FROM Alert a JOIN `User` u ON u.UserID=a.UserID "
    "ORDER BY a.AlertID")
ALERT_ONE_SQL = (
    "SELECT a.AlertID, a.RaisedAt, a.MetricCode, a.Severity, a.Status, u.Name, "
    "u.SourceSubject, u.SourceDataset FROM Alert a JOIN `User` u ON u.UserID=a.UserID "
    "WHERE a.AlertID=%(alert_id)s ORDER BY a.AlertID")


CONNECTION_ERRNOS = (2002, 2003, 2005, 2006, 2013, 2026, 2055)


@dataclass(frozen=True)
class Question:
    qid: str
    short_title: str
    title: str
    what_it_shows: str
    scope: str
    source: str
    column_labels: dict = field(default_factory=dict)
    empty_message: str = "The query ran but returned no rows."
    inputs: tuple = ()

    @property
    def number(self) -> int:
        return int(self.qid[1:])

    @property
    def source_label(self) -> str:
        return SOURCE_LABELS[self.source]


def q5_window(cutoff: date, days: int) -> tuple:
    """Return (window_start, window_end): the `days` days before the cutoff date."""
    return cutoff - timedelta(days=days), cutoff


def window_text(cutoff: date, days: int) -> str:
    start, end = q5_window(cutoff, days)
    return f"Reviews counted: {start.isoformat()} up to, not including, {end.isoformat()}."


QUESTIONS = [
    Question(
        qid="Q1", short_title="Cohort size and visit dates",
        title="How many Synthea patients and visits are in the database, and what dates do the visits span?",
        what_it_shows="The size of the imported Synthea cohort: number of patients, number of visits, "
                      "and the earliest and latest visit start times.",
        scope="Synthea import only (patients and visits that came from the Synthea CSV files).",
        source=SYNTHEA,
        column_labels={"patients": "Patients", "visits": "Visits",
                       "first_visit": "First visit", "last_visit": "Last visit"}),
    Question(
        qid="Q2", short_title="Top 10 medications",
        title="What are the 10 most frequently prescribed medications in the Synthea records, "
              "and how many patients received each?",
        what_it_shows="The ten medication descriptions that appear most often in Synthea prescriptions, "
                      "with the number of prescriptions and the number of different patients.",
        scope="Synthea import only. Top 10, ordered by prescription count (ties by drug name).",
        source=SYNTHEA,
        column_labels={"DrugName": "Medication", "prescriptions": "Prescriptions", "patients": "Patients"}),
    Question(
        qid="Q3", short_title="Busiest 10 visits",
        title="Which 10 Synthea visits involved the most procedures, and how many conditions "
              "and prescriptions were recorded at each?",
        what_it_shows="For each of the busiest visits: the encounter ID, the patient, the visit start time, "
                      "and how many conditions, prescriptions and procedures were recorded.",
        scope="Synthea visits only, top 10 ordered by procedures, then prescriptions, then encounter ID. The "
              "conditions column counts every patient-history row linked to the visit, so in a database built "
              "with load_data.py it also includes the allergy and immunization rows that script adds.",
        source=SYNTHEA,
        column_labels={"encounter": "Encounter ID", "patient": "Patient ID", "StartsAt": "Visit start",
                       "conditions": "Conditions", "prescriptions": "Prescriptions",
                       "procedures": "Procedures"}),
    Question(
        qid="Q4", short_title="Readings inside vs outside goal",
        title="For each health metric, how many device readings were inside vs. outside the "
              "patient's goal range at the time they were taken?",
        what_it_shows="For every metric, how many readings fell inside the patient's goal range and how many "
                      "fell outside it. Metrics with the most out-of-range readings come first.",
        scope="Every reading that falls inside one of its patient's goal periods. The SQL has no dataset "
              "filter, so what you see depends on the database. The old snapshot holds only the demo "
              "fixtures plus generated pulse readings. A database built with load_data.py also has Synthea "
              "vital signs and the 28-day wearable metrics, with one row per metric. Readings added in the "
              "Add a reading view count too. Readings with no goal at that time are not counted.",
        source=ALL,
        column_labels={"MetricCode": "Metric", "in_range": "In range", "out_of_range": "Out of range"},
        empty_message="No readings are covered by a goal period."),
    Question(
        qid="Q5", short_title="Patients due for follow-up",
        title="Which demo patients have had no clinician review in the review window before a follow-up date, "
              "and who is their primary clinician?",
        what_it_shows="Demo patients who are due for follow-up: nobody has reviewed them in the review "
                      "window before the chosen date. Shows each patient's primary clinician.",
        scope="Demo cohort only (patients whose source dataset is 'fixture'), with a primary clinician "
              "assigned on or before the chosen date.",
        source=DEMO,
        column_labels={"SourceSubject": "Patient", "primary_clinician": "Primary clinician"},
        empty_message="No demo patient is due for follow-up on this date: each one was either reviewed "
                      "in this window or did not have a primary clinician yet.",
        inputs=({"name": "cutoff_date", "kind": "date", "label": "Follow-up date (UTC)",
                 "help": "YYYY-MM-DD"},)),
    Question(
        qid="Q6", short_title="From alert to insurance claim",
        title="For a selected alert, what treatment plan, prescription, clinicians and insurance "
              "claim followed it?",
        what_it_shows="The chain from one alert to the treatment plan, prescription, prescriber, "
                      "billing coordinator, claim amount and status, and insurance plan.",
        scope="The alert you pick. It can be a demo fixture or an alert created by load_data.py. Alerts "
              "without a prescription or claim still appear, with a dash (—) in the follow-up columns, "
              "because the query uses LEFT JOINs.",
        source=ALL,
        column_labels={"AlertID": "Alert", "plan": "Treatment plan", "DrugName": "Medication",
                       "prescriber": "Prescriber", "coordinator": "Coordinator",
                       "BilledAmount": "Billed amount", "claim_status": "Claim status",
                       "ProviderName": "Insurer", "PlanName": "Insurance plan"},
        empty_message="No alert with that ID exists.",
        inputs=({"name": "alert_id", "kind": "alert", "label": "Alert"},)),
]

BY_ID = {q.qid: q for q in QUESTIONS}


def get_question(qid) -> Question | None:
    return BY_ID.get(qid) if isinstance(qid, str) else None


def default_cutoff(catalog: dict) -> date:
    return catalog["Q5"].defaults["cutoff_date"]


def window_days(catalog: dict) -> int:
    return catalog["Q5"].defaults["window_days"]


def build_params(qid: str, raw: dict, catalog: dict) -> dict | None:
    """Bound SQL parameters for a question, from the strings the user sent. Raises ValidationError."""
    if qid == "Q5":
        text = raw.get("cutoff_date", default_cutoff(catalog).isoformat())
        try:
            if not isinstance(text, str):
                raise BadRequest("Field 'cutoff_date' must be a string.")
            cutoff = parse_date(
                text, empty_msg="Enter a follow-up date.",
                format_msg="Enter the follow-up date as YYYY-MM-DD, for example 2026-01-10.")
            if not Q5_MIN <= cutoff <= Q5_MAX:
                raise ValueError("Choose a follow-up date between 2000-01-01 and 2099-12-31.")
        except ValueError as err:
            raise ValidationError({"cutoff_date": str(err)}, Q5_TITLE) from None
        start, end = q5_window(cutoff, window_days(catalog))
        return {"cutoff_date": cutoff, "window_start": start, "window_end": end}
    if qid == "Q6":
        try:
            return {"alert_id": parse_id(raw.get("alert_id"), Q6_MESSAGE)}
        except ValueError as err:
            raise ValidationError({"alert_id": str(err)}, Q6_MESSAGE) from None
    return None


def alert_label(row: dict) -> str:
    return (f"Alert {row['AlertID']}: {row['Name']} ({row['SourceSubject']}), {row['MetricCode']}, "
            f"raised {row['RaisedAt']:%Y-%m-%d %H:%M} UTC, status {row['Status']}")


def group_alerts(rows: list) -> list:
    """Picker entries: alerts with a prescription or claim first, then the rest grouped by metric.
    `rows` come ordered by AlertID, and each group keeps that order."""
    def group_of(row):
        return TREATMENT_GROUP if row["has_followup"] else f"{row['MetricCode']} alerts"

    ordered = sorted(rows, key=lambda r: (0, "") if r["has_followup"] else (1, r["MetricCode"]))
    return [{"alert_id": str(r["AlertID"]), "group": group_of(r), "label": alert_label(r),
             "short_label": f"Alert {r['AlertID']}: {r['Name']} ({r['SourceSubject']}), {r['MetricCode']}, "
                            f"{r['RaisedAt']:%Y-%m-%d}"} for r in ordered]


def load_alerts(settings: DbSettings) -> list:
    res = run_select(settings, ALERT_OPTIONS_SQL)
    return group_alerts([dict(zip(res.columns, r)) for r in res.rows])


def _inputs_json(q: Question, catalog: dict) -> list:
    """The question's inputs with the defaults found in the team SQL file."""
    out = [dict(i) for i in q.inputs]
    if q.qid == "Q5":
        cutoff = default_cutoff(catalog)
        out[0].update(default=cutoff.isoformat(),
                      note=window_text(cutoff, window_days(catalog)))
    elif q.qid == "Q6":
        out[0]["default"] = catalog["Q6"].defaults["alert_id"]
    return out


def metadata_json(catalog: dict) -> list:
    return [{"qid": q.qid, "number": q.number, "short_title": q.short_title, "title": q.title,
             "what_it_shows": q.what_it_shows, "scope": q.scope, "source": q.source,
             "source_label": q.source_label, "inputs": _inputs_json(q, catalog),
             "depends_on_readings": catalog[q.qid].reads_readings} for q in QUESTIONS]


def _param_list(params: dict | None) -> list:
    return [{"name": k, "value": str(jsonable(v))} for k, v in (params or {}).items()]


def run_question(settings: DbSettings, catalog: dict, qid: str, raw_params: dict) -> dict:
    """Run one question and return the payload of POST /api/query (without the envelope)."""
    question = BY_ID[qid]
    loaded = catalog[qid]
    params = build_params(qid, raw_params, catalog)
    result = run_select(settings, loaded.sql, params)
    ctx = {"empty_message": question.empty_message}
    note = None
    if qid == "Q5":
        ctx.update(window_start=params["window_start"], window_end=params["window_end"])
        note = window_text(params["cutoff_date"], window_days(catalog))
    elif qid == "Q6" and result.rows:
        ctx["alert"] = _alert_context(settings, params["alert_id"])
    built = answers.build_answer(qid, result.columns, result.rows, ctx)
    rows = [[jsonable(v) for v in row] for row in result.rows]
    return {"qid": qid, "receipt": receipt(len(rows), result.fetched_at_utc, result.elapsed_ms),
            "row_count": len(rows), "sql": loaded.display_sql, "params": _param_list(params),
            "note": note, "empty_message": question.empty_message if not rows else None,
            "notice": built["notice"], "answer": built["answer"], "figure": built["figure"],
            "table": table_json(result.columns, result.rows, question.column_labels), "rows": rows}


def _alert_context(settings: DbSettings, alert_id: int) -> dict | None:
    """Extra alert details for the Q6 chain. Only connection problems are swallowed."""
    try:
        with read_session(settings) as select:
            columns, rows = select(ALERT_ONE_SQL, {"alert_id": alert_id})
    except FriendlyDbError as err:
        if err.errno not in CONNECTION_ERRNOS:
            raise
        print(f"Could not load the alert details for the chain: {err.title}", file=sys.stderr)
        return None
    return dict(zip(columns, rows[0])) if rows else None
