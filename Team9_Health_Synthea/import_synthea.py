# Python app for Final Project
# Add Synthea data to database

import csv
import hashlib
import io
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile

import mysql.connector

ARCHIVE = Path(__file__).resolve().parent / "source" / "synthea.zip"
DIGEST = "2d96d9ea4dc099f433e648d6403a8651b5c5362c8d706ac8aeffb98ed33b5426"
COHORT = "Synthea-88f05356"

# Helper to read one UTC timestamp from a Synthea file
def parse_instant(value):
    return datetime.fromisoformat(value).astimezone(timezone.utc).replace(tzinfo=None)

# Helper to read the seven clinical files
def read_source():
    digest = hashlib.sha256(ARCHIVE.read_bytes()).hexdigest()
    if digest != DIGEST:
        raise ValueError("Source ZIP checksum mismatch")

    with ZipFile(ARCHIVE) as archive:
        data = {}
        for name in ("providers", "patients", "encounters", "conditions", "careplans", "medications", "procedures"):
            with archive.open(name + ".csv") as raw:
                text = io.TextIOWrapper(raw, encoding = "utf-8-sig")
                data[name] = list(csv.DictReader(text))
        return data

# Preprocess providers and insert into Clinician
def insert_clinicians(cursor, providers):
    add_clinician = ("INSERT INTO Clinician "
                     "(SyntheaRow, SourceUUID, Name, Role, Specialty) "
                     "VALUES (%s, %s, %s, %s, %s)")

    for row_number, record in enumerate(providers, 1):
        if record["SPECIALITY"] != "GENERAL PRACTICE":
            raise ValueError("This release requires a new provider role mapping")
        cursor.execute(add_clinician, (
            row_number, record["Id"], record["NAME"], "primary", record["SPECIALITY"]
        ))

# Preprocess patients and insert into User
def insert_users(cursor, patients, encounters):
    add_user = ("INSERT INTO `User` "
                "(SyntheaRow, SourceDataset, SourceSubject, Name, Sex, DOB, PrimaryClinicianID, PrimarySince) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)")

    cursor.execute("SELECT SourceUUID, ClinicianID FROM Clinician WHERE SyntheaRow IS NOT NULL")
    clinicians = dict(cursor.fetchall())

    visits_by_patient = defaultdict(list)
    for record in encounters:
        visits_by_patient[record["PATIENT"]].append(record)

    for row_number, record in enumerate(patients, 1):
        groups = defaultdict(list)
        for visit in visits_by_patient[record["Id"]]:
            groups[visit["PROVIDER"]].append(visit["START"])
        # The primary clinician is the provider with the most encounters.
        doctor = min(groups, key = lambda key: (-len(groups[key]), key))
        full_name = record["FIRST"] + " " + record["LAST"]
        cursor.execute(add_user, (
            row_number, COHORT, record["Id"], full_name, record["GENDER"], record["BIRTHDATE"],
            clinicians[doctor], min(groups[doctor])[:10]
        ))

# Preprocess encounters and insert into Visit
def insert_visits(cursor, encounters):
    add_visit = ("INSERT INTO Visit "
                 "(SyntheaRow, SourceUUID, UserID, ClinicianID, StartsAt, EndsAt, Status) "
                 "VALUES (%s, %s, %s, %s, %s, %s, %s)")

    cursor.execute("SELECT SourceUUID, ClinicianID FROM Clinician WHERE SyntheaRow IS NOT NULL")
    clinicians = dict(cursor.fetchall())
    cursor.execute("SELECT SourceSubject, UserID FROM `User` WHERE SyntheaRow IS NOT NULL")
    users = dict(cursor.fetchall())

    for row_number, record in enumerate(encounters, 1):
        cursor.execute(add_visit, (
            row_number, record["Id"], users[record["PATIENT"]], clinicians[record["PROVIDER"]],
            parse_instant(record["START"]), parse_instant(record["STOP"]), "completed"
        ))

# The encounter file is read once and reused while the child tables are loaded.
ENCOUNTERS = {}

# Attach each source row to the patient, visit, and clinician already inserted
def prepare_related(cursor, records):
    cursor.execute("SELECT SourceSubject, UserID FROM `User` WHERE SyntheaRow IS NOT NULL")
    users = dict(cursor.fetchall())
    cursor.execute("SELECT SourceUUID, VisitID FROM Visit WHERE SyntheaRow IS NOT NULL")
    visits = dict(cursor.fetchall())
    cursor.execute("SELECT SourceUUID, ClinicianID FROM Clinician WHERE SyntheaRow IS NOT NULL")
    clinicians = dict(cursor.fetchall())

    prepared = []
    for record in records:
        visit = ENCOUNTERS[record["ENCOUNTER"]]
        if record["PATIENT"] != visit["PATIENT"]:
            raise ValueError("Source patient/encounter mismatch: " + record["ENCOUNTER"])
        prepared.append((
            record,
            users[record["PATIENT"]],
            visits[record["ENCOUNTER"]],
            clinicians[visit["PROVIDER"]]
        ))
    return prepared

# Preprocess conditions and insert into UserHistory
def insert_history(cursor, conditions):
    add_history = ("INSERT INTO UserHistory "
                   "(SyntheaRow, UserID, VisitID, Category, Event, Detail, Status, OnsetDate, EndDate) "
                   "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)")

    for row_number, (record, user_id, visit_id, clinician_id) in enumerate(prepare_related(cursor, conditions), 1):
        status = "ended" if record["STOP"] else "open"
        end_date = record["STOP"] or None
        detail = record["SYSTEM"] + " " + record["CODE"]
        cursor.execute(add_history, (
            row_number, user_id, visit_id, "condition", record["DESCRIPTION"], detail,
            status, record["START"], end_date
        ))

# Preprocess care plans and insert into TreatmentPlan
def insert_plans(cursor, careplans):
    add_plan = ("INSERT INTO TreatmentPlan "
                "(SyntheaRow, SourceUUID, UserID, VisitID, AssignedByClinicianID, Name, Description, StartDate, EndDate, Status) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)")

    for row_number, (record, user_id, visit_id, clinician_id) in enumerate(prepare_related(cursor, careplans), 1):
        status = "ended" if record["STOP"] else "open"
        description = record["REASONDESCRIPTION"] or None
        end_date = record["STOP"] or None
        cursor.execute(add_plan, (
            row_number, record["Id"], user_id, visit_id, clinician_id, record["DESCRIPTION"],
            description, record["START"], end_date, status
        ))

# Preprocess medications and insert into Prescription
def insert_prescriptions(cursor, medications):
    add_prescription = ("INSERT INTO Prescription "
                        "(SyntheaRow, UserID, VisitID, ClinicianID, AuthorRole, DrugName, StartDate, EndDate) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)")
    add_exception = ("INSERT INTO ImportException "
                     "(SourceFile, SourceRow, Reason, RawRecord) "
                     "VALUES (%s, %s, %s, %s)")

    for row_number, (record, user_id, visit_id, clinician_id) in enumerate(prepare_related(cursor, medications), 1):
        if record["STOP"] and record["STOP"][:10] < record["START"][:10]:
            cursor.execute(add_exception, (
                "medications.csv", row_number, "STOP precedes START", json.dumps(record)
            ))
            continue
        end_date = record["STOP"][:10] or None
        cursor.execute(add_prescription, (
            row_number, user_id, visit_id, clinician_id, "primary", record["DESCRIPTION"],
            record["START"][:10], end_date
        ))

# Preprocess procedures and insert into Procedure
def insert_procedures(cursor, procedures):
    add_procedure = ("INSERT INTO `Procedure` "
                     "(SyntheaRow, UserID, VisitID, ClinicianID, Name, Code, PerformedAt) "
                     "VALUES (%s, %s, %s, %s, %s, %s, %s)")

    for row_number, (record, user_id, visit_id, clinician_id) in enumerate(prepare_related(cursor, procedures), 1):
        cursor.execute(add_procedure, (
            row_number, user_id, visit_id, clinician_id, record["DESCRIPTION"],
            record["CODE"], parse_instant(record["START"])
        ))

# Connect to db
if __name__ == "__main__":
    connection = mysql.connector.connect(user = "root",
                                  password = "",
                                  host = "127.0.0.1",
                                  database = "health_synthea")
    cursor = connection.cursor()

    try:
        cursor.execute("SELECT COUNT(*) FROM Clinician WHERE SyntheaRow IS NOT NULL")
        if cursor.fetchone()[0]:
            print("Synthea rows are already loaded.")
        else:
            source = read_source()
            ENCOUNTERS.update({record["Id"]: record for record in source["encounters"]})
            insert_clinicians(cursor, source["providers"])
            insert_users(cursor, source["patients"], source["encounters"])
            insert_visits(cursor, source["encounters"])
            insert_history(cursor, source["conditions"])
            insert_plans(cursor, source["careplans"])
            insert_prescriptions(cursor, source["medications"])
            insert_procedures(cursor, source["procedures"])
            connection.commit()
            print("Committed", sum(len(rows) for rows in source.values()), "CSV records from", len(source), "files.")
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()
