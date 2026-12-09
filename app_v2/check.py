"""Read-only check of the six queries on this database.

Usage (from the repo root):
    app_v2/.venv/bin/python app_v2/check.py [--database NAME]

Uses the same settings as the app (app_v2/db.ini, TEAM9_DB_* environment variables) and the same
strict loader for Team9_Health_Synthea/06_queries.sql. Section A (valid on any data) runs the original
statements, the app's parameterised statements with the file's own defaults and the app's JSON API
(in-process) and requires identical rows. Section B compares with audit.json, which describes the old
snapshot, so it is skipped on a database built with load_data.py. Never writes to the database.
"""
import argparse
import contextlib
import io
import json
import re
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR))

from caretrack import questions, web
from caretrack.config import ConfigError, load_settings
from caretrack.db import FriendlyDbError, run_select
from caretrack.queries import SqlFileError, load_queries

AUDIT_FILE = APP_DIR.parent / "Team9_Health_Synthea" / "audit.json"
LABEL_RE = re.compile(r"^--\s*Q(\d+)\s*:")
PORT = 8600


def norm(rows):
    """Normalise like audit.py's json default=str, so rows compare as lists of values."""
    return [[v if isinstance(v, (int, float, str, type(None))) else str(v) for v in row] for row in rows]


def as_text(rows):
    """Rows as lists of strings, so Decimal vs str (audit.json, the JSON API) compare by value."""
    return [[str(v) for v in row] for row in norm(rows)]


def report(label, same, expected=None, got=None):
    print(f"  {'PASS' if same else 'FAIL'}  {label}")
    if not same and expected is not None:
        print(f"        expected {expected[:3]}")
        print(f"        got      {got[:3]}")
    return same


def compare(label, columns, rows, expected):
    same = list(columns) == expected["columns"] and as_text(rows) == as_text(expected["rows"])
    return report(label, same, expected["rows"], norm(rows))


def api_query(app, qid, params):
    """POST /api/query in-process. Returns the parsed JSON body."""
    body = json.dumps({"qid": qid, "params": params}).encode("utf-8")
    environ = {"REQUEST_METHOD": "POST", "PATH_INFO": "/api/query", "HTTP_HOST": f"127.0.0.1:{PORT}",
               "CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(body)),
               "wsgi.input": io.BytesIO(body), "wsgi.errors": sys.stderr}
    with contextlib.redirect_stderr(io.StringIO()):
        chunks = app(environ, lambda *args: None)
    return json.loads(b"".join(chunks).decode("utf-8"))


def is_step3b_build(settings):
    """Detect a load_data.py build exactly as load_data.py does: Metric has heart_rate or steps."""
    rows = run_select(settings, "SELECT COUNT(*) FROM Metric WHERE MetricCode IN ('heart_rate', 'steps')").rows
    return rows[0][0] > 0


def print_summary(settings):
    print("\nData in this database (read-only):")
    metrics = run_select(settings, "SELECT m.MetricCode, COUNT(r.ReadingID) FROM Metric m "
                                   "LEFT JOIN Reading r ON r.MetricCode = m.MetricCode "
                                   "GROUP BY m.MetricCode ORDER BY m.MetricCode").rows
    counts = {name: run_select(settings, f"SELECT COUNT(*) FROM {name}").rows[0][0]
              for name in ("Alert", "Goal")}
    print(f"  metrics: {len(metrics)}; alerts: {counts['Alert']}; goals: {counts['Goal']}")
    print("  readings per metric: " + ", ".join(f"{code}={n}" for code, n in metrics))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--database", help="database name (overrides db.ini / TEAM9_DB_NAME)")
    args = ap.parse_args()
    try:
        settings = load_settings(args.database)
    except ConfigError as err:
        print(f"CONFIG ERROR: {err}")
        return 1
    try:
        catalog = load_queries()
    except SqlFileError as err:
        print(f"SQL FILE ERROR: {err}")
        return 1
    try:
        audit_list = json.loads(AUDIT_FILE.read_text(encoding="utf-8"))["queries"]
    except (OSError, ValueError, KeyError) as err:
        print(f"AUDIT FILE ERROR: cannot read {AUDIT_FILE}: {err.__class__.__name__}")
        return 1
    audit = {f"Q{LABEL_RE.match(entry['query']).group(1)}": entry for entry in audit_list}

    fidelity_ok = audit_ok = True
    try:
        info = run_select(settings, "SELECT VERSION(), @@lower_case_table_names, DATABASE()").rows[0]
        print(f"Connected: {settings.describe()}")
        print(f"MySQL {info[0]} · database {info[2]} · lower_case_table_names={info[1]}")
        if info[1] == 0:
            print("WARNING: lower_case_table_names=0; the snapshot's lowercase table names may not match.")
        step3b = is_step3b_build(settings)
        print_summary(settings)
        print("This database " + ("holds Step 3B load_data.py rows." if step3b else "looks like the old snapshot."))

        defaults = {"cutoff_date": questions.default_cutoff(catalog).isoformat(),
                    "alert_id": catalog["Q6"].defaults["alert_id"]}
        original, bound = {}, {}
        for qid, loaded in catalog.items():
            original[qid] = run_select(settings, loaded.original_sql)
            bound[qid] = run_select(settings, loaded.sql, questions.build_params(qid, defaults, catalog))
        app = web.make_app(PORT, args.database, catalog)
        api = {qid: api_query(app, qid, defaults) for qid in catalog}

        print("\nA. Fidelity on this database: original 06_queries.sql vs the app's bound SQL vs the API rows")
        for qid in catalog:
            doc = api[qid]
            if not doc.get("ok"):
                fidelity_ok &= report(f"{qid} (API error: {doc.get('error', {}).get('title')})", False)
                continue
            columns = [c["name"] for c in doc["table"]["columns"]]
            same = (original[qid].columns == bound[qid].columns == columns
                    and as_text(original[qid].rows) == as_text(bound[qid].rows) == as_text(doc["rows"]))
            fidelity_ok &= report(f"{qid}: {len(original[qid].rows)} row(s), identical in all three", same,
                                  as_text(original[qid].rows), as_text(bound[qid].rows))

        print("\nB. Old snapshot (audit.json)")
        if step3b:
            print("  SKIPPED: this database contains Step 3B load_data.py rows; audit.json describes the old snapshot")
        else:
            for qid in catalog:
                audit_ok &= compare(f"{qid} (06_queries.sql)", original[qid].columns, original[qid].rows, audit[qid])
                audit_ok &= compare(f"{qid} (app, defaults)", bound[qid].columns, bound[qid].rows, audit[qid])
                doc = api[qid]
                if not doc.get("ok"):
                    audit_ok &= report(f"{qid} (API rows): the API call failed", False)
                    continue
                audit_ok &= compare(f"{qid} (API rows)", [c["name"] for c in doc["table"]["columns"]],
                                    doc["rows"], audit[qid])
            if not audit_ok:
                print("  NOTE: a Q4 difference is expected if readings were added after the initial snapshot.")
    except FriendlyDbError as err:
        print(f"\nDATABASE ERROR: {err.title}")
        for h in err.hints:
            print(f"  - {h}")
        return 1

    print("\nSUMMARY: A " + ("PASS" if fidelity_ok else "FAIL") + "; B "
          + ("SKIPPED" if step3b else "PASS" if audit_ok else "FAIL"))
    return 0 if fidelity_ok and audit_ok else 1


if __name__ == "__main__":
    sys.exit(main())
