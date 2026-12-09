# CareTrack v2 (Team 9, Step 3C)

A small local web page over the Team 9 MySQL database (patient remote monitoring, clinical care, insurance claims).

- View "Explore data": six plain-English questions, each backed by one of the team queries in `Team9_Health_Synthea/06_queries.sql`. Pick a question, click **Run query**, read the answer, the figure, the table and the exact SQL.
- View "Add a reading": a form that inserts one new row into the `Reading` table, with live checks before you save.
- Every result is tagged **Synthea import** (Q1-Q3), **Project demo data** (Q5, which filters on the demo cohort) or **All data sources** (Q4 and Q6, whose SQL has no dataset filter, so they cover whatever your database holds, see section 5a).
- One runtime dependency (`mysql-connector-python`), no Streamlit, no CDN. The page works offline and listens on `127.0.0.1` only.
- Every Run query click opens a new MySQL connection and runs the SQL again. There is no caching, and users cannot type SQL.

All commands below are run in zsh from the repository root: open Terminal in the folder that contains `app_v2/` and `Team9_Health_Synthea/`. Code blocks contain no comments, so you can paste them one line at a time. `app/` (the Streamlit version) stays untouched as the fallback.

## 1. What changed vs app/

| | `app/` (Streamlit) | `app_v2/` |
|---|---|---|
| Runtime | Streamlit, pandas, Altair (venv about 454 MB) | `mysql-connector-python` only (venv about 74 MB including its bundled client library, `pip list` shows 2 packages) |
| Start-up | not measured | starts in well under a second (about 0.1 s on the owner's Mac) |
| Address | all interfaces | `127.0.0.1` only |
| Port | 8501, silently moves if busy | 8600, exits with a clear message if busy (`--port N` to change) |
| SQL | copied into the app | read from `Team9_Health_Synthea/06_queries.sql` at start-up and checked strictly (see section 12) |
| Writing view | did not show the database | always shows `Readings are saved to <database> on <host>:<port>.` |
| Input checks | date widget could silently store another date | the server validates the exact text you typed; nothing is substituted |
| Results | cleared by any click | kept until you run again, and marked "Data changed since this result" after a save (only questions that read the Reading table) |
| Phone width | sidebar overlay trapped clicks | no sidebar, one column at 390 px |

## 2. Prerequisites (macOS)

Homebrew MySQL must be running:

```
brew services list
```

If `mysql` is not started:

```
brew services start mysql
```

Python 3.10 or newer is required:

```
/opt/homebrew/bin/python3.12 --version
```

If that path does not exist, run `brew install python@3.12`.

## 3. Setup

```
/opt/homebrew/bin/python3.12 -m venv app_v2/.venv
app_v2/.venv/bin/python -m pip install -r app_v2/requirements.txt
cp -n app_v2/db.example.ini app_v2/db.ini
chmod 600 app_v2/db.ini
open -e app_v2/db.ini
```

Every Python command below uses `app_v2/.venv/bin/python` explicitly, so it works in any new terminal. Keys in `app_v2/db.ini` (same format and names as `app/db.ini`):

| Key | Meaning |
|---|---|
| `host` | Use `127.0.0.1`, not `localhost` (the mysql CLI ignores the port for `localhost`). |
| `port` | Your MySQL port. Homebrew default is `3306`. |
| `user` | MySQL user. Homebrew default is `root`. |
| `password` | Leave blank for a Homebrew root without a password. |
| `database` (group `[team9_app]`) | Name of the Team 9 database, see sections 4 and 5. Set it to the same name as in `app/db.ini` if you want the same database. |

In `db.ini`, write values without inline comments. If your password contains `#`, `\` or quotes, leave `password` blank in the file and set `TEAM9_DB_PASSWORD` instead.

`app_v2/db.ini` is git-ignored, so your password is never committed. The app re-reads it on every request, so edits to the connection settings need no restart. Settings are layered: built-in defaults, then `app_v2/db.ini` (or the file named by `TEAM9_DB_CONFIG`), then the environment variables `TEAM9_DB_HOST`, `TEAM9_DB_PORT`, `TEAM9_DB_USER`, `TEAM9_DB_PASSWORD`, `TEAM9_DB_NAME`, then `--database NAME`. The Windows values in `Team9_Health_Synthea/README.md` (port 33539, database `health_synthea_4e56caca`, `C:` paths) belong to a teammate's machine. Do not copy them.

## 4. Check the server and look for an existing project database

```
mysql --defaults-file=app_v2/db.ini -e "SELECT VERSION(), @@port, @@lower_case_table_names; SHOW DATABASES"
```

If a Team 9 database already exists (tables such as `reading`, `user`, `visit`), put its name in `app_v2/db.ini` and skip section 5. Never restore over it.

## 5. Restore the snapshot into a NEW empty database (only if needed)

```
mysql --defaults-file=app_v2/db.ini -e "CREATE DATABASE team9_health" && gzip -dc Team9_Health_Synthea/health_synthea.sql.gz | mysql --defaults-file=app_v2/db.ini team9_health
```

Then make sure `database = team9_health` is set in `app_v2/db.ini`. `team9_health` is only an example: any new name works, as long as you use the same name in both commands and in `db.ini` (or with `--database`).

- `CREATE DATABASE` is deliberately plain (no `IF NOT EXISTS`). If the name exists, it fails with `ERROR 1007` and, because of `&&`, the import does not start: pick another name and use it in both commands and in `db.ini` or with `--database`. Never DROP anything.
- The dump contains no `DROP TABLE`, `CREATE DATABASE` or `USE`, so it only fills the database you name. It takes about 5 seconds.
- The snapshot was dumped on Windows, so table names are lowercase while the queries use `User`, `Visit` and so on. This needs `lower_case_table_names` = 1 or 2 (macOS default is 2, shown in section 4). If your server reports `lower_case_table_names` = 0, restore on a server with 1 or 2, or rebuild the database from the scripts as described in `Team9_Health_Synthea/README.md` (the SQL files `01` to `05` plus `import_synthea.py`).
- Do not run `Team9_Health_Synthea/audit.py` to check anything: it rewrites the team's `audit.json`. Use `app_v2/check.py` instead.

## 5a. Which data your database holds

Two states exist, and the app works on both. It never hard-codes counts: every query runs again on every click.

| | Old snapshot (`health_synthea.sql.gz`) | Step 3B build (`load_data.py` run after `import_synthea.py`) |
|---|---|---|
| Metrics | 2 (`pulse`, `sleep_duration`) | 16 (adds `heart_rate`, `glucose`, `systolic_bp`, `diastolic_bp`, `respiratory_rate` and the 28-day wearable suite `steps`, `hrv`, `spo2`, `active_zone_minutes`, `rem_sleep`, `deep_sleep`, `light_sleep`, `stress_score`, `cognitive_load_minutes`) |
| Readings | 500,004 | 538,816 |
| Alerts | 1 | 2,955 |
| Goals | 2 | 1,514 |
| Devices | 2 | 282 |
| Alerts with a prescription or claim | 1 (Alert 1) | 1 (Alert 1; the other alerts have none) |
| Q4 | one row (`pulse`) | 15 rows, one per metric |

The snapshot file, `audit.json` and `verification.txt` in `Team9_Health_Synthea/` were not regenerated after Step 3B, so a database restored from the snapshot is always the old state. The class database `team9_health` is the old snapshot.

To tell which one you have, run the read-only check (section 6). Its "Data in this database" lines show the number of metrics, the readings per metric, the alerts and the goals, and the last line before section A says either "looks like the old snapshot" or "holds Step 3B load_data.py rows". The test is the one `load_data.py` uses: the `Metric` table has `heart_rate` or `steps`.

## 5b. Load the team's Step 3B data (optional)

Use a new, separate database. `CREATE DATABASE` is plain, so it fails if `health_synthea` already exists; do not drop it, pick a different plan instead. The team scripts `import_synthea.py`, `load_data.py` and `audit.py` are hard-wired to `root@127.0.0.1`, an empty password and the database `health_synthea`, so this works only with a local MySQL root user that has no password and a database with exactly that name. The Python scripts need `mysql-connector-python`, which the app's venv has (section 3).

```
mysql -uroot -h127.0.0.1 -e "CREATE DATABASE health_synthea"
```

```
for f in 01_schema.sql 02_integrity.sql 03_sample.sql 04_volume_demo.sql 05_exceptions.sql; do mysql -uroot -h127.0.0.1 health_synthea < Team9_Health_Synthea/$f; done
```

```
cd Team9_Health_Synthea && ../app_v2/.venv/bin/python import_synthea.py && ../app_v2/.venv/bin/python load_data.py; cd ..
```

Then start the app on it:

```
app_v2/.venv/bin/python app_v2/server.py --database health_synthea
```

- `load_data.py` is safe to run again (it prints "Part B rows are already loaded."), but never run either loader against the class database or any database that already holds data you care about.
- Never run `Team9_Health_Synthea/audit.py`: it rewrites `audit.json`.
- `Team9_Health_Synthea/README.md` still shows the old arguments for `import_synthea.py` (a database name and `--defaults-file`); the script now takes none, as in the command above.
- The load takes about 15 seconds. It adds data to `health_synthea` only; `app_v2/db.ini` is not changed.

## 6. Verify (read-only)

```
app_v2/.venv/bin/python app_v2/check.py
```

It prints a short data summary (database, number of metrics, readings per metric, alerts, goals) and then two sections:

- **A. Fidelity on this database.** For each question, the original statement from `06_queries.sql`, the app's bound statement with the file's own default inputs and the app's JSON API (in-process) must return identical rows. This is valid on any data.
- **B. Old snapshot (audit.json).** Compares all three with `audit.json`, but only when the database is the old snapshot. On a Step 3B build it prints `SKIPPED: this database contains Step 3B load_data.py rows; audit.json describes the old snapshot`.

Output on a freshly restored old snapshot (a database called `<your database>`):

```
Connected: root@127.0.0.1:3306 / <your database> (password: not set)
MySQL 26.10.0 · database <your database> · lower_case_table_names=2

Data in this database (read-only):
  metrics: 2; alerts: 1; goals: 2
  readings per metric: pulse=500003, sleep_duration=1
This database looks like the old snapshot.

A. Fidelity on this database: original 06_queries.sql vs the app's bound SQL vs the API rows
  PASS  Q1: 1 row(s), identical in all three
  ...
  PASS  Q6: 1 row(s), identical in all three

B. Old snapshot (audit.json)
  PASS  Q1 (06_queries.sql)
  ...
  PASS  Q6 (API rows)

SUMMARY: A PASS; B PASS
```

On a Step 3B build the summary reads `metrics: 16; alerts: 2955; goals: 1514`, Q4 has 15 rows, section B is skipped and the last line is `SUMMARY: A PASS; B SKIPPED`. The exit code is 0 only if A passes and B passes or is skipped. After you add readings through the app, Q4 legitimately differs from `audit.json` on the old snapshot; section B then fails with a note. Use `--database NAME` to check another database. A missing or unreadable `06_queries.sql` also exits 1 with the file's absolute path.

## 7. Start the app

```
app_v2/.venv/bin/python app_v2/server.py
```

It prints where it is running and which database it will use (never the password), and opens your browser. Example with `--database <your database> --no-browser` (`<repo>` stands for the full path of this folder):

```
CareTrack v2 is running at http://127.0.0.1:8600/
Live data: <your database> on 127.0.0.1:3306 (user root, password not set)
Settings from: built-in defaults; config file <repo>/app_v2/db.ini; command-line --database
Team SQL: <repo>/Team9_Health_Synthea/06_queries.sql (Q1-Q6 loaded)
Press Ctrl+C to stop.
```

Options: `--port N` (default 8600), `--database NAME` (wins over `db.ini` and `TEAM9_DB_NAME`), `--no-browser`. Stop the app with Ctrl+C.

- If the port is busy, the app exits with code 2 and one line: `Port 8600 on 127.0.0.1 is already in use. Stop the program using it, or start on another port: app_v2/.venv/bin/python app_v2/server.py --port 8601`. It never hops to another port by itself.
- If no database name is configured, it exits with code 1 and tells you to copy `app_v2/db.example.ini` to `app_v2/db.ini` and set `database`.
- Restart the app after editing `Team9_Health_Synthea/06_queries.sql`: the SQL is read once at start-up.

## 8. Using the app

**Look.** The page is white with navy text. Only readings from devices are drawn on pink "strip paper" (like a bedside monitor printout): the question 4 bar, the goal check and the trace after a save. Red appears only when a value is out of range or something failed, always with a word. The font is Atkinson Hyperlegible, bundled in `app_v2/static/fonts/` (SIL Open Font License, text in `OFL.txt`), so it works offline.

**Explore data.** The header shows `Live data: <database> on <host>:<port>`. Choose a question on the left and click **Run query**. You see a receipt ("Fetched N rows live from MySQL at HH:MM:SS UTC in X ms."), one answer sentence computed from the rows, a figure, the scope of the question, the table "Rows returned by MySQL", and the exact SQL with its bound values under **SQL sent to MySQL** (also when there are no rows). Results stay on screen when you switch tabs, questions or run **Test connection**.

- Q1: patients, visits and the visit date span. Q2: the 10 most prescribed medications as ranked bars. Q3: the 10 busiest visits as ranked bars of procedures, with prescriptions and conditions beside each bar.
- Q4: one bar per metric, in range (slate) and out of range (red), with the counts written on it, and the table lists every metric. The SQL has no dataset filter, so it counts every reading that falls inside a goal period: on the old snapshot that is one metric (`pulse`), on a Step 3B build 15 metrics. With one metric the sentence is "2 of 3 pulse readings were out of range."; with several it is one summary, "<out> of <total> goal-covered readings across <n> metrics were out of range; <metric> has the most (<k>)." Includes readings you add.
- Q5: demo patients with no clinician review in the review window before a follow-up date. The default date and the window length come from `06_queries.sql` (2026-01-10 and 30 days in the current file). The window is spelled out ("Reviews counted: 2025-12-11 up to, not including, 2026-01-10") and both of its ends follow the date you choose. Type a date as `YYYY-MM-DD`; changing it marks the old result "The date changed since this result — run again."
- Q6: pick an alert from the dropdown (loaded from MySQL, grouped: alerts with a prescription or claim first, then the rest by metric, each group by AlertID; the number in the file's `a.AlertID = <number>` is preselected). The result is a card with the billed amount and claim status, then the chain Alert, Treatment plan, Prescription, Claim, Insurance. A missing link is a dashed box with a plain note, and an alert with no follow-up shows dashes in the table because of the LEFT JOINs. Alert 1 gives 45.00, status submitted.
- After you save a reading, the results of questions that read the `Reading` table (question 4 on the team's file) get the note "Data changed since this result — run again." with a **Run again** button. The other results do not, because a new reading cannot change them. Changing the database marks every stored result "The database changed to <name> since this result — run again."; changing only the host or port says "The connection changed to <name> on <host>:<port> since this result — run again."

**Add a reading.** The page always says `Readings are saved to <database> on <host>:<port>.` The two buttons at the top only fill the form (they never save): **Fill in the demo example** (Device 2, Pulse, 120, 2026-01-05, the first free minute from 08:30) and **Fill in a duplicate example** (Device 1, Pulse, 110, 2026-01-02 09:01). If the data they need is missing in your database, the page says so.

- Fields: Device (owner and issue/end dates shown under the list), Metric (unit shown), Value, Observation date `YYYY-MM-DD` (UTC) and Observation time `HH:MM` (UTC, 24-hour). The UserID is taken from the device in MySQL.
- Value: a plain number, not negative, at most 4 decimals, at most 9999999999.9999. No exponent, NaN or infinity.
- Dates: from 2000-01-01 00:00 to 5 minutes from now (UTC). Time zone offsets such as `+08:00` or `Z` are rejected. Anything else gets a specific message next to the field, and nothing is saved.
- Live checks (read-only, before you save): a duplicate warning naming the existing ReadingID and value; the goal that applies and whether question 4 will count the value as in or out of range, drawn as a gauge; a warning when the date is outside the device's issue/end dates (a warning only, the database allows it).
- The sentence next to **Save reading** always shows what will be sent, for example `Saving will store: 120 bpm Pulse for Device 2 at 2026-01-05 08:30 UTC.`
- Save runs one parameterized INSERT in one transaction and rolls back on any error. After a save you see `Saved! New ReadingID N.`, the stored row re-read from MySQL, a small pulse trace, and **See it in question 4**.
- Clicking Save again with identical inputs shows `Already saved as ReadingID N. Nothing new was added.`
- Duplicate (same device, metric and timestamp): the page warns beforehand, and Save says `Not saved: ...` with nothing written. No ReadingID is used up by a rejected duplicate.
- A reading only saves the measurement. It does not create an Alert or a Claim.

**Test connection** (top right) shows the MySQL version, the database, `lower_case_table_names` and whether the expected tables exist. If MySQL cannot be reached, a red box with the fix steps and **Try again** appears on both views as soon as the page opens; the connection panel says "The red box on this page says how to fix it." If the CareTrack server itself stops, the red box reads "Can't reach the CareTrack server. Is it still running in the terminal?" and the header keeps the last known `Live data` line. A failed Run query adds a line below the question form ("Could not run this question: <reason>. See the red box at the top of the page."; the last sentence appears only when the red box is shown). Save is disabled with a visible reason until the devices and metrics load. While you type in a field, a new error waits until you leave the field or click Save, and the sentence next to Save reads "Not ready to save yet."; once a field shows an error, that error follows your typing and the sentence reads "Not ready to save: fix the field marked in red."

## 9. Two-minute demo

Do this on a freshly restored database (section 5, with a new name) or a freshly built Step 3B database (section 5b), started with `--database <your database>`. Steps 3, 4, 6 and 7 work on both; the numbers below are exact for a fresh database and were checked in a real browser. Steps 2 and 5 differ in one sentence, marked "old snapshot" and "Step 3B".

1. (0:00) The header reads `Live data: <your database> on 127.0.0.1:3306`, with the name you chose.
2. (0:15) Click question 4, "Readings inside vs outside goal", then **Run query**. Old snapshot: the answer reads "2 of 3 pulse readings were out of range." and the table has one row, `pulse 1 2`. Step 3B: the answer reads "2,956 of 38,815 goal-covered readings across 15 metrics were out of range; diastolic_bp has the most (651)." with 15 bars and rows; the `pulse` row is `pulse 1 2`. Open **SQL sent to MySQL**.
3. (0:40) Click the **Add a reading** tab. It says `Readings are saved to <your database> on 127.0.0.1:3306.` Click **Fill in the demo example**. The form shows Device 2 (Demo B), Pulse, 120, 2026-01-05, 08:30. The goal check reads "Demo B has a Pulse goal of 50–100 bpm at that time (Goal 2). 120 is outside the range, so question 4 will count it as out of range." The gauge marker is red with "120 bpm, outside goal". The sentence next to Save reads "Saving will store: 120 bpm Pulse for Device 2 at 2026-01-05 08:30 UTC."
4. (1:00) Click **Save reading**. It says "Saved! New ReadingID N." (old snapshot: 524288; Step 3B: 563097) and shows the stored row: DeviceID 2, UserID 2, MetricCode pulse, ObservedAt 2026-01-05 08:30:00, Value 120.0000, TimeBasis UTC.
5. (1:15) Click **See it in question 4**. It switches to Explore, runs question 4 and the `pulse` row becomes `pulse 1 3`. Old snapshot: "3 of 4 pulse readings were out of range." Step 3B: the sentence becomes "2,957 of 38,816 goal-covered readings across 15 metrics were out of range; diastolic_bp has the most (651)." and the pulse bar shows 1 in range and 3 out of range.
6. (1:35) Click the **Add a reading** tab, then **Fill in a duplicate example**. The form shows Device 1, Pulse, 110, 2026-01-02, 09:01, and the warning "Device 1 already has a Pulse reading at 2026-01-02 09:01 UTC (ReadingID 2, value 110). Saving will be rejected. Choose a different time."
7. Click **Save reading**. It says "Not saved: Device 1 already has a Pulse reading at 2026-01-02 09:01 UTC (ReadingID 2, value 110). Each device can record a metric only once per timestamp. Choose a different time." Nothing is written.
8. Optional: question 6. Old snapshot: **Run query** shows 45.00 and "Claim status: submitted". Step 3B: the picker lists "Alerts with treatment or billing" first (Alert 1), then alerts by metric; pick Alert 2 (no prescription) to see a single row with dashes and the sentence "Alert 2 has no follow-up yet: no prescription or claim is linked."

**Step 3B alternative (a real `load_data.py` goal), done instead of steps 3-5.** The numbers below assume no other reading was saved first; after the pulse demo every total is one higher. On a fresh Step 3B build, Device 3 belongs to patient `40d21d8c-1b90-731e-ff08-b28e2da96950` (user 3), whose Steps goal is 5,000 to 15,000 from 2026-11-10 with no end. Run question 4: the `steps` row is `steps 2906 230`. In **Add a reading** choose Device 3, Metric Steps, Value 20000, date 2026-12-01, time 12:00 and click **Save reading** (the checks say 20000 is outside the range, and no reading exists at that minute). Run question 4 again: the `steps` row is `steps 2906 231`, and the sentence becomes "2,957 of 38,816 goal-covered readings across 15 metrics were out of range; diastolic_bp has the most (651)." (it was 2,956 of 38,815).

Rehearsal notes: every rehearsal inserts a row, so rehearse on a separate database, never on the class database. For example, restore a database called `team9_health_rehearsal` (section 5) and start the app on it:

```
app_v2/.venv/bin/python app_v2/server.py --database team9_health_rehearsal
```

On the same database, the next demo fill moves to 08:31 and the new ReadingID is higher than the one above. Backup values for a manual entry: Device 1, Pulse, 130, 2026-01-15, 10:00.

## 10. Troubleshooting

| Symptom | Fix |
|---|---|
| Red box "Can't reach MySQL at host:port" | Run `brew services list`; start MySQL. Check `host` and `port` in `app_v2/db.ini` against section 4's `@@port`. Then click **Try again**. |
| Red box "MySQL rejected user ..." | Check `user` and `password` in `app_v2/db.ini` (blank for Homebrew root without password). |
| Red box "Database 'x' does not exist" | Fix `database` in `app_v2/db.ini`, or restore it (section 5). Names are listed by `SHOW DATABASES`. |
| "does not contain the Team 9 tables" or `Table ... doesn't exist` | Wrong database, or `lower_case_table_names = 0`: see the remedy in section 5 (restore on a server with 1 or 2, or rebuild from the scripts). |
| "No database name is configured." at start-up | Copy `app_v2/db.example.ini` to `app_v2/db.ini` and set `database`, or start with `--database NAME`. |
| "Port 8600 on 127.0.0.1 is already in use" | Stop the other program, or start with `--port 8601`. |
| Start-up error naming `06_queries.sql` | The team file changed shape (a missing or duplicate `-- Qn:` header, or a changed literal in Q5 or Q6). The message names the problem. Restore the file and restart. |
| Date or time message next to the field | Use `YYYY-MM-DD` and 24-hour `HH:MM` (UTC), no offsets. The date must be between 2000-01-01 and now. |
| `ModuleNotFoundError` | A different Python was used. Run the command with `app_v2/.venv/bin/python` from the repo root. |
| `ERROR 1007` database exists | Pick a new database name (section 5). |
| The page shows a red box but MySQL is running | Click **Test connection** for the exact reason. |

## 11. Tests

Offline (no database needed; live tests are skipped):

```
PYTHONDONTWRITEBYTECODE=1 app_v2/.venv/bin/python -m unittest discover -s app_v2/tests -v
```

Live tests insert rows. They only run when you opt in with a disposable database whose name starts with `team9_app_selftest_` (and is not `team9_app_selftest_main`) and `TEAM9_TEST_ALLOW_WRITES=1`. They ignore `app_v2/db.ini` and use `root@127.0.0.1:3306` with a blank password unless `TEAM9_DB_HOST`, `TEAM9_DB_PORT`, `TEAM9_DB_USER` or `TEAM9_DB_PASSWORD` are set. Create the database as in section 5 (with that name). The tests pass on a fresh old-snapshot restore and on a Step 3B build; a Step 3B build under a test name needs patched copies of the team scripts (they hard-code `health_synthea`), so the simplest route is the old snapshot. Then:

```
TEAM9_TEST_DB=team9_app_selftest_mine TEAM9_TEST_ALLOW_WRITES=1 PYTHONDONTWRITEBYTECODE=1 app_v2/.venv/bin/python -m unittest discover -s app_v2/tests -v
```

## 12. File map

| Path | Purpose |
|---|---|
| `app_v2/server.py` | Entry point: options, banner, start-up checks |
| `app_v2/check.py` | Read-only check: fidelity of the app's SQL on any data, and a comparison with `audit.json` on the old snapshot |
| `app_v2/caretrack/serving.py` | Threaded loopback server, port probe, timeouts |
| `app_v2/caretrack/web.py` | JSON API, security headers, static whitelist |
| `app_v2/caretrack/queries.py` | Strict loader for `Team9_Health_Synthea/06_queries.sql` (by `-- Q1:` to `-- Q6:` headers; the three Q5 dates and the number in Q6's `a.AlertID = <number>` become named parameters and the file's values are the defaults) |
| `app_v2/caretrack/questions.py` | The six questions, text and parameter checks |
| `app_v2/caretrack/answers.py` | Answer sentences and figure data |
| `app_v2/caretrack/readings.py` | Device, metric and goal lookups, live checks, duplicate rules, insert |
| `app_v2/caretrack/validation.py` | Value, date and time parsing |
| `app_v2/caretrack/gauge.py` | Goal gauge geometry |
| `app_v2/caretrack/display.py` | Rows to readable tables |
| `app_v2/caretrack/config.py` | Settings from ini file, environment and `--database` |
| `app_v2/caretrack/db.py` | Connections, read-only SELECT helper, friendly errors, schema check |
| `app_v2/static/index.html`, `app.css`, `app.js` | The page (drawn with DOM APIs only) |
| `app_v2/static/fonts/` | Bundled Atkinson Hyperlegible fonts and `OFL.txt` |
| `app_v2/tests/` | Offline and opt-in live tests |
| `app_v2/db.example.ini` | Config template (copy to the git-ignored `app_v2/db.ini`) |
| `app_v2/requirements.txt` | The one pinned dependency |

## 13. Security notes

- The server binds `127.0.0.1` only and accepts only `Host: 127.0.0.1:<port>` or `localhost:<port>` (DNS-rebinding guard). When an `Origin` header is present it must match.
- POST needs `Content-Type: application/json`, a JSON object body, and at most about 16 KB. There are no CORS headers.
- Every response sends `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer` and a strict `Content-Security-Policy` (`default-src 'self'`, no inline script or style, `frame-ancestors 'none'`).
- Data is drawn with `textContent` and DOM APIs. There is no `innerHTML`.
- All SQL is parameterized. Questions run in a read-only transaction. The only write is the one INSERT into `Reading`.
- The password is never printed, logged or returned by the API.
