"""Answer sentences and figure specs, computed from the rows the database returned.

Everything the browser needs to draw is plain data: sentence segments, numbers and ready-to-show
labels. If a query's columns change so that a figure cannot be built, build_answer falls back to a
generic sentence plus the table (it never raises).
"""
from __future__ import annotations

import math
import sys
import traceback
from decimal import Decimal

from .display import cell_text, fmt_date, fmt_int, plural
from .gauge import nice_step

REQUIRED = {
    "Q1": {"patients", "visits", "first_visit", "last_visit"},
    "Q2": {"DrugName", "prescriptions", "patients"},
    "Q3": {"encounter", "patient", "StartsAt", "conditions", "prescriptions", "procedures"},
    "Q4": {"MetricCode", "in_range", "out_of_range"},
    "Q5": {"SourceSubject", "primary_clinician"},
    "Q6": {"AlertID", "plan", "DrugName", "prescriber", "coordinator", "BilledAmount",
           "claim_status", "ProviderName", "PlanName"},
}
FALLBACK_NOTICE = "The columns of this query changed, so only the table is shown."
_BUILD_ERRORS = (KeyError, TypeError, ValueError, ArithmeticError, AttributeError, IndexError)


def sentence_text(segments: list) -> str:
    return "".join(seg["text"] for seg in segments)


def _seg(text, tone=None) -> dict:
    return {"text": str(text), "tone": tone} if tone else {"text": str(text)}


def build_answer(qid: str, columns: list, rows: list, ctx: dict | None = None) -> dict:
    """Return {"answer": {"segments", "fallback"} | None, "figure": dict | None, "notice": str | None}."""
    ctx = ctx or {}
    if not rows and qid != "Q5":
        return {"answer": None, "figure": None, "notice": None}
    dicts = [dict(zip(columns, row)) for row in rows]
    try:
        if not REQUIRED[qid] <= set(columns):
            raise KeyError(f"missing columns {sorted(REQUIRED[qid] - set(columns))}")
        segments, figure = _BUILDERS[qid](dicts, ctx)
    except _BUILD_ERRORS:
        traceback.print_exc(file=sys.stderr)
        return {"answer": {"segments": [_seg(f"Fetched {plural(len(rows), 'row')}.")], "fallback": True},
                "figure": None, "notice": FALLBACK_NOTICE}
    answer = {"segments": segments, "fallback": False} if segments else None
    return {"answer": answer, "figure": figure, "notice": None}



def _domain_and_grid(top: int) -> tuple:
    """Axis domain = step * ceil(max / step) and the grid lines at multiples of the step."""
    step = max(1, nice_step(max(top, 1)))
    step = int(step) if float(step).is_integer() else step
    domain = step * math.ceil(max(top, 1) / step)
    grid = [{"pos": round(i * step / domain, 4), "label": fmt_int(i * step)}
            for i in range(int(round(domain / step)) + 1)]
    return domain, grid



def _q1(rows: list, ctx: dict) -> tuple:
    r = rows[0]
    first, last = r["first_visit"], r["last_visit"]
    patients, visits = plural(int(r["patients"]), "patient"), plural(int(r["visits"]), "visit")
    text = f"{patients} and {visits}"
    text += f", from {first.year} to {last.year}." if first and last else "."
    span = None
    alt = f"{patients} and {visits}."
    if first and last:
        total = max((last - first).total_seconds(), 1)
        ticks = []
        for year in range((first.year // 10 + 1) * 10, last.year + 1, 10):
            pos = (first.replace(year=year, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
                   - first).total_seconds() / total
            ticks.append({"pos": round(min(max(pos, 0), 1), 4), "label": str(year), "minor": year % 20 != 0})
        span = {"start_label": fmt_date(first), "end_label": fmt_date(last), "ticks": ticks}
        alt += f" Visits span from {fmt_date(first)} to {fmt_date(last)}."
    figure = {"type": "kpi_span", "alt": alt,
              "tiles": [{"label": "Patients", "display": fmt_int(r["patients"])},
                        {"label": "Visits", "display": fmt_int(r["visits"])}],
              "span": span}
    return [_seg(text)], figure



def _ranked(items: list, axis_label: str, alt: str) -> dict:
    """items: [(label, secondary, value, title)] in ranking order."""
    domain, grid = _domain_and_grid(max([v for _, _, v, _ in items] + [1]))
    return {"type": "ranked_bars", "axis_label": axis_label, "grid": grid, "alt": alt,
            "bars": [{"label": label, "secondary": secondary, "display": fmt_int(value),
                      "frac": round(value / domain, 4), "title": title}
                     for label, secondary, value, title in items]}


def _q2(rows: list, ctx: dict) -> tuple:
    first = rows[0]
    text = (f"{first['DrugName']} leads with {plural(int(first['prescriptions']), 'prescription')} "
            f"for {plural(int(first['patients']), 'patient')}.")
    items = [(r["DrugName"], plural(int(r["patients"]), "patient"), int(r["prescriptions"]),
              f"{r['DrugName']}. {plural(int(r['patients']), 'patient')}.") for r in rows]
    alt = (f"Horizontal bar chart of {len(rows)} medications by number of prescriptions. "
           f"{first['DrugName']} is highest with {fmt_int(first['prescriptions'])}.")
    return [_seg(text)], _ranked(items, "Prescriptions", alt)


def visit_label(encounter: str, starts_at) -> str:
    """'2020-09-08, 9bcae05d': the visit date and a short encounter id."""
    return f"{starts_at:%Y-%m-%d}, {str(encounter)[:8]}"


def _short_id(value) -> str:
    """'613d7185…5e49': the first 8 and last 4 characters of a long id."""
    text = str(value)
    return f"{text[:8]}…{text[-4:]}" if len(text) > 12 else text


def _q3(rows: list, ctx: dict) -> tuple:
    top = rows[0]
    text = f"The busiest visit recorded {plural(int(top['procedures']), 'procedure')}."
    items = []
    for r in rows:
        secondary = (f"{plural(int(r['prescriptions']), 'prescription')}, "
                     f"{plural(int(r['conditions']), 'condition')}")
        title = (f"Visit {r['StartsAt']:%Y-%m-%d %H:%M}. {plural(int(r['prescriptions']), 'prescription')}, "
                 f"{plural(int(r['conditions']), 'condition')}. Encounter {_short_id(r['encounter'])}. "
                 f"Patient {_short_id(r['patient'])}.")
        items.append((visit_label(r["encounter"], r["StartsAt"]), secondary, int(r["procedures"]), title))
    alt = (f"Ranked bars of the {len(rows)} visits with the most procedures. "
           f"The busiest visit had {fmt_int(top['procedures'])}.")
    return [_seg(text)], _ranked(items, "Procedures", alt)



def _q4_sentence(counts: list) -> list:
    """One metric keeps the per-metric wording; several metrics get one summary sentence."""
    if len(counts) == 1:
        metric, inn, out = counts[0]
        total = inn + out
        return [_seg(out, "bad" if out else None),
                _seg(f" of {total} {metric} reading{'' if total == 1 else 's'} "
                     f"{'was' if total == 1 else 'were'} out of range.")]
    out = sum(c[2] for c in counts)
    total = out + sum(c[1] for c in counts)
    lead = f" of {fmt_int(total)} goal-covered readings across {len(counts)} metrics were out of range"
    if not out:
        return [_seg(0), _seg(lead + "; every reading was inside its goal range.")]
    worst = max(counts, key=lambda c: c[2])
    return [_seg(fmt_int(out), "bad"), _seg(f"{lead}; {worst[0]} has the most ({fmt_int(worst[2])}).")]


def _q4(rows: list, ctx: dict) -> tuple:
    bars, alts, counts = [], [], []
    for r in rows:
        inn, out = int(r["in_range"] or 0), int(r["out_of_range"] or 0)
        total = inn + out
        counts.append((r["MetricCode"], inn, out))
        parts, described = [], []
        for key, value, word in (("in", inn, "in range"), ("out", out, "out of range")):
            if value:
                pct = f"{value / total * 100:.0f}%"
                parts.append({"key": key, "value": value, "display": fmt_int(value),
                              "share": round(value / total, 4), "title": f"{value} {word} ({pct})"})
                described.append(f"{value} {word} ({pct})")
        bars.append({"label": r["MetricCode"], "total": total, "parts": parts})
        alts.append(f"{r['MetricCode']}: {', '.join(described) or 'no readings'}.")
    figure = {"type": "segmented", "alt": " ".join(alts),
              "legend": [{"key": "in", "label": "In range"}, {"key": "out", "label": "Out of range"}],
              "bars": bars}
    return _q4_sentence(counts), figure



def _q5(rows: list, ctx: dict) -> tuple:
    start, end = ctx["window_start"], ctx["window_end"]
    people = [{"name": str(r["SourceSubject"]), "detail": f"primary clinician {r['primary_clinician']}"}
              for r in rows]
    figure = {"type": "window_list",
              "window": {"start_label": fmt_date(start), "end_label": f"{fmt_date(end)} (not included)",
                         "band_label": "Reviews in this window count",
                         "aria": f"Review window from {fmt_date(start)} up to, not including, {fmt_date(end)}"},
              "people": people, "empty_text": None if rows else ctx.get("empty_message"),
              "alt": f"Review window from {fmt_date(start)} up to, not including, {fmt_date(end)}."}
    if not rows:
        return [], figure
    names = ", ".join(p["name"] for p in people)
    verb = " is" if len(rows) == 1 else "s are"
    return [_seg(f"{fmt_int(len(rows))} demo patient{verb} due for follow-up: {names}.")], figure



def _q6_sentence(rows: list) -> str:
    alert = rows[0]["AlertID"]
    claims = [r for r in rows if r["BilledAmount"] is not None]
    if len(claims) == 1:
        return (f"Alert {alert} led to a claim of {cell_text(claims[0]['BilledAmount'])}, "
                f"status {claims[0]['claim_status']}.")
    if claims:
        total = sum(Decimal(str(c["BilledAmount"])) for c in claims)
        return f"Alert {alert} led to {len(claims)} claims, {total} in total."
    if any(r["DrugName"] is not None for r in rows):
        return f"Alert {alert} led to a prescription, but no claim has been filed yet."
    return f"Alert {alert} has no follow-up yet: no prescription or claim is linked."


def _node(role, label, main, sub=None, *, missing=False, status=None, amount=False) -> dict:
    return {"role": role, "label": label, "main": main, "sub": sub, "missing": missing,
            "status": status, "amount": amount}


def _chain(r: dict, alert: dict | None) -> list:
    main, sub = "Alert", None
    if alert:
        main = f"{alert['MetricCode']}, severity {alert['Severity']}"
        sub = (f"Status {alert['Status']}. Raised {alert['RaisedAt']:%Y-%m-%d %H:%M} UTC. "
               f"Patient {alert['Name']}.")
    nodes = [_node("alert", f"Alert {r['AlertID']}", main, sub)]
    if r["DrugName"] is None:
        return nodes + [_node("prescription", "Prescription", "No prescription linked yet", missing=True)]
    if r["plan"] is None:
        nodes.append(_node("plan", "Treatment plan", "No treatment plan linked", missing=True))
    else:
        nodes.append(_node("plan", "Treatment plan", str(r["plan"])))
    nodes.append(_node("prescription", "Prescription", str(r["DrugName"]),
                       f"Prescribed by {r['prescriber']}" if r["prescriber"] else None))
    if r["BilledAmount"] is None:
        return nodes + [_node("claim", "Claim", "No claim yet", missing=True)]
    coordinator = f"Coordinator {r['coordinator']}." if r["coordinator"] else None
    nodes.append(_node("claim", "Claim", cell_text(r["BilledAmount"]),
                       coordinator, status=r["claim_status"], amount=True))
    if r["ProviderName"] is None:
        return nodes + [_node("insurance", "Insurance", "No insurance plan linked", missing=True)]
    return nodes + [_node("insurance", "Insurance", str(r["ProviderName"]), f"Plan {r['PlanName']}")]


def _q6(rows: list, ctx: dict) -> tuple:
    sentence = _q6_sentence(rows)
    claims = [r for r in rows if r["BilledAmount"] is not None]
    card = None
    if claims:
        card = {"amount": cell_text(claims[0]["BilledAmount"]), "status": str(claims[0]["claim_status"]),
                "count": len(claims), "total": str(sum(Decimal(str(c["BilledAmount"])) for c in claims))}
    figure = {"type": "chain", "alt": sentence, "card": card,
              "chains": [{"nodes": _chain(r, ctx.get("alert"))} for r in rows]}
    return [_seg(sentence)], figure


_BUILDERS = {"Q1": _q1, "Q2": _q2, "Q3": _q3, "Q4": _q4, "Q5": _q5, "Q6": _q6}
