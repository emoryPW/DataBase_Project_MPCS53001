import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs

from team_queries import QUERIES

HERE = Path(__file__).resolve().parent


def controls(fields):
    return [dict(name=f"p{i}", label=label, default=value,
                 kind="date" if "date" in label.lower() else "number")
            for i, (label, value) in enumerate(fields)]


def question_list():
    return [dict(number=i-6, qid=f"Q{i}", title=title, short_title=title,
                 inputs=controls(fields), source="clinical", source_label=f"Team SQL · Q{i}",
                 scope="Up to 20 matching rows.", what_it_shows="")
            for i, (title, fields, _) in enumerate(QUERIES, 7)]


def query_result(params, select):
    qid = params.get("qid", "")
    if not re.fullmatch(r"Q(?:[7-9]|1[0-8])", qid):
        raise ValueError("Choose a clinical query from Q7 through Q18.")
    _, fields, build = QUERIES[int(qid[1:]) - 7]
    args = []
    for field in controls(fields):
        label = field["label"]
        value = params.get(field["name"], field["default"]).strip()
        if field["kind"] == "date":
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                raise ValueError(f"{label} must use YYYY-MM-DD.")
            date.fromisoformat(value)
        elif not (value == "" and "optional" in label):
            if not re.fullmatch(r"[0-9]{1,20}", value) or not 0 < int(value) <= 2**64 - 1:
                raise ValueError(f"{label} must be a positive integer.")
        args.append(value)
    if fields and fields[-1][0] == "End date" and args[-2] > args[-1]:
        raise ValueError("Start date must be on or before end date.")
    sql, values = build(args)
    parts = sql.split("%s")
    if len(parts) != len(values) + 1:
        raise RuntimeError("Unexpected team query parameter count.")
    named_sql = parts[0] + "".join(f"%(v{i})s" + part for i, part in enumerate(parts[1:]))
    records = select(named_sql, {f"v{i}": v for i, v in enumerate(values)})
    cells = [["—" if v is None else str(v) for v in row] for row in records.rows]
    return dict(ok=True, receipt=f"{len(cells)} rows returned by MySQL", row_count=len(cells),
                empty_message="" if cells else "No matching records for these filters.",
                sql=named_sql, params=[dict(name=f"v{i}", value=v) for i,v in enumerate(values)],
                table=dict(columns=[dict(label=c.replace("_", " "), name=c) for c in records.columns],
                           cells=cells))


def extend_script(script):
    script = re.sub(r"  function renderInputs\(q\) \{.*?(?=  function setParamError)", 
                    lambda _: (HERE / "fields.js").read_text().replace("renderClinicalFields", "renderInputs") + "\n", script, flags=re.S)
    edits = {
        "state.questions = questions.data.questions;":
            "state.questions = questions.data.questions;\n    document.querySelector('.lead').textContent = 'Explore twelve clinical questions and add device readings to the live database.';",
        "state.qid = qid;": "if (state.qid !== qid) state.results = {};\n    state.qid = qid;",
        "function currentParams(qid) {": "function currentParams(qid) {\n    if (question(qid)) return {...state.inputs[qid]};",
        "await api('POST', '/api/query', { qid, params },":
            "await api('GET', '/api/clinic-query?' + new URLSearchParams({qid, ...params}), undefined,",
        "See it in question 4": "View goal counts in question 6",
        "selectQuestion('Q4', false);": "selectQuestion('Q12', false);",
        "await runQuery('Q4');": "await runQuery('Q12');",
        "qid === 'Q4';": "['Q7','Q8','Q9','Q10','Q11','Q12','Q16','Q18'].includes(qid);",
    }
    for old, new in edits.items():
        if script.count(old) != 1:
            raise ValueError(f"Unexpected app_v2/static/app.js version near {old}")
        script = script.replace(old, new)
    return script.encode()


def original_six(sql):
    extra = re.search(r"^--[ \t]*Q7[ \t]*:", sql, re.MULTILINE)
    return sql[:extra.start()] if extra else sql


def application(base, script, select, port):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    def handle(env, start):
        path = env["PATH_INFO"]
        if path in ("/static/app.js", "/api/questions") and env["REQUEST_METHOD"] == "GET":
            captured = []
            def capture(status, headers, exc_info=None):
                captured.append((status, headers, exc_info))
            response = base(env, capture)
            try:
                body = b"".join(response)
            finally:
                if hasattr(response, "close"):
                    response.close()
            status, headers, exc_info = captured[0]
            if status.startswith("200"):
                if path == "/static/app.js":
                    body = script
                else:
                    payload = json.loads(body)
                    payload["questions"] = question_list()
                    body = json.dumps(payload).encode()
                headers = [(k,v) for k,v in headers if k.lower() not in {"content-length","etag","last-modified"}]
                headers.append(("Content-Length", str(len(body))))
            start(status, headers, exc_info)
            return [body]
        if path == "/api/query":
            start("404 Not Found", [("Content-Type", "application/json")])
            return [b'{"ok":false,"error":{"title":"Use the clinical query menu."}}']
        if path != "/api/clinic-query":
            return base(env, start)

        status = "200 OK"
        try:
            if env.get("HTTP_HOST", "").lower() not in hosts:
                status = "403 Forbidden"
                raise ValueError("Invalid local host.")
            if env["REQUEST_METHOD"] != "GET":
                status = "405 Method Not Allowed"
                raise ValueError("Use GET.")
            params = parse_qs(env.get("QUERY_STRING", ""), keep_blank_values=True, max_num_fields=5)
            result = query_result({key: value[0] for key, value in params.items()}, select)
        except ValueError as err:
            if status == "200 OK":
                status = "400 Bad Request"
            result = dict(ok=False, error=dict(kind="input", title=str(err), hints=[], fields={}))
        except Exception as err:
            print(f"Clinic query failed: {type(err).__name__}", file=sys.stderr)
            status = "500 Internal Server Error"
            result = dict(ok=False, error=dict(kind="database", title="Unable to run the query.",
                          hints=["Check the local MySQL connection and schema."], fields={}))
        body = json.dumps(result).encode()
        start(status, [("Content-Type","application/json"), ("Content-Length",str(len(body))),
                       ("Cache-Control","no-store"), ("X-Content-Type-Options","nosniff")])
        return [body]
    return handle


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", default="app_v2")
    parser.add_argument("--database", default="health_synthea")
    parser.add_argument("--port", type=int, default=8602)
    args = parser.parse_args()
    app_dir = Path(args.app).resolve()
    sys.path.insert(0, str(app_dir))
    from caretrack import queries, serving, web
    from caretrack.config import load_settings
    from caretrack.db import run_select

    sql = Path(queries.SQL_FILE).read_text(encoding="utf-8")
    catalog = queries.parse_queries(original_six(sql))
    base = web.make_app(args.port, args.database, catalog)
    script = extend_script((app_dir / "static/app.js").read_text(encoding="utf-8"))
    settings = load_settings(args.database)
    app = application(base, script, lambda sql, params: run_select(settings, sql, params), args.port)
    with serving.build_server(args.port, app) as server:
        print(f"CareTrack · 12 clinical queries · http://127.0.0.1:{args.port}/ · {args.database}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
