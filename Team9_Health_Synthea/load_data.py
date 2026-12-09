# Python app for Final Project
# Run after 01_schema.sql, 02_integrity.sql, 05_exceptions.sql, and import_synthea.py
# Prepare and insert records into database

import csv
import datetime
import io
import random
import re
import zipfile

import mysql.connector

ARCHIVE = "source/synthea.zip"
COHORT = "Synthea%"

# Synthetic data metrics and classes
METRICS = [
    ("heart_rate", "Heart rate", "bpm"),
    ("glucose", "Glucose", "mg/dL"),
    ("systolic_bp", "Systolic blood pressure", "mmHg"),
    ("diastolic_bp", "Diastolic blood pressure", "mmHg"),
    ("respiratory_rate", "Respiratory rate", "per minute"),
]
OBSERVATION_CODE = {
    "Heart rate": "heart_rate",
    "Glucose [Mass/volume] in Blood": "glucose",
    "Systolic Blood Pressure": "systolic_bp",
    "Diastolic Blood Pressure": "diastolic_bp",
    "Respiratory rate": "respiratory_rate",
}
GOAL_BOUNDS = {
    "heart_rate": (60, 100),
    "glucose": (70, 180),
    "systolic_bp": (90, 140),
    "diastolic_bp": (60, 90),
    "respiratory_rate": (12, 20),
}
BLOOD_TYPES = ["O+", "A+", "B+", "O-", "A-", "AB+", "B-", "AB-"]
BLOOD_WEIGHTS = [38, 34, 9, 7, 6, 3, 2, 1]
CHANNELS = ["phone", "portal", "in person"]
FREQUENCIES = ["once daily", "twice daily", "three times daily", "at bedtime", "every 8 hours"]
DOSE_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*(MG|MCG|ML|UNT|MEQ)", re.IGNORECASE)
GLUCOSE_METER = "Blood glucose meter (physical object)"

# Derived wearable data (one value per patient day)
SUITE_START = datetime.date(2026, 11, 10)
SUITE_DAYS = 28
SUITE_METRICS = [
    ("steps", "Steps", "count"),
    ("hrv", "Heart rate variability", "ms"),
    ("spo2", "Blood oxygen", "%"),
    ("active_zone_minutes", "Active zone minutes", "minute"),
    ("rem_sleep", "REM sleep", "minute"),
    ("deep_sleep", "Deep sleep", "minute"),
    ("light_sleep", "Light sleep", "minute"),
    ("stress_score", "Stress score", "score"),
    ("cognitive_load_minutes", "Cognitive load minutes", "minute"),
]
SUITE_BOUNDS = {
    "steps": (5000, 15000),
    "heart_rate": (60, 100),
    "hrv": (30, 90),
    "spo2": (95, 100),
    "active_zone_minutes": (10, 90),
    "rem_sleep": (70, 140),
    "deep_sleep": (50, 130),
    "light_sleep": (160, 340),
    "stress_score": (0, 60),
    "cognitive_load_minutes": (30, 180),
}
WRIST_METRICS = {"steps", "heart_rate", "hrv", "spo2", "active_zone_minutes"}


# Helpers to read Synthea data
def read_csv(archive, name):
    with archive.open(name) as raw:
        text = io.TextIOWrapper(raw, encoding = "utf-8-sig")
        return list(csv.DictReader(text))
def parse_instant(value):
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    moment = datetime.datetime.fromisoformat(value)
    return moment.astimezone(datetime.timezone.utc).replace(tzinfo=None)

# Other pre-processing helpers
def parse_date(value):
    if not value:
        return None
    return datetime.date.fromisoformat(value[:10])
def parse_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:
        return None
    return number
def email_for(name, user_id):
    parts = []
    for character in name.lower():
        if character.isalnum():
            parts.append(character)
        elif character == " ":
            parts.append(".")
    local = "".join(parts).strip(".")
    if not local:
        local = "patient"
    return local[:40] + str(user_id) + "@clinic.example"
def phone_for(user_id):
    return "312-555-%04d" % (user_id % 10000)
def dose_from_name(drug_name):
    found = DOSE_PATTERN.search(drug_name)
    if found:
        return float(found.group(1)), found.group(2).upper()
    return random.choice([5, 10, 20, 25, 50, 100]), "MG"

# Pre-process and load Synthea data
def merge_periods(periods):
    periods = sorted(periods, key=lambda item: (item[0], item[1] is None, item[1] or datetime.date.min))
    merged = []
    for start, end in periods:
        if end is not None and end < start:
            continue
        if not merged:
            merged.append([start, end])
            continue
        previous_end = merged[-1][1]
        if previous_end is None or start <= previous_end:
            if previous_end is not None and (end is None or end > previous_end):
                merged[-1][1] = end
            elif end is None:
                merged[-1][1] = None
        else:
            merged.append([start, end])
    return merged
def load_users(cursor):
    cursor.execute(
        "SELECT UserID, SourceSubject, Name, PrimaryClinicianID, PrimarySince "
        "FROM `User` WHERE SourceDataset LIKE %s ORDER BY UserID",
        (COHORT,)
    )
    users = {}
    for user_id, source_subject, name, clinician_id, primary_since in cursor:
        users[source_subject] = {
            "user_id": user_id,
            "name": name,
            "clinician_id": clinician_id,
            "primary_since": primary_since,
        }
    return users
def load_visits(cursor):
    cursor.execute(
        "SELECT SourceUUID, VisitID, UserID FROM Visit WHERE SourceUUID IS NOT NULL"
    )
    visits = {}
    for source_uuid, visit_id, user_id in cursor:
        visits[source_uuid] = (visit_id, user_id)
    return visits
def load_prescriptions(cursor):
    cursor.execute(
        "SELECT PrescriptionID, UserID, DrugName, StartDate "
        "FROM Prescription WHERE SyntheaRow IS NOT NULL "
        "ORDER BY SyntheaRow"
    )
    return list(cursor)

# Perform pre-processing and insert into tables
def insert_metrics(cursor):
    add_metric = ("INSERT INTO Metric "
                  "(MetricCode, Label, Unit) "
                  "VALUES (%s, %s, %s)")
    for metric_code, label, unit in METRICS:
        cursor.execute(add_metric, (metric_code, label, unit))

def insert_coordinator(cursor):
    add_clinician = ("INSERT INTO Clinician "
                     "(Name, Role, Specialty) "
                     "VALUES (%s, %s, %s)")
    cursor.execute(add_clinician, ("Care Coordinator", "coordinator", "Care coordination"))
    return cursor.lastrowid

def insert_care_team(cursor, users, coordinator_id):
    add_member = ("INSERT INTO CareTeamMember "
                  "(UserID, ClinicianID, ClinicianRole, Since) "
                  "VALUES (%s, %s, %s, %s)")
    for user in users.values():
        cursor.execute(add_member, (
            user["user_id"], coordinator_id, "coordinator", user["primary_since"]
        ))

def update_users(cursor, users, observations):
    height = {}
    weight = {}
    for row in observations:
        user = users.get(row["PATIENT"])
        if user is None:
            continue
        value = parse_number(row["VALUE"])
        if value is None or value <= 0:
            continue
        observed = parse_instant(row["DATE"])
        if row["DESCRIPTION"] == "Body Height" and row["UNITS"] == "cm" and 50 <= value <= 250:
            current = height.get(user["user_id"])
            if current is None or observed > current[0]:
                height[user["user_id"]] = (observed, value)
        elif row["DESCRIPTION"] == "Body Weight" and row["UNITS"] == "kg" and 2 <= value <= 400:
            current = weight.get(user["user_id"])
            if current is None or observed > current[0]:
                weight[user["user_id"]] = (observed, value)

    update_user = ("UPDATE `User` "
                   "SET Height = %s, Weight = %s, BloodType = %s, Email = %s, Phone = %s "
                   "WHERE UserID = %s")
    for user in users.values():
        user_id = user["user_id"]
        height_cm = height[user_id][1] if user_id in height else None
        weight_kg = weight[user_id][1] if user_id in weight else None
        blood_type = random.choices(BLOOD_TYPES, weights=BLOOD_WEIGHTS, k=1)[0]
        cursor.execute(update_user, (
            height_cm, weight_kg, blood_type,
            email_for(user["name"], user_id), phone_for(user_id), user_id
        ))

def prepare_readings(users, observations, devices):
    meter_start = {}
    for row in devices:
        if row["DESCRIPTION"] != GLUCOSE_METER:
            continue
        user = users.get(row["PATIENT"])
        if user is None:
            continue
        start = parse_date(row["START"])
        current = meter_start.get(user["user_id"])
        if start is not None and (current is None or start < current):
            meter_start[user["user_id"]] = start

    readings = []
    seen = set()
    for row in observations:
        metric_code = OBSERVATION_CODE.get(row["DESCRIPTION"])
        user = users.get(row["PATIENT"])
        if metric_code is None or user is None or row["TYPE"] != "numeric":
            continue
        value = parse_number(row["VALUE"])
        if value is None:
            continue
        observed_at = parse_instant(row["DATE"])
        device_type = "isf" if metric_code == "glucose" else "wrist"
        key = (user["user_id"], device_type, metric_code, observed_at)
        if key in seen:
            continue
        seen.add(key)
        readings.append({
            "user_id": user["user_id"],
            "device_type": device_type,
            "metric_code": metric_code,
            "observed_at": observed_at,
            "value": round(value, 4),
            "time_basis": row["CATEGORY"] or "vital-signs",
        })
    return readings, meter_start

def insert_devices(cursor, readings, meter_start):
    add_device = ("INSERT INTO Device "
                  "(UserID, Type, IssueDate, EndDate) "
                  "VALUES (%s, %s, %s, %s)")
    earliest = {}
    for reading in readings:
        key = (reading["user_id"], reading["device_type"])
        observed_date = reading["observed_at"].date()
        if key not in earliest or observed_date < earliest[key]:
            earliest[key] = observed_date

    device_ids = {}
    for (user_id, device_type), first_reading in sorted(earliest.items()):
        issue_date = first_reading
        if device_type == "isf" and user_id in meter_start and meter_start[user_id] <= first_reading:
            issue_date = meter_start[user_id]
        cursor.execute(add_device, (user_id, device_type, issue_date, None))
        device_ids[(user_id, device_type)] = cursor.lastrowid
    return device_ids

def insert_readings(cursor, readings, device_ids):
    add_reading = ("INSERT INTO Reading "
                   "(DeviceID, UserID, MetricCode, ObservedAt, Value, TimeBasis) "
                   "VALUES (%s, %s, %s, %s, %s, %s)")
    stored = []
    for reading in readings:
        device_id = device_ids[(reading["user_id"], reading["device_type"])]
        cursor.execute(add_reading, (
            device_id, reading["user_id"], reading["metric_code"],
            reading["observed_at"], reading["value"], reading["time_basis"]
        ))
        stored.append({
            "reading_id": cursor.lastrowid,
            "user_id": reading["user_id"],
            "metric_code": reading["metric_code"],
            "observed_at": reading["observed_at"],
            "value": reading["value"],
        })
    return stored

def insert_goals(cursor, users, readings):
    add_goal = ("INSERT INTO Goal "
                "(UserID, ClinicianID, AuthorRole, MetricCode, LowerBound, UpperBound, StartsAt, EndsAt) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)")
    by_user = {user["user_id"]: user for user in users.values()}
    first_seen = {}
    for reading in readings:
        key = (reading["user_id"], reading["metric_code"])
        if key not in first_seen or reading["observed_at"] < first_seen[key]:
            first_seen[key] = reading["observed_at"]

    goals = {}
    for (user_id, metric_code), starts_at in sorted(first_seen.items()):
        lower_bound, upper_bound = GOAL_BOUNDS[metric_code]
        clinician_id = by_user[user_id]["clinician_id"]
        cursor.execute(add_goal, (
            user_id, clinician_id, "primary", metric_code,
            lower_bound, upper_bound, starts_at, None
        ))
        goals[(user_id, metric_code)] = cursor.lastrowid
    return goals

def insert_alerts(cursor, readings, goals):
    add_alert = ("INSERT INTO Alert "
                 "(ReadingID, GoalID, UserID, MetricCode, RaisedAt, Severity, Status) "
                 "VALUES (%s, %s, %s, %s, %s, %s, %s)")
    alerts = []
    for reading in readings:
        lower_bound, upper_bound = GOAL_BOUNDS[reading["metric_code"]]
        if lower_bound <= reading["value"] <= upper_bound:
            continue
        goal_id = goals[(reading["user_id"], reading["metric_code"])]
        severity = "high" if reading["value"] > upper_bound else "low"
        cursor.execute(add_alert, (
            reading["reading_id"], goal_id, reading["user_id"], reading["metric_code"],
            reading["observed_at"], severity, "open"
        ))
        alerts.append({
            "alert_id": cursor.lastrowid,
            "user_id": reading["user_id"],
            "raised_at": reading["observed_at"],
        })
    return alerts

def insert_history(cursor, users, visits, allergies, immunizations):
    add_history = ("INSERT INTO UserHistory "
                   "(UserID, VisitID, Category, Event, Detail, Status, OnsetDate, EndDate) "
                   "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)")

    def visit_for(patient_id, encounter_id):
        user = users.get(patient_id)
        visit = visits.get(encounter_id)
        if user is None or visit is None or visit[1] != user["user_id"]:
            return None
        return visit[0]

    count = 0
    for row in allergies:
        user = users.get(row["PATIENT"])
        if user is None or not row["DESCRIPTION"]:
            continue
        onset = parse_date(row["START"])
        end = parse_date(row["STOP"])
        if onset is not None and end is not None and end < onset:
            continue
        detail = row["DESCRIPTION1"] or row["CODE"]
        cursor.execute(add_history, (
            user["user_id"], visit_for(row["PATIENT"], row["ENCOUNTER"]),
            "allergy", row["DESCRIPTION"][:160], detail or None,
            "ended" if row["STOP"] else "open", onset, end
        ))
        count += 1

    for row in immunizations:
        user = users.get(row["PATIENT"])
        if user is None or not row["DESCRIPTION"]:
            continue
        onset = parse_date(row["DATE"])
        cursor.execute(add_history, (
            user["user_id"], visit_for(row["PATIENT"], row["ENCOUNTER"]),
            "immunization", row["DESCRIPTION"][:160], row["CODE"] or None,
            "ended", onset, None
        ))
        count += 1
    return count

def insert_plans(cursor, payers):
    add_plan = ("INSERT INTO InsurancePlan "
                "(ProviderName, PlanName) "
                "VALUES (%s, %s)")
    plan_ids = {}
    for row in payers:
        provider_name = row["NAME"][:120]
        plan_name = row["OWNERSHIP"][:120] or "Standard"
        cursor.execute(add_plan, (provider_name, plan_name))
        plan_ids[row["Id"]] = {
            "plan_id": cursor.lastrowid,
            "name": provider_name,
        }
    return plan_ids

def insert_enrollments(cursor, users, transitions, plan_ids):
    grouped = {}
    for row in transitions:
        user = users.get(row["PATIENT"])
        plan = plan_ids.get(row["PAYER"])
        if user is None or plan is None:
            continue
        start = parse_date(row["START_DATE"])
        end = parse_date(row["END_DATE"])
        if start is None:
            continue
        grouped.setdefault((user["user_id"], plan["plan_id"]), []).append((start, end))

    add_enrollment = ("INSERT INTO Insurance "
                      "(UserID, PlanID, MemberNumber, StartDate, EndDate) "
                      "VALUES (%s, %s, %s, %s, %s)")
    enrollments = []
    for (user_id, plan_id), periods in sorted(grouped.items()):
        for start, end in merge_periods(periods):
            member_number = "SYN-%d-%d" % (user_id, start.year)
            cursor.execute(add_enrollment, (user_id, plan_id, member_number, start, end))
            enrollments.append({
                "insurance_id": cursor.lastrowid,
                "user_id": user_id,
                "plan_name": next(item["name"] for item in plan_ids.values() if item["plan_id"] == plan_id),
                "start": start,
                "end": end,
            })
    return enrollments

def prepare_prescriptions(prescriptions, medication_rows, encounters):
    usable = []
    for row in medication_rows:
        encounter = encounters.get(row["ENCOUNTER"])
        if encounter is None or row["PATIENT"] != encounter["PATIENT"]:
            continue
        if row["STOP"] and row["STOP"][:10] < row["START"][:10]:
            continue
        usable.append(row)

    if len(usable) != len(prescriptions):
        raise RuntimeError(
            "Medication file has %d usable rows and Prescription has %d Synthea rows"
            % (len(usable), len(prescriptions))
        )

    for prescription, row in zip(prescriptions, usable):
        prescription_id, user_id, drug_name, start_date = prescription
        dose, dose_unit = dose_from_name(drug_name)
        frequency = random.choice(FREQUENCIES)
        instructions = "Take %s %s %s." % (dose, dose_unit, frequency)
        row_cost = parse_number(row["TOTALCOST"])
        row_coverage = parse_number(row["PAYER_COVERAGE"])
        yield {
            "prescription_id": prescription_id,
            "user_id": user_id,
            "start_date": start_date,
            "total_cost": 0 if row_cost is None or row_cost < 0 else round(row_cost, 2),
            "payer_coverage": 0 if row_coverage is None or row_coverage < 0 else round(row_coverage, 2),
            "dose": dose,
            "dose_unit": dose_unit,
            "frequency": frequency,
            "instructions": instructions,
        }

def apply_prescription_updates(cursor, updates, coordinator_id):
    update_prescription = ("UPDATE Prescription "
                           "SET Dose = %s, DoseUnit = %s, Frequency = %s, "
                           "Instructions = %s, CoordinatorID = %s "
                           "WHERE PrescriptionID = %s AND Dose IS NULL")
    for item in updates:
        cursor.execute(update_prescription, (
            item["dose"], item["dose_unit"], item["frequency"],
            item["instructions"], coordinator_id, item["prescription_id"]
        ))

def insert_claims(cursor, updates, enrollments, coordinator_id):
    add_claim = ("INSERT INTO Claim "
                 "(PrescriptionID, InsuranceID, UserID, CoordinatorID, BilledAt, BilledAmount, Status) "
                 "VALUES (%s, %s, %s, %s, %s, %s, %s)")
    by_user = {}
    for enrollment in enrollments:
        by_user.setdefault(enrollment["user_id"], []).append(enrollment)

    count = 0
    for item in updates:
        covering = None
        for enrollment in by_user.get(item["user_id"], []):
            if enrollment["plan_name"] == "NO_INSURANCE":
                continue
            if enrollment["start"] > item["start_date"]:
                continue
            if enrollment["end"] is not None and enrollment["end"] < item["start_date"]:
                continue
            if covering is None or enrollment["start"] > covering["start"]:
                covering = enrollment
        if covering is None:
            continue
        billed_at = datetime.datetime.combine(item["start_date"], datetime.time(12, 0))
        status = "paid" if item["payer_coverage"] >= item["total_cost"] else "submitted"
        cursor.execute(add_claim, (
            item["prescription_id"], covering["insurance_id"], item["user_id"],
            coordinator_id, billed_at, item["total_cost"], status
        ))
        count += 1
    return count

def insert_contacts(cursor, users, alerts):
    add_contact = ("INSERT INTO Contact "
                   "(UserID, ClinicianID, AlertID, ContactedAt, Channel, Purpose, Status, Note) "
                   "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)")
    by_user = {user["user_id"]: user for user in users.values()}
    first_alert = {}
    for alert in alerts:
        current = first_alert.get(alert["user_id"])
        if current is None or alert["raised_at"] < current["raised_at"]:
            first_alert[alert["user_id"]] = alert

    contacts = []
    for user_id, alert in sorted(first_alert.items()):
        user = by_user[user_id]
        contacted_at = alert["raised_at"] + datetime.timedelta(hours=1)
        cursor.execute(add_contact, (
            user_id, user["clinician_id"], alert["alert_id"], contacted_at,
            random.choice(CHANNELS), "Out of range reading", "completed",
            "Patient asked about a reading outside the goal."
        ))
        contacts.append({
            "contact_id": cursor.lastrowid,
            "user_id": user_id,
            "clinician_id": user["clinician_id"],
            "contacted_at": contacted_at,
        })
    return contacts

# Helper to build one day of wearable values
def suite_day_values(user_id, day_index):
    rng = random.Random(17 * 100000 + user_id * 100 + day_index)
    rare = rng.randrange(14) == 0
    steps = rng.randint(1500, 4500) if rare else rng.randint(5500, 12000)
    if steps < 4000:
        active_minutes = rng.randint(0, 8)
    else:
        active_minutes = max(10, min(90, steps // 200 + rng.randint(-4, 6)))
    heart_rate = rng.choice([54, 56, 58, 104, 108]) if rare else rng.randint(64, 88)
    hrv = rng.randint(15, 26) if rare else rng.randint(35, 70)
    spo2 = round(rng.uniform(91.0, 94.2), 1) if rare else round(rng.uniform(96.0, 99.0), 1)
    rem_minutes = rng.randint(35, 55) if rare else rng.randint(80, 110)
    deep_minutes = rng.randint(60, 95)
    light_minutes = max(210, 360 - rem_minutes - deep_minutes)
    light_minutes = min(light_minutes + rng.randint(0, 40), 320)
    stress_score = rng.randint(68, 88) if rare else rng.randint(15, 48)
    cognitive_minutes = rng.randint(200, 280) if rare else rng.randint(45, 150)
    return {
        "steps": steps,
        "heart_rate": heart_rate,
        "hrv": hrv,
        "spo2": spo2,
        "active_zone_minutes": active_minutes,
        "rem_sleep": rem_minutes,
        "deep_sleep": deep_minutes,
        "light_sleep": light_minutes,
        "stress_score": stress_score,
        "cognitive_load_minutes": cognitive_minutes,
    }

def insert_derived_suite(cursor, users):
    add_metric = ("INSERT INTO Metric (MetricCode, Label, Unit) "
                  "VALUES (%s, %s, %s)")
    for metric_code, label, unit in SUITE_METRICS:
        cursor.execute("SELECT COUNT(*) FROM Metric WHERE MetricCode = %s", (metric_code,))
        if cursor.fetchone()[0] == 0:
            cursor.execute(add_metric, (metric_code, label, unit))
    cursor.execute(
        "UPDATE Metric SET Label = %s, Unit = %s WHERE MetricCode = 'glucose'",
        ("Glucose reading", "mg/dL")
    )

    add_device = ("INSERT INTO Device (UserID, Type, IssueDate, EndDate) "
                  "VALUES (%s, %s, %s, %s)")
    cursor.execute("SELECT UserID, MIN(DeviceID) FROM Device WHERE Type = 'wrist' GROUP BY UserID")
    wrist_ids = dict(cursor.fetchall())
    cursor.execute("SELECT UserID, MIN(DeviceID) FROM Device WHERE Type = 'head' GROUP BY UserID")
    head_ids = dict(cursor.fetchall())
    clinician_ids = {}
    for user in users.values():
        user_id = user["user_id"]
        clinician_ids[user_id] = user["clinician_id"]
        if user_id not in wrist_ids:
            cursor.execute(add_device, (user_id, "wrist", SUITE_START, None))
            wrist_ids[user_id] = cursor.lastrowid
        if user_id not in head_ids:
            cursor.execute(add_device, (user_id, "head", SUITE_START, None))
            head_ids[user_id] = cursor.lastrowid

    add_goal = ("INSERT INTO Goal "
                "(UserID, ClinicianID, AuthorRole, MetricCode, LowerBound, UpperBound, StartsAt, EndsAt) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)")
    cursor.execute("SELECT UserID, MetricCode, GoalID FROM Goal")
    goal_ids = {(user_id, metric_code): goal_id for user_id, metric_code, goal_id in cursor.fetchall()}
    goal_start = datetime.datetime.combine(SUITE_START, datetime.time(0, 0))
    for user_id, clinician_id in sorted(clinician_ids.items()):
        for metric_code, (lower_bound, upper_bound) in SUITE_BOUNDS.items():
            if metric_code in ("heart_rate", "glucose") or (user_id, metric_code) in goal_ids:
                continue
            cursor.execute(add_goal, (
                user_id, clinician_id, "primary", metric_code,
                lower_bound, upper_bound, goal_start, None
            ))
            goal_ids[(user_id, metric_code)] = cursor.lastrowid

    add_reading = ("INSERT INTO Reading "
                   "(DeviceID, UserID, MetricCode, ObservedAt, Value, TimeBasis) "
                   "VALUES (%s, %s, %s, %s, %s, %s)")
    add_alert = ("INSERT INTO Alert "
                 "(ReadingID, GoalID, UserID, MetricCode, RaisedAt, Severity, Status) "
                 "VALUES (%s, %s, %s, %s, %s, %s, %s)")
    reading_count = 0
    alert_count = 0
    hours = {
        "steps": (23, 0),
        "heart_rate": (7, 0),
        "hrv": (7, 5),
        "spo2": (7, 10),
        "active_zone_minutes": (23, 5),
        "rem_sleep": (8, 0),
        "deep_sleep": (8, 0),
        "light_sleep": (8, 0),
        "stress_score": (21, 0),
        "cognitive_load_minutes": (21, 5),
    }
    for user_id in sorted(clinician_ids):
        for day_index in range(SUITE_DAYS):
            day = SUITE_START + datetime.timedelta(days=day_index)
            values = suite_day_values(user_id, day_index)
            for metric_code, value in values.items():
                device_id = wrist_ids[user_id] if metric_code in WRIST_METRICS else head_ids[user_id]
                hour, minute = hours[metric_code]
                observed_at = datetime.datetime.combine(day, datetime.time(hour, minute))
                cursor.execute(add_reading, (
                    device_id, user_id, metric_code, observed_at, value, "daily"
                ))
                reading_count += 1
                lower_bound, upper_bound = SUITE_BOUNDS[metric_code]
                if lower_bound <= value <= upper_bound:
                    continue
                goal_id = goal_ids.get((user_id, metric_code))
                if goal_id is None:
                    continue
                severity = "high" if value > upper_bound else "low"
                cursor.execute(add_alert, (
                    cursor.lastrowid, goal_id, user_id, metric_code,
                    observed_at, severity, "open"
                ))
                alert_count += 1
    return {
        "readings": reading_count,
        "alerts": alert_count,
        "head_devices": len(head_ids),
    }

def insert_reviews(cursor, contacts):
    add_review = ("INSERT INTO Review "
                  "(UserID, ClinicianID, AuthorRole, ContactID, ReviewedAt, Summary) "
                  "VALUES (%s, %s, %s, %s, %s, %s)")
    for contact in contacts:
        reviewed_at = contact["contacted_at"] + datetime.timedelta(hours=1)
        cursor.execute(add_review, (
            contact["user_id"], contact["clinician_id"], "primary",
            contact["contact_id"], reviewed_at,
            "Primary clinician reviewed the out-of-range reading."
        ))


# Connect to db
connection = mysql.connector.connect(user = "root",
                              password = "",
                              host = "127.0.0.1",
                              database = "health_synthea")
cursor = connection.cursor()

try:
    cursor.execute("SELECT COUNT(*) FROM Metric WHERE MetricCode = 'heart_rate'")
    vitals_loaded = cursor.fetchone()[0] > 0
    cursor.execute("SELECT COUNT(*) FROM Metric WHERE MetricCode = 'steps'")
    suite_loaded = cursor.fetchone()[0] > 0
    if vitals_loaded and suite_loaded:
        print("Part B rows are already loaded.")
    else:
        users = load_users(cursor)
        if not users:
            raise RuntimeError("No Synthea users found. Run import_synthea.py first.")
        if not vitals_loaded:
            random.seed(17)
            visits = load_visits(cursor)
            prescriptions = load_prescriptions(cursor)

            with zipfile.ZipFile(ARCHIVE) as archive:
                observations = read_csv(archive, "observations.csv")
                devices = read_csv(archive, "devices.csv")
                allergies = read_csv(archive, "allergies.csv")
                immunizations = read_csv(archive, "immunizations.csv")
                payers = read_csv(archive, "payers.csv")
                transitions = read_csv(archive, "payer_transitions.csv")
                medications = read_csv(archive, "medications.csv")
                encounters = {row["Id"]: row for row in read_csv(archive, "encounters.csv")}

            readings, meter_start = prepare_readings(users, observations, devices)
            prescription_updates = list(prepare_prescriptions(prescriptions, medications, encounters))

            insert_metrics(cursor)
            coordinator_id = insert_coordinator(cursor)
            insert_care_team(cursor, users, coordinator_id)
            update_users(cursor, users, observations)
            device_ids = insert_devices(cursor, readings, meter_start)
            stored_readings = insert_readings(cursor, readings, device_ids)
            goals = insert_goals(cursor, users, stored_readings)
            alerts = insert_alerts(cursor, stored_readings, goals)
            history_count = insert_history(cursor, users, visits, allergies, immunizations)
            plan_ids = insert_plans(cursor, payers)
            enrollments = insert_enrollments(cursor, users, transitions, plan_ids)
            apply_prescription_updates(cursor, prescription_updates, coordinator_id)
            claim_count = insert_claims(cursor, prescription_updates, enrollments, coordinator_id)
            contacts = insert_contacts(cursor, users, alerts)
            insert_reviews(cursor, contacts)

            print("Users updated:", len(users))
            print("Devices:", len(device_ids))
            print("Readings:", len(stored_readings))
            print("Goals:", len(goals))
            print("Alerts:", len(alerts))
            print("History rows:", history_count)
            print("Insurance plans:", len(plan_ids))
            print("Enrollments:", len(enrollments))
            print("Prescriptions updated:", len(prescription_updates))
            print("Claims:", claim_count)
            print("Contacts:", len(contacts))
            print("Reviews:", len(contacts))
        if not suite_loaded:
            suite = insert_derived_suite(cursor, users)
            print("Derived readings:", suite["readings"])
            print("Derived alerts:", suite["alerts"])
            print("Head devices:", suite["head_devices"])
        connection.commit()
except Exception:
    connection.rollback()
    raise
finally:
    cursor.close()
    connection.close()
