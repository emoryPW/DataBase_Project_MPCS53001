import argparse
import re
import subprocess

parser = argparse.ArgumentParser()
parser.add_argument("database")
parser.add_argument("--mysql", default="mysql")
parser.add_argument("--defaults-file", required=True)
args = parser.parse_args()
command = [args.mysql, "--defaults-file=" + args.defaults_file, "--batch", "--skip-column-names", args.database]

def execute(sql):
    return subprocess.run(command, input = sql, text = True, capture_output = True)

# Check that statement succeeds or fails with the expected SQL error
def check(label, sql, error = None):
    result = execute("START TRANSACTION;\n" + sql + ";\nROLLBACK;")
    # On a SQL error the batch client exits. Closing the session rolls back its transaction.
    if error is None:
        ok = result.returncode == 0
    else:
        ok = result.returncode != 0 and re.search(r"ERROR " + str(error) + r"\b", result.stderr)
    if not ok:
        raise SystemExit(f"FAIL {label}: {result.stdout} {result.stderr}")
    print("PASS", label)

# Check that a query returns one expected value
def scalar(label, sql, expected):
    result = execute(sql)
    if result.returncode or result.stdout.strip() != expected:
        raise SystemExit(f"FAIL {label}: {result.stdout} {result.stderr}")
    print("PASS", label)

scalar("two patients share one insurance plan",
       "SELECT COUNT(DISTINCT UserID) FROM Insurance "
       "WHERE ProviderName='Sample insurer' AND PlanName='Shared demo plan'", "2")
scalar("primary and two additional care-team members",
       "SELECT COUNT(*) FROM Follows WHERE UserID=1", "3")
reading = "INSERT INTO Reading(DeviceID,UserID,MetricCode,ObservedAt,Value,TimeBasis) VALUES "
check("new reading at next timestamp", reading + "(1,1,'pulse','2026-01-02 09:02',78,'UTC')")
check("duplicate reading", reading + "(1,1,'pulse','2026-01-02 09:01',90,'UTC')", 1062)
check("wrong device owner", reading + "(1,2,'pulse','2026-01-10',70,'UTC')", 1452)
check("history must have a patient", "UPDATE UserHistory SET UserID=99999 WHERE HistoryID=1", 1452)
check("goal references metric dictionary", "UPDATE Goal SET MetricCode='unknown' WHERE GoalID=2", 1452)
check("assigned clinician exists", "UPDATE TreatmentPlan SET AssignedByClinicianID=99999 WHERE TreatmentPlanID=1", 1452)
check("prescription requires existing plan", "UPDATE Prescription SET TreatmentPlanID=99999 WHERE PrescriptionID=1", 1452)
check("procedure belongs to patient's plan", "UPDATE `Procedure` SET UserID=2 WHERE ProcedureID=1", 1452)
check("claim references patient's enrollment", "UPDATE Claim SET InsuranceID=2 WHERE ClaimID=1", 1452)
check("claim falls within policy", "UPDATE Claim SET BilledAt='2027-01-01' WHERE ClaimID=1", 1644)
check("coverage edit preserves claim", "UPDATE Insurance SET StartDate='2026-01-04' WHERE InsuranceID=1", 1644)
check("primary clinician role", "UPDATE `User` SET PrimaryClinicianID=2 WHERE UserID=1", 1452)
check("review clinician role", "UPDATE Review SET ClinicianID=3 WHERE ReviewID=1", 1452)
check("billing coordinator role", "UPDATE Claim SET CoordinatorID=2 WHERE ClaimID=1", 1452)
check("review after contact", "UPDATE Review SET ReviewedAt='2025-01-01' WHERE ReviewID=1", 1644)
check("editing contact preserves review", "UPDATE Contact SET ContactedAt='2027-01-01' WHERE ContactID=1", 1644)
check("alert matches patient", "UPDATE Alert SET ReadingID=3 WHERE AlertID=1", 1452)
check("in-range value cannot raise alert", "UPDATE Alert SET ReadingID=1 WHERE AlertID=1", 1644)
check("reading used by alert is stable", "UPDATE Reading SET Value=80 WHERE ReadingID=2", 1644)
check("goal used by alert is stable", "UPDATE Goal SET UpperBound=200 WHERE GoalID=1", 1644)
check("nonnegative bill", "UPDATE Claim SET BilledAmount=-1 WHERE ClaimID=1", 3819)
goal = "INSERT INTO Goal(UserID,ClinicianID,AuthorRole,MetricCode,LowerBound,UpperBound,StartsAt,EndsAt) VALUES "
check("overlapping goal periods", goal + "(1,1,'primary','pulse',50,100,'2026-01-31',NULL)", 1644)
check("touching goal periods allowed", goal + "(1,1,'primary','pulse',50,100,'2026-02-01',NULL)")
insurance = "INSERT INTO Insurance(UserID,ProviderName,PlanName,MemberNumber,StartDate,EndDate) VALUES "
check("last insured date is inclusive", insurance + "(1,'Sample insurer','Shared demo plan','A-001','2026-12-31',NULL)", 1644)
check("following insured day is available", insurance + "(1,'Sample insurer','Shared demo plan','A-001','2027-01-01',NULL)")
check("immutable device owner", "UPDATE Device SET UserID=2 WHERE DeviceID=1", 1644)
check("duplicate review of same contact", "INSERT INTO Review(UserID,ClinicianID,ContactID,ReviewedAt,Summary) VALUES(1,1,1,'2026-02-01','demo')", 1062)
