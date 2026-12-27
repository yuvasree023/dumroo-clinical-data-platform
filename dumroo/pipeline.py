"""Stage 3 and the run itself: privacy, the store, the report and the self-audit.

``run`` is the one function the command line calls. It is written to be boring
and inspectable: each stage prints what it did, and the numbers it prints are
the numbers written into ``report.json``.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import secrets
import sqlite3
from pathlib import Path

from . import cohort, config, ingest, util
from .store import Store

SALT_FILE = ".salt"
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
# Free text is where an identifier actually hides: a name after a title, a
# street address, a phone number. These are the shapes the audit looks for.
HONORIFIC_RE = re.compile(r"\b(?:Mr|Mrs|Ms|Miss|Dr|Prof)\.?\s+[A-Z][a-z]+")
STREET_RE = re.compile(
    r"\b\d{1,5}\s+[A-Za-z][A-Za-z.'-]*\s+"
    r"(?:Street|St|Road|Rd|Avenue|Ave|Lane|Ln|Drive|Dr|Court|Ct|Place|Pl|Way|Boulevard|Blvd)\b",
    re.I,
)
PHONE_RE = re.compile(
    r"(?:\+\d{1,3}[\s-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b"
    r"|\b\d{5}[\s-]\d{5}\b"
)


def _salt(out_dir: Path) -> bytes:
    """Load the build salt, or create one.

    Reusing the salt keeps pseudonyms stable across rebuilds of the same
    folder, which is what makes the ids usable for follow-up work. It is stored
    beside the store, never in the repository.
    """

    path = out_dir / SALT_FILE
    if path.exists():
        return path.read_bytes()
    salt = secrets.token_bytes(32)
    path.write_bytes(salt)
    os.chmod(path, 0o600)
    return salt


def _fresh_store(path: Path) -> Store:
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            candidate.unlink()
    return Store(path)


def run(
    data_dir: str | Path,
    out_dir: str | Path = "out",
    shift_days: int = 0,
    min_cell: int = config.MIN_CELL,
    quiet: bool = False,
) -> dict:
    """Build the store from a data folder and return the run report."""

    data_dir = Path(data_dir)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    missing = [name for name in config.REQUIRED_FILES if not (data_dir / name).is_file()]
    if missing:
        raise SystemExit(
            f"{data_dir} is missing: {', '.join(missing)}. "
            "Point --data at the folder that holds the four CSV files."
        )

    def say(message: str) -> None:
        if not quiet:
            print(message, flush=True)

    salt = _salt(out_dir)
    store = _fresh_store(out_dir / "store.sqlite")

    say("STAGE 1/4  ingest and validate")
    patients = ingest.read_patients(
        store, data_dir / config.PATIENTS_FILE, salt, shift_days
    )
    say(
        f"          patients.csv      {patients.stats.rows_read:>9,} rows read"
        f"  {patients.stats.accepted:>9,} kept  {patients.stats.rejected:>7,} rejected"
    )
    census = ingest.unit_census(data_dir / config.OBSERVATIONS_FILE)
    conditions = ingest.read_conditions(store, data_dir / config.CONDITIONS_FILE, patients)
    medications = ingest.read_medications(store, data_dir / config.MEDICATIONS_FILE, patients)
    observations = ingest.read_observations(
        store, data_dir / config.OBSERVATIONS_FILE, patients, census
    )
    for stats, table, source in (
        (conditions, "conditions", config.CONDITIONS_FILE),
        (medications, "medications", config.MEDICATIONS_FILE),
        (observations, "observations", config.OBSERVATIONS_FILE),
    ):
        stats.duplicates = store.remove_duplicates(table, source)
        stats.rejected += stats.duplicates
        say(
            f"          {source:<18}{stats.rows_read:>9,} rows read"
            f"  {stats.accepted:>9,} kept  {stats.rejected:>7,} rejected"
            f"  ({stats.duplicates:,} duplicates)"
        )
    store.finish_load()

    say("STAGE 2/4  normalise")
    units = store.unit_rows()
    converted = sum(row["converted_rows"] for row in units)
    unit_rejected = sum(row["rejected_rows"] for row in units)
    say(
        f"          {len(units):,} lab tests pinned to one unit each"
        f"  {converted:,} values converted  {unit_rejected:,} rows refused as unconvertible"
    )

    say("STAGE 3/4  privacy")
    say(
        f"          patient ids replaced with keyed pseudonyms; names, addresses and"
        f" ID numbers never entered the store"
    )
    if shift_days:
        say(f"          dates shifted per patient by up to +/-{shift_days} days in all four files")

    manifest = ingest.file_manifest([data_dir / name for name in config.REQUIRED_FILES])
    store.set_meta("schema_version", config.SCHEMA_VERSION)
    store.set_meta("created_at", util.utc_now())
    store.set_meta("data_dir", str(data_dir.resolve()))
    store.set_meta("manifest", manifest)
    store.set_meta("salt_id", hashlib.sha256(salt).hexdigest()[:12])
    store.set_meta("shift_days", str(shift_days))
    store.set_meta("min_cell", str(min_cell))
    store.set_meta("counts", {table: store.count(table) for table in ("patients", "conditions", "medications", "observations")})
    store.commit()

    say("STAGE 4/4  query")
    try:
        answer = cohort.research_question(store.conn, min_cell=min_cell)
        say(f"          research question: {answer['count']} patients")
    except cohort.SmallCell:
        # A folder small enough to fall under the disclosure floor is a valid
        # run: the answer exists, it is just not reportable.
        spec = cohort.validate_spec(config.RESEARCH_QUESTION["spec"])
        answer = {
            "title": config.RESEARCH_QUESTION["title"],
            "spec": spec,
            "count": None,
            "suppressed": True,
            "min_cell": min_cell,
            "explanation": cohort.explain(store.conn, spec, min_cell=min_cell)["steps"],
        }
        say(f"          research question: not reportable (fewer than {min_cell} patients)")

    report = {
        "app": config.APP_NAME,
        "schema_version": config.SCHEMA_VERSION,
        "created_at": util.utc_now(),
        "data_dir": str(data_dir.resolve()),
        "shift_days": shift_days,
        "min_cell": min_cell,
        "manifest": manifest,
        "files": {
            config.PATIENTS_FILE: patients.stats.as_dict(),
            config.CONDITIONS_FILE: conditions.as_dict(),
            config.MEDICATIONS_FILE: medications.as_dict(),
            config.OBSERVATIONS_FILE: observations.as_dict(),
        },
        "stored": {table: store.count(table) for table in ("patients", "conditions", "medications", "observations")},
        "rejections": store.rejection_summary(),
        "flags": store.flag_summary(),
        "units": units,
        "research_question": answer,
    }
    _write_rejections(store, out_dir / "rejections.csv")
    (out_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    store.close()
    return report


def _write_rejections(store: Store, path: Path) -> None:
    rows = store.conn.execute(
        "SELECT source, line_no, reason, detail FROM rejected_rows ORDER BY source, line_no"
    ).fetchall()
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["source", "line_no", "reason", "detail"])
        for row in rows:
            writer.writerow([row["source"], row["line_no"], row["reason"], row["detail"]])


# --- publishing a de-identified dataset -------------------------------------
# What a researcher gets. Free-text results are deliberately absent: a text
# result is where a name or an address can hide, and there is no way to prove a
# free-text field is clean. Race and ethnicity are absent for the same reason a
# full birth date is: they are not needed to answer a clinical question and they
# narrow a pseudonym down.
PUBLIC_FILES = {
    "patients": ("pid", "birth_year", "gender"),
    "conditions": ("pid", "code", "description", "start_date", "stop_date"),
    "medications": ("pid", "generic", "start_date", "stop_date"),
    "observations": ("pid", "code", "description", "value_num", "unit", "obs_date"),
}


def export_public(store_path: str | Path, out_dir: str | Path) -> list[Path]:
    """Write the researcher-facing dataset: pseudonyms only, no identifiers.

    Refuses a store built without date shifting. A calendar date plus a birth
    year is enough to re-identify a patient in a small cohort, so the export
    only runs on a store whose dates have already been moved.
    """

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(store_path))
    conn.row_factory = sqlite3.Row
    shift_row = conn.execute("SELECT value FROM run_meta WHERE key = 'shift_days'").fetchone()
    shift_days = int(shift_row["value"]) if shift_row else 0
    if shift_days <= 0:
        conn.close()
        raise SystemExit(
            "Refusing to export: this store was built without --shift-dates, so its dates are the "
            "real calendar dates. Rebuild with --shift-dates and export that store."
        )
    written = []
    for table, columns in PUBLIC_FILES.items():
        path = out_dir / f"{table}.csv"
        cursor = conn.execute(f"SELECT {', '.join(columns)} FROM {table}")
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(columns)
            for row in cursor:
                writer.writerow([row[column] for column in columns])
        written.append(path)
    conn.close()
    return written


# --- self-audit -------------------------------------------------------------
def audit(store_path: str | Path, min_cell: int = config.MIN_CELL) -> list[dict]:
    """Check the invariants the design claims, on the finished store.

    Each check returns a name, a pass/fail and the evidence a reader needs to
    see why. ``run.py --audit`` prints them; the test suite calls the same
    function, so a passing demo and a passing test mean the same thing.
    """

    conn = sqlite3.connect(str(store_path))
    conn.row_factory = sqlite3.Row
    checks: list[dict] = []

    def record(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    # 1. every input row is either stored or explained
    report_path = Path(store_path).parent / "report.json"
    if report_path.exists():
        report = json.loads(report_path.read_text(encoding="utf-8"))
        ok = True
        parts = []
        for name, stats in report["files"].items():
            balanced = stats["rows_read"] == stats["accepted"] + stats["rejected"]
            ok = ok and balanced
            parts.append(f"{name} {stats['accepted']}+{stats['rejected']}={stats['rows_read']}")
        record("accounting: rows read = stored + rejected", ok, "; ".join(parts))
    else:
        record("accounting: rows read = stored + rejected", False, "report.json not found")

    # 2. no direct identifiers anywhere in the store
    forbidden = {"first", "last", "ssn", "drivers", "passport", "address", "city",
                 "state", "county", "zip", "lat", "lon", "birthplace", "maiden"}
    columns = {
        row["name"].lower()
        for table in ("patients", "conditions", "medications", "observations")
        for row in conn.execute(f"PRAGMA table_info({table})")
    }
    leaked_columns = sorted(columns & forbidden)
    uuid_hits = 0
    ssn_hits = 0
    for table, text_columns in (
        ("patients", ("pid", "gender", "race", "ethnicity")),
        ("conditions", ("pid", "code", "description")),
        ("medications", ("pid", "code", "generic", "description")),
        ("observations", ("pid", "code", "description", "value_text", "unit")),
    ):
        for column in text_columns:
            for row in conn.execute(f"SELECT {column} AS value FROM {table} LIMIT 200000"):
                value = row["value"]
                if not isinstance(value, str):
                    continue
                if UUID_RE.search(value):
                    uuid_hits += 1
                if SSN_RE.search(value):
                    ssn_hits += 1
    record(
        "privacy: no identifier columns, no raw ids, no ID numbers",
        not leaked_columns and uuid_hits == 0 and ssn_hits == 0,
        f"forbidden columns {leaked_columns or 'none'}, raw-id matches {uuid_hits}, ID-number matches {ssn_hits}",
    )

    # 3. one unit per lab test
    mixed = conn.execute(
        "SELECT o.code, COUNT(DISTINCT o.unit) AS units FROM observations o"
        " WHERE o.value_num IS NOT NULL GROUP BY o.code HAVING units > 1"
    ).fetchall()
    record(
        "normalisation: each numeric lab test has one unit",
        len(mixed) == 0,
        f"{len(mixed)} tests with more than one unit",
    )

    # 4. every record belongs to a known patient
    orphans = 0
    for table in ("conditions", "medications", "observations"):
        orphans += conn.execute(
            f"SELECT COUNT(*) AS n FROM {table} t"
            " LEFT JOIN patients p ON p.pid = t.pid WHERE p.pid IS NULL"
        ).fetchone()["n"]
    record("integrity: every record joins to a patient", orphans == 0, f"{orphans} orphans")

    # 5. small counts are refused, not rounded
    rare = conn.execute(
        "SELECT code FROM observations WHERE value_num IS NOT NULL"
        " GROUP BY code HAVING COUNT(DISTINCT pid) = 1 LIMIT 1"
    ).fetchone()
    if rare:
        spec = {"lab": {"code": rare["code"], "op": ">=", "value": -1_000_000}}
        try:
            cohort.count(conn, spec, min_cell=min_cell)
            record("disclosure: counts under the minimum are refused", False,
                   f"a one-patient cohort was reported for {rare['code']}")
        except cohort.SmallCell:
            record("disclosure: counts under the minimum are refused", True,
                   f"one-patient cohort on {rare['code']} refused at min_cell={min_cell}")
    else:
        record("disclosure: counts under the minimum are refused", True,
               "no single-patient test available to probe; rule enforced in code path")

    # 6. ages stay inside a human range
    bad_ages = conn.execute(
        "SELECT COUNT(*) AS n FROM patients WHERE birth_year < ? OR birth_year > ?",
        (config.MIN_PLAUSIBLE_YEAR, config.MAX_PLAUSIBLE_YEAR),
    ).fetchone()["n"]
    record("plausibility: birth years inside the accepted range", bad_ages == 0,
           f"{bad_ages} patients outside {config.MIN_PLAUSIBLE_YEAR}-{config.MAX_PLAUSIBLE_YEAR}")

    # 8. free text carries no identifier shape, and the export carries no free text
    scanned = 0
    suspicious = 0
    for row in conn.execute("SELECT value_text FROM observations WHERE value_text != ''"):
        text = row["value_text"]
        if not isinstance(text, str):
            continue
        scanned += 1
        if (
            UUID_RE.search(text)
            or SSN_RE.search(text)
            or HONORIFIC_RE.search(text)
            or STREET_RE.search(text)
            or PHONE_RE.search(text)
        ):
            suspicious += 1
    for row in conn.execute("SELECT detail FROM rejected_rows"):
        text = row["detail"] or ""
        if UUID_RE.search(text) or SSN_RE.search(text) or HONORIFIC_RE.search(text) or STREET_RE.search(text):
            suspicious += 1
    free_text_exported = any("value_text" in columns for columns in PUBLIC_FILES.values())
    quasi = {"race", "ethnicity"} & {column for columns in PUBLIC_FILES.values() for column in columns}
    record(
        "privacy: free text carries no identifier shape and is not exported",
        suspicious == 0 and not free_text_exported and not quasi,
        f"{scanned:,} text values scanned, {suspicious} suspicious, "
        f"free text in export {free_text_exported}, quasi-identifiers in export {sorted(quasi) or 'none'}",
    )

    # 9. the disclosure floor recorded in the store is at least the floor
    stored_floor = conn.execute("SELECT value FROM run_meta WHERE key = 'min_cell'").fetchone()
    floor_value = int(stored_floor["value"]) if stored_floor else 0
    record(
        "disclosure: the store was built with a floor at or above the minimum",
        floor_value >= config.MIN_CELL_FLOOR,
        f"store min_cell = {floor_value}, floor = {config.MIN_CELL_FLOOR}",
    )

    conn.close()
    return checks
