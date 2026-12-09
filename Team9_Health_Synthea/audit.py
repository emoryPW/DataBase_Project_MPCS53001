# Python app for Final Project
import json
from collections import defaultdict
from pathlib import Path

import mysql.connector

from import_synthea import read_source

ROOT = Path(__file__).resolve().parent
TARGET = {
    "providers": "Clinician",
    "patients": "User",
    "encounters": "Visit",
    "conditions": "UserHistory",
    "careplans": "TreatmentPlan",
    "medications": "Prescription",
    "procedures": "Procedure",
}

# Read every row returned by a query
def fetch_rows(cursor, query, params = ()):
    cursor.execute(query, params)
    return cursor.fetchall()

# Compare loaded rows with the source files and with the foreign keys
def audit(connection):
    cursor = connection.cursor()
    tables = fetch_rows(
        cursor,
        "SELECT TABLE_NAME, TABLE_TYPE FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE() ORDER BY TABLE_NAME"
    )
    counts = {}
    for name, table_type in tables:
        counts[name] = fetch_rows(cursor, "SELECT COUNT(*) FROM `" + name + "`")[0][0]

    source = read_source()
    coverage = {}
    for key, table in TARGET.items():
        imported = {row[0] for row in fetch_rows(
            cursor, "SELECT SyntheaRow FROM `" + table + "` WHERE SyntheaRow IS NOT NULL"
        )}
        rejected = {row[0] for row in fetch_rows(
            cursor,
            "SELECT SourceRow FROM ImportException WHERE SourceFile = %s",
            (key + ".csv",)
        )}
        expected = set(range(1, len(source[key]) + 1))
        if imported.intersection(rejected) or imported.union(rejected) != expected:
            raise AssertionError(key)
        coverage[key] = {
            "source": len(source[key]),
            "imported": len(imported),
            "excluded": sorted(rejected),
        }

    keys = defaultdict(list)
    usage = fetch_rows(
        cursor,
        "SELECT TABLE_NAME, CONSTRAINT_NAME, COLUMN_NAME, "
        "REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME "
        "FROM information_schema.KEY_COLUMN_USAGE "
        "WHERE TABLE_SCHEMA = DATABASE() AND REFERENCED_TABLE_NAME IS NOT NULL "
        "ORDER BY TABLE_NAME, CONSTRAINT_NAME, ORDINAL_POSITION"
    )
    for table, name, column, parent, target in usage:
        keys[(table, name, parent)].append((column, target))

    orphans = {}
    for (table, name, parent), columns in keys.items():
        match = " AND ".join("p.`" + parent_column + "` = c.`" + child_column + "`" for child_column, parent_column in columns)
        present = " AND ".join("c.`" + child_column + "` IS NOT NULL" for child_column, parent_column in columns)
        query = (
            "SELECT COUNT(*) FROM `" + table + "` c "
            "WHERE " + present + " AND NOT EXISTS ("
            "SELECT 1 FROM `" + parent + "` p WHERE " + match + ")"
        )
        orphan_count = fetch_rows(cursor, query)[0][0]
        orphans[table + "." + name + " -> " + parent] = orphan_count
        if orphan_count != 0:
            raise AssertionError(name)

    results = []
    for statement in (ROOT / "06_queries.sql").read_text().split(";"):
        if statement.strip():
            data = fetch_rows(cursor, statement)
            results.append({
                "query": statement.strip().splitlines()[0],
                "columns": cursor.column_names,
                "rows": data,
            })

    report = {
        "database": connection.database,
        "mysql": fetch_rows(cursor, "SELECT VERSION()")[0][0],
        "base_tables": [name for name, table_type in tables if table_type == "BASE TABLE"],
        "counts": counts,
        "csv": coverage,
        "foreign_keys": orphans,
        "queries": results,
    }
    (ROOT / "audit.json").write_text(
        json.dumps(report, indent = 2, default = str, ensure_ascii = False),
        encoding = "utf-8"
    )
    cursor.close()

# Connect to db
if __name__ == "__main__":
    connection = mysql.connector.connect(user = "root",
                                  password = "",
                                  host = "127.0.0.1",
                                  database = "health_synthea")
    audit(connection)
    connection.close()
