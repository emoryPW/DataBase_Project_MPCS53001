"""Strict loader for the team's Team9_Health_Synthea/06_queries.sql.

Queries are found by their '-- Q1:' ... '-- Q6:' header comments, never by position. Q1-Q4 run
verbatim. In Q5 the three 'YYYY-MM-DD' literals (one date twice, an earlier date once) and in Q6 the
number in 'a.AlertID = <number>' become named parameters; the file's own values are kept as the
defaults. Any surprise raises SqlFileError with every problem found.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent.parent
SQL_FILE = REPO_DIR / "Team9_Health_Synthea" / "06_queries.sql"

Q5_MAX_WINDOW_DAYS = 366

EXPECTED_QIDS = [f"Q{i}" for i in range(1, 7)]
_LABEL_RE = re.compile(r"--\s*Q(\d+)\s*:\s*(.*)")
_ALERT_RE = re.compile(r"\ba\.AlertID\s*=\s*(\d+)(?![\w.])", re.I)
_DATE_LITERAL_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_READING_RE = re.compile(r"\bReading\b", re.I)
_FIRST_WORD_RE = re.compile(r"[A-Za-z]+")


class SqlFileError(Exception):
    """The team SQL file is missing, unreadable or not in the expected shape."""


@dataclass(frozen=True)
class LoadedQuery:
    qid: str
    header: str
    line: int
    original_sql: str
    sql: str
    display_sql: str
    param_names: tuple
    defaults: dict = field(default_factory=dict)
    reads_readings: bool = False


class _Chunk:
    """The text between two ';' terminators, with what the scanner saw in it."""

    def __init__(self, start: int, line: int):
        self.start = start
        self.line = line
        self.end = start
        self.first_code = None
        self.first_code_line = line
        self.comments = []
        self.squotes = []
        self.dquotes = []
        self.terminated = False


def _blank(start: int, end: int, *masks: list) -> None:
    for mask in masks:
        for i in range(start, end):
            if mask[i] != "\n":
                mask[i] = " "


def _scan(text: str, errors: list) -> tuple:
    """Split text into chunks. Returns (chunks, mask, ident_mask): mask hides comments and quoted strings but
    keeps backtick identifiers (code); ident_mask hides the identifiers too."""
    mask = list(text)
    ident_mask = mask[:]
    chunks = [_Chunk(0, 1)]
    n, i, line = len(text), 0, 1
    while i < n:
        chunk = chunks[-1]
        ch = text[i]
        if ch == "\n":
            line += 1
            i += 1
        elif ch in " \t\r\f\v":
            i += 1
        elif ch == "#" or (text.startswith("--", i) and (i + 2 >= n or text[i + 2] in " \t\n")):
            end = text.find("\n", i)
            end = n if end < 0 else end
            chunk.comments.append((line, text[i:end].rstrip(), chunk.first_code is not None))
            _blank(i, end, mask, ident_mask)
            i = end
        elif text.startswith("/*", i):
            if text.startswith("/*!", i):
                errors.append(f"line {line}: MySQL executable comments (/*! */) are not supported")
                return chunks, mask, ident_mask
            end = text.find("*/", i + 2)
            if end < 0:
                errors.append(f"line {line}: string/comment starting here is not closed")
                return chunks, mask, ident_mask
            end += 2
            line += text.count("\n", i, end)
            _blank(i, end, mask, ident_mask)
            i = end
        elif ch in "'\"`":
            if chunk.first_code is None:
                chunk.first_code, chunk.first_code_line = i, line
            start, start_line, j = i, line, i + 1
            while True:
                if j >= n:
                    errors.append(f"line {start_line}: string/comment starting here is not closed")
                    return chunks, mask, ident_mask
                c = text[j]
                if c == "\n":
                    line += 1
                if c == "\\" and ch != "`":
                    line += text.startswith("\n", j + 1)
                    j += 2
                    continue
                if c == ch:
                    if j + 1 < n and text[j + 1] == ch:
                        j += 2
                        continue
                    break
                j += 1
            if ch == "'":
                chunk.squotes.append((start, j + 1, text[start + 1:j]))
            elif ch == '"':
                chunk.dquotes.append(text[start + 1:j])
            _blank(start + 1, j, ident_mask, *([mask] if ch != "`" else []))
            i = j + 1
        elif ch == ";":
            chunk.end = i
            chunk.terminated = True
            chunks.append(_Chunk(i + 1, line))
            i += 1
        else:
            if chunk.first_code is None:
                chunk.first_code, chunk.first_code_line = i, line
            i += 1
    chunks[-1].end = n
    return chunks, mask, ident_mask


def _labels(chunk: _Chunk) -> list:
    """The '-- Qn:' comments of a chunk as (line, comment, number, inside_statement)."""
    out = []
    for line, comment, in_code in chunk.comments:
        match = _LABEL_RE.fullmatch(comment) if comment.startswith("--") else None
        if match:
            out.append((line, comment, int(match.group(1)), in_code))
    return out


def _q5_plan(chunk: _Chunk, line: int, errors: list):
    """Replacements (body offsets) that turn the Q5 date literals into named parameters, plus the defaults."""
    exact = []
    for start, end, value in chunk.squotes:
        if _DATE_LITERAL_RE.fullmatch(value):
            exact.append((start - chunk.first_code, end - chunk.first_code, value))
    problem = (f"Q5 (line {line}): expected three single-quoted 'YYYY-MM-DD' literals: one date twice (the "
               "follow-up date) and one earlier date once (the start of the review window)")
    try:
        found = [date.fromisoformat(v) for _, _, v in exact]
    except ValueError:
        errors.append(f"{problem}; one of them is not a real calendar date.")
        return None
    counts = {d: found.count(d) for d in found}
    if len(found) != 3 or sorted(counts.values()) != [1, 2]:
        errors.append(f"{problem}; found {len(found)} literal(s): {', '.join(v for _, _, v in exact) or 'none'}.")
        return None
    end_date = next(d for d, n in counts.items() if n == 2)
    start_date = next(d for d, n in counts.items() if n == 1)
    days = (end_date - start_date).days
    if not 1 <= days <= Q5_MAX_WINDOW_DAYS:
        errors.append(f"{problem}; the window from {start_date} to {end_date} must be 1 to "
                      f"{Q5_MAX_WINDOW_DAYS} days long.")
        return None
    used = {end_date.isoformat(), start_date.isoformat()}
    others = [v for _, _, v in chunk.squotes if not _DATE_LITERAL_RE.fullmatch(v)] + chunk.dquotes
    stray = [v for v in others if any(d in v for d in used)]
    if stray:
        errors.append(f"Q5 (line {line}): the literal {stray[0]!r} contains a date the app binds but is not "
                      "exactly a single-quoted 'YYYY-MM-DD' literal.")
        return None
    names = {end_date: iter(("%(cutoff_date)s", "%(window_end)s")), start_date: iter(("%(window_start)s",))}
    repl = [(s, e, next(names[d])) for (s, e, _), d in zip(exact, found)]
    return (repl, ("cutoff_date", "window_start", "window_end"),
            {"cutoff_date": end_date, "window_days": days})


def _q6_plan(masked_body: str, line: int, errors: list):
    matches = list(_ALERT_RE.finditer(masked_body))
    if len(matches) != 1:
        errors.append(f"Q6 (line {line}): expected one filter of the form 'a.AlertID = <number>'; "
                      f"found {len(matches)}.")
        return None
    digits = matches[0].span(1)
    return [(*digits, "%(alert_id)s")], ("alert_id",), {"alert_id": matches[0].group(1)}


def parse_queries(text: str, source: str = "Team9_Health_Synthea/06_queries.sql") -> dict:
    """Parse the file text into {qid: LoadedQuery}. Raises SqlFileError listing every problem."""
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    errors: list = []
    chunks, mask, ident_mask = _scan(text, errors)
    found: dict = {}
    seen: dict = {}
    if not errors:
        masked, ident_masked = "".join(mask), "".join(ident_mask)
        for chunk in chunks:
            _read_chunk(text, masked, ident_masked, chunk, found, seen, errors)
        errors.extend(f"label {qid} is missing" for qid in EXPECTED_QIDS if qid not in seen)
    if errors:
        raise SqlFileError(f"{source} has problems:\n" + "\n".join(f"- {e}" for e in errors)
                           + "\nFix the file (or restore it from git) and start again.")
    return found


def _read_chunk(text: str, masked: str, ident_masked: str, chunk: _Chunk, found: dict, seen: dict, errors: list) -> None:
    labels = _labels(chunk)
    if not chunk.terminated:
        if chunk.first_code is not None:
            errors.append(f"line {chunk.first_code_line}: the last statement is not terminated by ';'")
        else:
            errors.extend(f"line {line}: label Q{number} has no statement after it"
                          for line, _, number, _ in labels)
        return
    if chunk.first_code is None:
        errors.append(f"line {chunk.line}: empty statement (a stray ';'?)")
        return
    for line, _, number, in_code in labels:
        if in_code:
            errors.append(f"line {line}: label Q{number} is inside the statement that starts at line "
                          f"{chunk.first_code_line} (is a ';' missing above it?)")
            return
    if not labels:
        errors.append(f"line {chunk.first_code_line}: this statement has no '-- Qn:' header comment "
                      "(write it as '-- Q1: ...' with a space after --). The file must hold exactly the "
                      "six labelled queries; SET, USE or other statements are not allowed.")
        return
    if len(labels) > 1:
        errors.append(f"lines {labels[0][0]} and {labels[1][0]}: two labels before one statement")
        return
    line, header, number, _ = labels[0]
    qid = f"Q{number}"
    if qid not in EXPECTED_QIDS:
        errors.append(f"unexpected label {qid} at line {line} (only Q1-Q6 are expected)")
        return
    if qid in seen:
        errors.append(f"label {qid} appears twice (lines {seen[qid]} and {line})")
        return
    seen[qid] = line
    body = text[chunk.first_code:chunk.end].rstrip()
    first = _FIRST_WORD_RE.match(body)
    keyword = first.group(0).upper() if first else body[:12]
    if keyword not in ("SELECT", "WITH"):
        errors.append(f"{qid} (line {line}) must be a SELECT or WITH statement; found {keyword}")
        return
    sql, params, defaults = body, (), {}
    if qid in ("Q5", "Q6"):
        if "%(" in body:
            errors.append(f"{qid} (line {line}): the statement contains '%(', which the driver would "
                          "treat as a parameter placeholder")
            return
        plan = (_q5_plan(chunk, line, errors) if qid == "Q5"
                else _q6_plan(ident_masked[chunk.first_code:chunk.first_code + len(body)], line, errors))
        if plan is None:
            return
        repl, params, defaults = plan
        for start, end, new in sorted(repl, reverse=True):
            sql = sql[:start] + new + sql[end:]
    reads_readings = bool(_READING_RE.search(masked[chunk.first_code:chunk.first_code + len(body)]))
    found[qid] = LoadedQuery(qid, header, line, body, sql, sql, params, defaults, reads_readings)


def load_queries(path=None) -> dict:
    """Read and parse the team file (default: Team9_Health_Synthea/06_queries.sql)."""
    path = Path(path) if path is not None else SQL_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SqlFileError(f"Cannot read the team SQL file {path.resolve()}: {exc.__class__.__name__}. "
                           "Restore it from git and start again.") from exc
    source = "Team9_Health_Synthea/06_queries.sql" if path == SQL_FILE else str(path)
    return parse_queries(text, source=source)
