"""Add a reading: lookups, live checks, the insert transaction and the demo helpers.

Only the Reading table is written, in one transaction, and UserID is always derived from the
DeviceID in MySQL. The server validates the exact strings it receives and never substitutes a value.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Optional

import mysql.connector

from . import gauge
from .config import DbSettings
from .db import FriendlyDbError, connect, explain_error, read_session, run_select
from .display import plain_decimal
from .validation import (MAX_VALUE, BadRequest, ValidationError, check_observed_range, parse_date,
                         parse_id, parse_time, parse_value, utc_now)

TIME_BASIS = "UTC"
INPUT_FIELDS = ("device_id", "metric_code", "value", "date", "time")
DEVICE_MESSAGE = "Choose a device from the list."
METRIC_MESSAGE = "Choose a metric from the list."

DEVICE_OPTIONS_SQL = (
    "SELECT d.DeviceID, d.Type, d.IssueDate, d.EndDate, d.UserID, u.Name, u.SourceSubject, "
    "u.SourceDataset FROM Device d JOIN `User` u ON u.UserID=d.UserID ORDER BY d.DeviceID")
DEVICE_ONE_SQL = (
    "SELECT d.DeviceID, d.Type, d.IssueDate, d.EndDate, d.UserID, u.Name, u.SourceSubject, "
    "u.SourceDataset FROM Device d JOIN `User` u ON u.UserID=d.UserID WHERE d.DeviceID=%s "
    "ORDER BY d.DeviceID")
METRIC_OPTIONS_SQL = "SELECT MetricCode, Label, Unit FROM Metric ORDER BY Label, MetricCode"
METRIC_ONE_SQL = "SELECT MetricCode, Label, Unit FROM Metric WHERE MetricCode=%s"
GOAL_SQL = (
    "SELECT GoalID, LowerBound, UpperBound, StartsAt, EndsAt FROM Goal "
    "WHERE UserID=%(user_id)s AND MetricCode=%(metric)s AND StartsAt<=%(at)s "
    "AND (EndsAt IS NULL OR %(at)s<EndsAt) ORDER BY GoalID")
EXISTING_SQL = (
    "SELECT ReadingID, Value FROM Reading "
    "WHERE DeviceID=%(device_id)s AND MetricCode=%(metric)s AND ObservedAt=%(at)s")
TAKEN_MINUTES_SQL = ("SELECT ObservedAt FROM Reading WHERE DeviceID=%s AND MetricCode=%s "
                     "AND ObservedAt>=%s AND ObservedAt<%s")
SELECT_USER_SQL = "SELECT UserID FROM Device WHERE DeviceID=%s"
INSERT_SQL = ("INSERT INTO Reading (DeviceID, UserID, MetricCode, ObservedAt, Value, TimeBasis) "
              "VALUES (%s, %s, %s, %s, %s, %s)")
SELECT_READING_SQL = ("SELECT ReadingID, DeviceID, UserID, MetricCode, ObservedAt, Value, TimeBasis "
                      "FROM Reading WHERE ReadingID=%s")

DEMO_DAY = date(2026, 1, 5)
DUPLICATE_AT = datetime(2026, 1, 2, 9, 1)


@dataclass(frozen=True)
class ReadingInput:
    device_id: int
    metric_code: str
    value: Decimal
    observed_at: datetime
    raw: dict


@dataclass
class InsertOutcome:
    status: str
    reading_id: Optional[int] = None
    user_id: Optional[int] = None
    existing_reading_id: Optional[int] = None
    existing_value: Optional[Decimal] = None


class DuplicateReading(Exception):
    """Another reading already holds this device, metric and timestamp (HTTP 409)."""

    def __init__(self, title: str, reading_id: int, value: Decimal):
        super().__init__(title)
        self.title = title
        self.reading_id = reading_id
        self.value = value


class DemoDataMissing(Exception):
    """The data a demo example needs is not in this database (HTTP 409)."""

    def __init__(self, title: str):
        super().__init__(title)
        self.title = title



def _when(observed_at: datetime) -> str:
    return f"{observed_at:%Y-%m-%d %H:%M} UTC"


def will_store_sentence(value, unit: str, label: str, device_id: int, observed_at: datetime) -> str:
    return f"Saving will store: {plain_decimal(value)} {unit} {label} for Device {device_id} at {_when(observed_at)}."


def duplicate_warning(device_id, label, observed_at, reading_id, value) -> str:
    return (f"Device {device_id} already has a {label} reading at {_when(observed_at)} "
            f"(ReadingID {reading_id}, value {plain_decimal(value)}). Saving will be rejected. "
            "Choose a different time.")


def duplicate_rejection(device_id, label, observed_at, reading_id, value) -> str:
    return (f"Not saved: Device {device_id} already has a {label} reading at {_when(observed_at)} "
            f"(ReadingID {reading_id}, value {plain_decimal(value)}). Each device can record a metric "
            "only once per timestamp. Choose a different time.")


def just_saved_note(reading_id) -> str:
    return f"This is the reading you just saved (ReadingID {reading_id})."


def goal_message(name, label, lower, upper, unit, goal_id, value) -> str:
    inside = lower <= value <= upper
    return (f"{name} has a {label} goal of {plain_decimal(lower)}–{plain_decimal(upper)} {unit} at that "
            f"time (Goal {goal_id}). {plain_decimal(value)} is {'inside' if inside else 'outside'} the "
            f"range, so question 4 will count it as {'in range' if inside else 'out of range'}.")


def no_goal_message(label, name) -> str:
    return f"No {label} goal covers this time for {name}, so question 4 will not count this reading."


def device_window_warning(device: dict) -> str:
    return (f"This date is outside Device {device['DeviceID']}'s issue/end dates "
            f"({_window_text(device)}). The database allows it, but check that it is what you intend.")


def _window_text(device: dict) -> str:
    end = f"ends {device['EndDate']}" if device["EndDate"] else "no end date"
    return f"issued {device['IssueDate']}, {end}"


def saved_message(reading_id) -> str:
    return f"Saved! New ReadingID {reading_id}."


def already_saved_message(reading_id) -> str:
    return f"Already saved as ReadingID {reading_id}. Nothing new was added."


def stored_row_fields(row: dict) -> list:
    """The stored row as shown to the user. The Value is as stored, e.g. 120.0000."""
    values = {"ReadingID": row["ReadingID"], "DeviceID": row["DeviceID"], "UserID": row["UserID"],
              "MetricCode": row["MetricCode"], "ObservedAt": row["ObservedAt"].strftime("%Y-%m-%d %H:%M:%S"),
              "Value": row["Value"], "TimeBasis": row["TimeBasis"]}
    return [{"name": k, "value": str(v)} for k, v in values.items()]



def _strings(raw: dict) -> dict:
    """The five input fields, each a string. Anything else is a structural 400."""
    if not isinstance(raw, dict):
        raise BadRequest("The request body must be a JSON object.")
    out = {}
    for key in INPUT_FIELDS:
        if key not in raw:
            raise BadRequest(f"Missing required field '{key}'.")
        if not isinstance(raw[key], str):
            raise BadRequest(f"Field '{key}' must be a string.")
        out[key] = raw[key]
    return out


def _parse_fields(raw: dict, now=None) -> tuple:
    """Return (parsed, fields): every field problem at once, and the parsed pieces that were fine."""
    text = _strings(raw)
    fields, parsed = {}, {}
    steps = (("device_id", lambda s: parse_id(s, DEVICE_MESSAGE)),
             ("value", parse_value),
             ("date", lambda s: parse_date(s, empty_msg="Enter the observation date.")),
             ("time", parse_time))
    for key, parse in steps:
        try:
            parsed[key] = parse(text[key])
        except ValueError as err:
            fields[key] = str(err)
    if not text["metric_code"].strip():
        fields["metric_code"] = METRIC_MESSAGE
    else:
        parsed["metric_code"] = text["metric_code"]
    if "date" in parsed and "time" in parsed:
        parsed["observed_at"] = datetime.combine(parsed["date"], parsed["time"])
        try:
            check_observed_range(parsed["observed_at"], now)
        except ValueError as err:
            fields["observed_at"] = str(err)
    return parsed, fields, text


def parse_reading_input(raw: dict, now=None) -> ReadingInput:
    """Parse and validate one reading. Raises ValidationError holding every field message."""
    parsed, fields, text = _parse_fields(raw, now)
    if fields:
        raise ValidationError(fields)
    return ReadingInput(parsed["device_id"], parsed["metric_code"], parsed["value"],
                        parsed["observed_at"], text)


def _revalidate(r: ReadingInput, now=None) -> None:
    """The insert checks again, so a caller that skipped parse_reading_input cannot store bad data."""
    fields = {}
    if not isinstance(r.value, Decimal) or not r.value.is_finite() or r.value < 0 or r.value > MAX_VALUE \
            or -r.value.as_tuple().exponent > 4:
        fields["value"] = "Enter a plain number such as 120 or 72.5."
    try:
        check_observed_range(r.observed_at, now)
    except ValueError as err:
        fields["observed_at"] = str(err)
    if fields:
        raise ValidationError(fields)



def _dicts(columns, rows) -> list:
    return [dict(zip(columns, row)) for row in rows]


def _device_row(select, device_id: int) -> Optional[dict]:
    rows = _dicts(*select(DEVICE_ONE_SQL, (device_id,)))
    return rows[0] if rows else None


def _metric_row(select, code: str) -> Optional[dict]:
    """The Metric row whose code equals `code` exactly (MySQL compares case-insensitively)."""
    return next((m for m in _dicts(*select(METRIC_ONE_SQL, (code,))) if m["MetricCode"] == code), None)


def _existing_row(select, device_id: int, code: str, at: datetime) -> Optional[dict]:
    rows = _dicts(*select(EXISTING_SQL, {"device_id": device_id, "metric": code, "at": at}))
    return rows[0] if rows else None


def fetch_reading(settings: DbSettings, reading_id: int) -> Optional[dict]:
    res = run_select(settings, SELECT_READING_SQL, (reading_id,))
    return dict(zip(res.columns, res.rows[0])) if res.rows else None


def _device_label(d: dict, detail: bool) -> str:
    text = f"Device {d['DeviceID']}: {d['Name']} ({d['SourceSubject']})"
    return f"{text}, {_window_text(d)}" if detail else text


def options(settings: DbSettings, now=None) -> dict:
    """Devices and metrics for the two dropdowns, and the current UTC date and time."""
    with read_session(settings) as select:
        devices = _dicts(*select(DEVICE_OPTIONS_SQL))
        metrics = _dicts(*select(METRIC_OPTIONS_SQL))
    now = now or utc_now()
    return {
        "devices": [{"device_id": str(d["DeviceID"]), "label": _device_label(d, True),
                     "short_label": _device_label(d, False),
                     "issue_date": str(d["IssueDate"]),
                     "end_date": str(d["EndDate"]) if d["EndDate"] else None} for d in devices],
        "metrics": [{"code": m["MetricCode"], "name": m["Label"], "unit": m["Unit"],
                     "label": f"{m['Label']} ({m['Unit']})"} for m in metrics],
        "now_utc": {"date": f"{now:%Y-%m-%d}", "time": f"{now:%H:%M}"}}



def classify_duplicate(existing: dict, value: Decimal, last_saved, settings: DbSettings) -> str:
    """'already_saved' only for the reading this browser just saved, in this database, with this value."""
    if (isinstance(last_saved, dict)
            and str(last_saved.get("reading_id")) == str(existing["ReadingID"])
            and last_saved.get("database") == settings.database
            and last_saved.get("host") == settings.host
            and str(last_saved.get("port")) == str(settings.port)
            and existing["Value"] == value):
        return "already_saved"
    return "duplicate"



def _invalid(text: dict, fields: dict) -> dict:
    return {"valid": False, "input": text, "fields": fields, "will_store": None, "messages": [],
            "duplicate": None, "gauge": None}


def check_reading(settings: DbSettings, raw: dict, last_saved=None, now=None) -> dict:
    """Read-only pre-save check. Field problems come back as valid=False, never as an exception."""
    parsed, fields, text = _parse_fields(raw, now)
    if fields:
        return _invalid(text, fields)
    with read_session(settings) as select:
        device = _device_row(select, parsed["device_id"])
        metric = _metric_row(select, parsed["metric_code"])
        if device is None:
            fields["device_id"] = (f"Device {parsed['device_id']} does not exist in this database. "
                                   "Reload the page to refresh the list.")
        if metric is None:
            fields["metric_code"] = (f"'{parsed['metric_code']}' is not a metric code in this database "
                                     "(codes are case-sensitive). Choose a metric from the list.")
        if fields:
            return _invalid(text, fields)
        at, value = parsed["observed_at"], parsed["value"]
        existing = _existing_row(select, device["DeviceID"], metric["MetricCode"], at)
        goals = _dicts(*select(GOAL_SQL, {"user_id": device["UserID"], "metric": metric["MetricCode"],
                                          "at": at}))
    label, unit = metric["Label"], metric["Unit"]
    messages = []
    if parsed["date"] < device["IssueDate"] or (device["EndDate"] and parsed["date"] > device["EndDate"]):
        messages.append({"level": "warning", "code": "device_window", "text": device_window_warning(device)})
    duplicate = None
    blocked = False
    if existing:
        is_last = classify_duplicate(existing, value, last_saved, settings) == "already_saved"
        duplicate = {"reading_id": str(existing["ReadingID"]), "value": plain_decimal(existing["Value"]),
                     "is_last_saved": is_last}
        if is_last:
            messages.append({"level": "info", "code": "just_saved", "text": just_saved_note(existing["ReadingID"])})
        else:
            blocked = True
            messages.append({"level": "warning", "code": "duplicate",
                             "text": duplicate_warning(device["DeviceID"], label, at,
                                                       existing["ReadingID"], existing["Value"])})
    if not blocked:
        if not goals:
            messages.append({"level": "info", "code": "no_goal", "text": no_goal_message(label, device["Name"])})
        for g in goals:
            messages.append({"level": "info", "code": "goal",
                             "text": goal_message(device["Name"], label, g["LowerBound"], g["UpperBound"],
                                                  unit, g["GoalID"], value)})
    first = goals[0] if goals else None
    spec = gauge.gauge_variants(first["LowerBound"] if first else None,
                                first["UpperBound"] if first else None, value, unit)
    return {"valid": True, "input": text, "fields": {},
            "will_store": will_store_sentence(value, unit, label, device["DeviceID"], at),
            "messages": messages, "duplicate": duplicate, "gauge": spec}



def _rollback_quietly(conn) -> None:
    try:
        conn.rollback()
    except mysql.connector.Error:
        pass


def insert_reading(settings: DbSettings, r: ReadingInput, now=None) -> InsertOutcome:
    """Insert one Reading in a single transaction. Commits only on success; otherwise rolls back.

    An existing row for the same device, metric and timestamp is detected before the INSERT, so a
    rejected duplicate does not consume an AUTO_INCREMENT id.
    """
    _revalidate(r, now)
    conn = None
    committed = False
    try:
        conn = connect(settings, autocommit=False)
        cur = conn.cursor()
        conn.start_transaction()
        cur.execute(SELECT_USER_SQL, (r.device_id,))
        row = cur.fetchone()
        if row is None:
            return InsertOutcome("device_missing")
        user_id = int(row[0])
        cur.execute(METRIC_ONE_SQL, (r.metric_code,))
        if r.metric_code not in [m[0] for m in cur.fetchall()]:
            return InsertOutcome("metric_missing")
        cur.execute(EXISTING_SQL, {"device_id": r.device_id, "metric": r.metric_code, "at": r.observed_at})
        existing = cur.fetchone()
        if existing is not None:
            return InsertOutcome("duplicate", existing_reading_id=int(existing[0]), existing_value=existing[1])
        cur.execute(INSERT_SQL, (r.device_id, user_id, r.metric_code, r.observed_at, r.value, TIME_BASIS))
        reading_id = cur.lastrowid
        conn.commit()
        committed = True
        return InsertOutcome("saved", reading_id=reading_id, user_id=user_id)
    except mysql.connector.Error as err:
        if conn is not None:
            _rollback_quietly(conn)
        if getattr(err, "errno", None) == 1062 and conn is not None and conn.is_connected():
            existing = _race_winner(conn, r)
            if existing is not None:
                return InsertOutcome("duplicate", existing_reading_id=int(existing[0]), existing_value=existing[1])
        raise explain_error(err, settings) from None
    finally:
        if conn is not None:
            if not committed:
                _rollback_quietly(conn)
            try:
                conn.close()
            except mysql.connector.Error:
                pass


def _race_winner(conn, r: ReadingInput):
    """After a 1062 error: the row another writer committed first, or None."""
    try:
        cur = conn.cursor()
        cur.execute(EXISTING_SQL, {"device_id": r.device_id, "metric": r.metric_code, "at": r.observed_at})
        return cur.fetchone()
    except mysql.connector.Error:
        return None


def save_reading(settings: DbSettings, raw: dict, last_saved=None, now=None) -> dict:
    """Validate, insert and describe the outcome.

    Returns {"status": "saved" | "already_saved", ...}. Raises ValidationError, DuplicateReading
    or FriendlyDbError (the transaction was rolled back).
    """
    r = parse_reading_input(raw, now)
    outcome = insert_reading(settings, r, now)
    if outcome.status == "device_missing":
        raise ValidationError({"device_id": f"Device {r.device_id} does not exist in this database. "
                                            "Reload the page to refresh the list."})
    if outcome.status == "metric_missing":
        raise ValidationError({"metric_code": f"'{r.metric_code}' is not a metric code in this database "
                                              "(codes are case-sensitive). Choose a metric from the list."})
    if outcome.status == "duplicate":
        existing = {"ReadingID": outcome.existing_reading_id, "Value": outcome.existing_value}
        if classify_duplicate(existing, r.value, last_saved, settings) == "already_saved":
            return _described("already_saved", outcome.existing_reading_id,
                              already_saved_message(outcome.existing_reading_id), settings)
        with read_session(settings) as select:
            label = _metric_row(select, r.metric_code)["Label"]
        raise DuplicateReading(duplicate_rejection(r.device_id, label, r.observed_at,
                                                   outcome.existing_reading_id, outcome.existing_value),
                               outcome.existing_reading_id, outcome.existing_value)
    return _described("saved", outcome.reading_id, saved_message(outcome.reading_id), settings)


def _described(status: str, reading_id: int, message: str, settings: DbSettings) -> dict:
    """Re-read the stored row. If that fails the save still counts; a note says so."""
    try:
        row = fetch_reading(settings, reading_id)
    except FriendlyDbError:
        row = None
    note = None if row else "The reading was committed, but the stored row could not be re-read just now."
    return {"status": status, "reading_id": str(reading_id), "message": message,
            "stored_row": {"fields": stored_row_fields(row)} if row else None, "note": note}



def pick_free_minute(taken: set, start: time = time(8, 30)) -> Optional[time]:
    """First minute from `start` to 23:59 that is not in `taken`, or None when every minute is taken."""
    minute = start.hour * 60 + start.minute
    for m in range(minute, 24 * 60):
        candidate = time(m // 60, m % 60)
        if candidate not in taken:
            return candidate
    return None


def demo_fill(settings: DbSettings, example: str) -> dict:
    """Values for one of the two demo buttons. Nothing is written. Raises DemoDataMissing."""
    with read_session(settings) as select:
        if example == "demo":
            if _device_row(select, 2) is None or _metric_row(select, "pulse") is None:
                raise DemoDataMissing("The demo example needs Device 2 and the Pulse metric, but this "
                                      "database has no Device 2. Fill in the form by hand.")
            day = datetime.combine(DEMO_DAY, time(0, 0))
            _, rows = select(TAKEN_MINUTES_SQL, (2, "pulse", day, day + timedelta(days=1)))
            free = pick_free_minute({row[0].time() for row in rows})
            if free is None:
                raise DemoDataMissing("Every minute from 08:30 on 2026-01-05 already has a Device 2 Pulse "
                                      "reading. Pick another date by hand.")
            fill = {"device_id": "2", "metric_code": "pulse", "value": "120",
                    "date": DEMO_DAY.isoformat(), "time": f"{free:%H:%M}"}
            return {"fill": fill, "message": "Filled in the demo example. Nothing is saved until you "
                                             "click Save reading."}
        if _existing_row(select, 1, "pulse", DUPLICATE_AT) is None:
            raise DemoDataMissing("There is no Device 1 Pulse reading at 2026-01-02 09:01 in this "
                                  "database, so this example would not be a duplicate.")
    fill = {"device_id": "1", "metric_code": "pulse", "value": "110", "date": "2026-01-02", "time": "09:01"}
    return {"fill": fill, "message": "Filled in the duplicate example. Nothing is saved until you "
                                     "click Save reading."}
