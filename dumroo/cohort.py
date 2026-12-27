"""Stage 4: the query layer.

Two things live here:

* ``count`` answers "how many patients match this filter" as a single number.
* ``explain`` answers the same question as a waterfall, so a reader can see
  where patients leave the cohort instead of trusting one number.

Both are built from one filter spec, validated before any SQL is built, and
both refuse to report a count below ``min_cell``. No endpoint returns a patient
row: the only things that leave the platform are counts and aggregate reasons.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from . import config

SUPPORTED_OPS = {">": ">", ">=": ">=", "<": "<", "<=": "<=", "=": "=", "==": "="}
AGE_REFERENCES = {"drug_start", "diagnosis_start", "dataset_end"}


class QueryError(ValueError):
    """The request was understood but is not a valid query."""


class SmallCell(Exception):
    """The answer exists but is too small to report."""

    def __init__(self, min_cell: int):
        super().__init__(
            f"Counts below {min_cell} patients are not reportable on this platform."
        )
        self.min_cell = min_cell


# --- spec validation --------------------------------------------------------
def validate_spec(spec: Any) -> dict:
    """Check a filter spec and return it in canonical form.

    Deliberately strict: an unknown key is an error, not something to ignore,
    because a typo that silently widens a cohort is exactly the kind of wrong
    answer this platform must not produce.
    """

    if not isinstance(spec, dict):
        raise QueryError("The filter must be a JSON object.")
    allowed = {"diagnosis", "drug", "age_min", "age_max", "age_at", "lab"}
    unknown = set(spec) - allowed
    if unknown:
        raise QueryError(f"Unknown filter key(s): {', '.join(sorted(unknown))}.")
    if not spec:
        raise QueryError("An empty filter would return every patient; add a condition.")

    clean: dict = {}

    if "diagnosis" in spec:
        codes = spec["diagnosis"]
        if isinstance(codes, str):
            codes = [codes]
        if not isinstance(codes, list) or not codes:
            raise QueryError("diagnosis must be a non-empty list of codes.")
        clean["diagnosis"] = [str(code).strip() for code in codes if str(code).strip()]
        if not clean["diagnosis"]:
            raise QueryError("diagnosis must contain at least one code.")

    if "drug" in spec:
        drug = spec["drug"]
        if not isinstance(drug, str) or not drug.strip():
            raise QueryError("drug must be a non-empty generic drug name.")
        clean["drug"] = drug.strip().lower()

    for bound in ("age_min", "age_max"):
        if bound in spec:
            value = spec[bound]
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise QueryError(f"{bound} must be a number.")
            if value < 0 or value > config.MAX_PLAUSIBLE_AGE:
                raise QueryError(
                    f"{bound} must be between 0 and {config.MAX_PLAUSIBLE_AGE}."
                )
            clean[bound] = int(value)
    if "age_min" in clean and "age_max" in clean and clean["age_min"] > clean["age_max"]:
        raise QueryError("age_min is greater than age_max.")

    if "age_at" in spec:
        if spec["age_at"] not in AGE_REFERENCES:
            raise QueryError(
                "age_at must be one of: " + ", ".join(sorted(AGE_REFERENCES))
            )
        clean["age_at"] = spec["age_at"]

    # An age reference has to be anchored to something the filter actually
    # selects, otherwise the SQL would join a cohort that was never built.
    if clean.get("age_at") == "drug_start" and "drug" not in clean:
        raise QueryError("age_at: drug_start needs a drug in the filter.")
    if clean.get("age_at") == "diagnosis_start" and "diagnosis" not in clean:
        raise QueryError("age_at: diagnosis_start needs a diagnosis in the filter.")

    if "lab" in spec:
        lab = spec["lab"]
        if not isinstance(lab, dict):
            raise QueryError("lab must be a JSON object.")
        lab_allowed = {"code", "op", "value", "unit", "after_drug_start"}
        unknown = set(lab) - lab_allowed
        if unknown:
            raise QueryError(f"Unknown lab key(s): {', '.join(sorted(unknown))}.")
        if "code" not in lab:
            raise QueryError("lab.code is required.")
        op = lab.get("op", ">")
        if op not in SUPPORTED_OPS:
            raise QueryError("lab.op must be one of: " + " ".join(sorted(SUPPORTED_OPS)))
        try:
            threshold = float(lab["value"])
        except (KeyError, TypeError, ValueError):
            raise QueryError("lab.value must be a number.") from None
        clean["lab"] = {
            "code": str(lab["code"]).strip(),
            "op": op,
            "value": threshold,
            "after_drug_start": bool(lab.get("after_drug_start", False)),
        }
        if "unit" in lab and lab["unit"]:
            clean["lab"]["unit"] = str(lab["unit"]).strip()
        if clean["lab"]["after_drug_start"] and "drug" not in clean:
            raise QueryError("lab.after_drug_start needs a drug in the filter.")

    return clean


def _age_reference(spec: dict) -> str:
    if "age_at" in spec:
        return spec["age_at"]
    if "drug" in spec:
        return "drug_start"
    if "diagnosis" in spec:
        return "diagnosis_start"
    return "dataset_end"


# --- SQL --------------------------------------------------------------------
_AGE_SQL = (
    "CAST((CAST(strftime('%Y.%m%d', {when}) AS REAL) - "
    "CAST(strftime('%Y.%m%d', p.birth_date) AS REAL)) AS INTEGER)"
)


def _build(spec: dict, *, up_to: int) -> tuple[str, dict]:
    """Build the count query.

    ``up_to`` cuts the waterfall short: 1 = all patients, 2 = plus diagnosis,
    3 = plus drug, 4 = plus age, 5 = plus lab. ``count`` always uses 5.
    """

    params: dict[str, Any] = {}
    ctes: list[str] = []
    joins: list[str] = []
    where: list[str] = []

    if "diagnosis" in spec and up_to >= 2:
        keys = []
        for position, code in enumerate(spec["diagnosis"]):
            key = f"dx{position}"
            params[key] = code
            keys.append(f":{key}")
        ctes.append(
            "dx AS (SELECT DISTINCT pid FROM conditions WHERE code IN ("
            + ", ".join(keys)
            + "))"
        )
        joins.append("JOIN dx ON dx.pid = p.pid")

    if "drug" in spec and up_to >= 3:
        params["drug"] = spec["drug"]
        ctes.append(
            "drug AS (SELECT pid, MIN(start_date) AS first_date FROM medications"
            " WHERE generic = :drug GROUP BY pid)"
        )
        joins.append("JOIN drug d ON d.pid = p.pid")

    if "lab" in spec and up_to >= 5:
        lab = spec["lab"]
        params["lab_code"] = lab["code"]
        params["lab_value"] = lab["value"]
        op = SUPPORTED_OPS[lab["op"]]
        lab_where = [
            "o.code = :lab_code",
            "o.value_num IS NOT NULL",
            f"o.value_num {op} :lab_value",
        ]
        if lab.get("unit"):
            params["lab_unit"] = lab["unit"]
            lab_where.append("o.unit = :lab_unit")
        lab_from = "observations o"
        if lab.get("after_drug_start"):
            # Only join the drug cohort when the question is anchored to a drug
            # start; a plain lab query must not depend on it.
            lab_from += " JOIN drug d ON d.pid = o.pid"
            lab_where.append("o.obs_date > d.first_date")
        ctes.append(
            "lab AS (SELECT DISTINCT o.pid FROM " + lab_from
            + " WHERE " + " AND ".join(lab_where) + ")"
        )
        joins.append("JOIN lab ON lab.pid = p.pid")

    if up_to >= 4 and ("age_min" in spec or "age_max" in spec):
        reference = _age_reference(spec)
        if reference == "drug_start":
            when = "d.first_date"
        elif reference == "diagnosis_start":
            # The earliest date of the diagnosis being asked about, not the
            # earliest date of any condition the patient happens to have.
            if "diagnosis" in spec:
                keys = ", ".join(f":dx{position}" for position in range(len(spec["diagnosis"])))
                when = (
                    "(SELECT MIN(c.start_date) FROM conditions c"
                    f" WHERE c.pid = p.pid AND c.code IN ({keys}))"
                )
            else:
                when = "(SELECT MIN(c.start_date) FROM conditions c WHERE c.pid = p.pid)"
        else:
            when = "(SELECT MAX(o.obs_date) FROM observations o WHERE o.pid = p.pid)"
        age_expr = _AGE_SQL.format(when=when)
        if "age_min" in spec:
            params["age_min"] = spec["age_min"]
            where.append(f"{age_expr} >= :age_min")
        if "age_max" in spec:
            params["age_max"] = spec["age_max"]
            where.append(f"{age_expr} <= :age_max")

    sql = "WITH " + ",\n".join(ctes) + "\n" if ctes else ""
    sql += "SELECT COUNT(*) AS n FROM patients p " + " ".join(joins)
    if where:
        sql += " WHERE " + " AND ".join(where)
    return sql, params


def _count(conn: sqlite3.Connection, spec: dict, up_to: int) -> int:
    sql, params = _build(spec, up_to=up_to)
    return conn.execute(sql, params).fetchone()[0]


# --- public API -------------------------------------------------------------
def count(
    conn: sqlite3.Connection, spec: dict, min_cell: int = config.MIN_CELL
) -> dict:
    """One number, with the disclosure rule applied."""

    spec = validate_spec(spec)
    value = _count(conn, spec, up_to=5)
    if value < min_cell:
        raise SmallCell(min_cell)
    return {"count": value, "spec": spec, "min_cell": min_cell, "suppressed": False}


STEP_LABELS = {
    1: "All patients in the store",
    2: "Plus: has a recorded diagnosis in the filter",
    3: "Plus: has the drug in the filter",
    4: "Plus: age at the reference date is inside the range",
    5: "Plus: has a lab result matching the filter",
}


def explain(
    conn: sqlite3.Connection, spec: dict, min_cell: int = config.MIN_CELL
) -> dict:
    """The same answer as a waterfall, without letting the steps subtract to one.

    Each step adds one filter to the one before it. A step is published only if
    its own count reaches ``min_cell`` *and* the change from the step before it
    is either zero or at least ``min_cell``. A difference of one to nine
    patients is itself a small cell: publishing both counts would let a reader
    subtract them and name those patients. So the later step is suppressed
    instead, and the step after it loses its difference, because a published
    count plus a published difference would reconstruct the suppressed one.
    """

    spec = validate_spec(spec)
    steps: list[dict] = []
    previous_value: int | None = None
    previous_published = False

    for up_to in range(1, 6):
        value = _count(conn, spec, up_to=up_to)
        delta = None if previous_value is None else previous_value - value
        small_delta = delta is not None and 0 < delta < min_cell
        publish_count = value >= min_cell and not small_delta

        entry: dict[str, Any] = {"step": up_to, "label": STEP_LABELS[up_to]}
        withheld = not publish_count
        entry["count"] = value if publish_count else None

        if delta is None:
            entry["removed"] = None
        elif previous_published and publish_count and (delta == 0 or delta >= min_cell):
            entry["removed"] = delta
        else:
            entry["removed"] = None
            withheld = True

        if withheld:
            entry["suppressed"] = True
        steps.append(entry)
        previous_value = value
        previous_published = publish_count

    last = steps[-1]
    final = last["count"] if not last.get("suppressed") else None
    return {
        "spec": spec,
        "steps": steps,
        "min_cell": min_cell,
        "final": final,
        "suppressed": final is None,
        "age_reference": _age_reference(spec) if ("age_min" in spec or "age_max" in spec) else None,
    }


def research_question(
    conn: sqlite3.Connection, min_cell: int = config.MIN_CELL
) -> dict:
    """The brief's research question, run as an ordinary filter."""

    question = config.RESEARCH_QUESTION
    spec = validate_spec(question["spec"])
    result = count(conn, spec, min_cell=min_cell)
    result["title"] = question["title"]
    result["explanation"] = explain(conn, spec, min_cell=min_cell)["steps"]
    return result
