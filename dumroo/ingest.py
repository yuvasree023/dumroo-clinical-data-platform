"""Stages 1 and 2: read the four CSV files, validate every row, normalise fields.

Every row that does not reach the store is written to ``rejected_rows`` with the
line number and a reason code. Nothing is dropped silently, and nothing is
corrected silently either: a value we cannot trust is rejected, a value we can
normalise is normalised and counted.

Validation order per row is fixed so a row's reason is predictable:
    column count -> required fields -> unknown patient -> date -> value -> unit
"""

from __future__ import annotations

import csv
import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from . import config, normalize, util
from .store import Store

BATCH = 5000


@dataclass
class FileStats:
    """Per-file accounting: what came in, what stayed, what was refused."""

    rows_read: int = 0
    inserted: int = 0
    duplicates: int = 0
    rejected: int = 0
    flagged: int = 0

    @property
    def accepted(self) -> int:
        return self.inserted - self.duplicates

    def as_dict(self) -> dict:
        return {
            "rows_read": self.rows_read,
            "accepted": self.accepted,
            "rejected": self.rejected,
            "duplicates_removed": self.duplicates,
            "flagged": self.flagged,
        }


@dataclass
class Patients:
    """The bridge from the file's patient id to the published pseudonym."""

    pid: dict[str, str] = field(default_factory=dict)
    birth: dict[str, date] = field(default_factory=dict)
    death: dict[str, date] = field(default_factory=dict)
    offset: dict[str, int] = field(default_factory=dict)
    stats: FileStats = field(default_factory=FileStats)

    def shifted(self, raw_id: str, value: date) -> date:
        days = self.offset.get(raw_id, 0)
        return value + timedelta(days=days) if days else value


class _Buffer:
    """Collect rows and flush them in batches, keeping the SQL calls few."""

    def __init__(self, writer, size: int = BATCH):
        self.writer = writer
        self.size = size
        self.rows: list[tuple] = []

    def add(self, row: tuple) -> None:
        self.rows.append(row)
        if len(self.rows) >= self.size:
            self.flush()

    def flush(self) -> None:
        if self.rows:
            self.writer(self.rows)
            self.rows = []


def _dedupe_key(*parts) -> str:
    joined = "|".join("" if part is None else str(part) for part in parts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _open_csv(path: Path):
    # utf-8-sig tolerates a byte-order mark; newline="" is what the csv module wants.
    handle = open(path, newline="", encoding="utf-8-sig")
    return handle, csv.reader(handle)


def _header(reader, path: Path, required: tuple[str, ...]) -> tuple[dict[str, int], int]:
    header = next(reader, None)
    if not header:
        raise ValueError(f"{path.name} is empty")
    index = {name.strip(): position for position, name in enumerate(header)}
    for column in required:
        if column not in index:
            raise ValueError(f"{path.name} is missing the column {column!r}")
    return index, len(header)


# --- patients ---------------------------------------------------------------
def read_patients(store: Store, path: Path, salt: bytes, shift_days: int) -> Patients:
    """Load patients first: every other file is checked against this set."""

    people = Patients()
    stats = people.stats
    handle, reader = _open_csv(path)
    with handle:
        index, width = _header(reader, path, ("Id", "BIRTHDATE"))
        for line_no, row in enumerate(reader, start=2):
            stats.rows_read += 1
            if len(row) != width:
                _reject(store, stats, path.name, line_no, "bad_columns",
                        f"expected {width} columns, found {len(row)}")
                continue
            raw_id = normalize.clean_text(row[index["Id"]])
            if not raw_id:
                _reject(store, stats, path.name, line_no, "missing_field", "Id")
                continue
            birth, _ = util.parse_date(row[index["BIRTHDATE"]])
            if birth is None:
                _reject(store, stats, path.name, line_no, "bad_date", "BIRTHDATE")
                continue
            if not (config.MIN_PLAUSIBLE_YEAR <= birth.year <= config.MAX_PLAUSIBLE_YEAR):
                _reject(store, stats, path.name, line_no, "date_out_of_range",
                        f"BIRTHDATE {birth.isoformat()}")
                continue
            death = None
            if "DEATHDATE" in index and normalize.clean_text(row[index["DEATHDATE"]]):
                death, _ = util.parse_date(row[index["DEATHDATE"]])
                if death is None:
                    store.add_flags([(path.name, line_no, "bad_date", "DEATHDATE")])
                    stats.flagged += 1
            if raw_id in people.pid:
                _reject(store, stats, path.name, line_no, "duplicate_row", "patient id repeated")
                continue
            people.pid[raw_id] = util.pseudonym(salt, raw_id)
            people.birth[raw_id] = birth
            people.offset[raw_id] = (
                util.shift_offset(salt, raw_id, shift_days) if shift_days else 0
            )
            if death is not None:
                people.death[raw_id] = death
            stored_birth = people.shifted(raw_id, birth)
            store.add_patient(
                people.pid[raw_id],
                stored_birth.isoformat(),
                stored_birth.year,
                normalize.clean_text(row[index["GENDER"]]) if "GENDER" in index else "",
                normalize.clean_text(row[index["RACE"]]) if "RACE" in index else "",
                normalize.clean_text(row[index["ETHNICITY"]]) if "ETHNICITY" in index else "",
            )
            stats.inserted += 1
    store.commit()
    return people


def _reject(store: Store, stats: FileStats, source: str, line_no: int, reason: str, detail: str = "") -> None:
    store.add_rejections([(source, line_no, reason, detail)])
    stats.rejected += 1


# --- unit census ------------------------------------------------------------
def unit_census(path: Path) -> dict[str, Counter]:
    """First pass over observations: how many rows of each test use each unit.

    Needed before the rows are stored, because the unit a test is reported in
    is decided by what the file actually contains, not by a guess in the code.
    """

    census: dict[str, Counter] = defaultdict(Counter)
    handle, reader = _open_csv(path)
    with handle:
        index, _ = _header(reader, path, ("CODE", "UNITS", "TYPE"))
        code_at, unit_at, type_at = index["CODE"], index["UNITS"], index["TYPE"]
        for row in reader:
            if len(row) <= max(code_at, unit_at, type_at):
                continue
            if row[type_at].strip().lower() != "numeric":
                continue
            census[row[code_at].strip()][row[unit_at].strip()] += 1
    return census


# --- conditions -------------------------------------------------------------
def read_conditions(store: Store, path: Path, people: Patients) -> FileStats:
    stats = FileStats()
    buffer = _Buffer(store.add_conditions)
    rejects = _Buffer(store.add_rejections)
    flags = _Buffer(store.add_flags)
    handle, reader = _open_csv(path)
    with handle:
        index, width = _header(reader, path, ("START", "PATIENT", "CODE"))
        for line_no, row in enumerate(reader, start=2):
            stats.rows_read += 1
            if len(row) != width:
                _queue(rejects, stats, path.name, line_no, "bad_columns",
                       f"expected {width} columns, found {len(row)}")
                continue
            raw_id = normalize.clean_text(row[index["PATIENT"]])
            code = normalize.clean_text(row[index["CODE"]])
            if not raw_id:
                _queue(rejects, stats, path.name, line_no, "missing_field", "PATIENT")
                continue
            if not code:
                _queue(rejects, stats, path.name, line_no, "missing_field", "CODE")
                continue
            if raw_id not in people.pid:
                _queue(rejects, stats, path.name, line_no, "unknown_patient",
                       "PATIENT not in patients.csv")
                continue
            start, _ = util.parse_date(row[index["START"]])
            if start is None:
                _queue(rejects, stats, path.name, line_no, "bad_date", "START")
                continue
            if not (config.MIN_PLAUSIBLE_YEAR <= start.year <= config.MAX_PLAUSIBLE_YEAR):
                _queue(rejects, stats, path.name, line_no, "date_out_of_range",
                       f"START {start.isoformat()}")
                continue
            if start < people.birth[raw_id]:
                _queue(rejects, stats, path.name, line_no, "event_before_birth", "START")
                continue
            if raw_id in people.death and start > people.death[raw_id]:
                _queue(rejects, stats, path.name, line_no, "event_after_death", "START")
                continue
            stop = None
            raw_stop = row[index["STOP"]] if "STOP" in index else ""
            if normalize.clean_text(raw_stop):
                stop, _ = util.parse_date(raw_stop)
                if stop is None:
                    _queue(rejects, stats, path.name, line_no, "bad_date", "STOP")
                    continue
                if stop < start:
                    flags.add((path.name, line_no, "stop_before_start", "STOP cleared"))
                    stats.flagged += 1
                    stop = None
            description = normalize.clean_text(row[index["DESCRIPTION"]]) if "DESCRIPTION" in index else ""
            start_stored = people.shifted(raw_id, start)
            stop_stored = people.shifted(raw_id, stop) if stop else None
            pid = people.pid[raw_id]
            buffer.add((
                pid, code, description,
                start_stored.isoformat(),
                stop_stored.isoformat() if stop_stored else "",
                line_no,
                _dedupe_key(pid, code, start_stored, stop_stored, description),
            ))
            stats.inserted += 1
    buffer.flush()
    rejects.flush()
    flags.flush()
    store.commit()
    return stats


# --- medications ------------------------------------------------------------
def read_medications(store: Store, path: Path, people: Patients) -> FileStats:
    stats = FileStats()
    buffer = _Buffer(store.add_medications)
    rejects = _Buffer(store.add_rejections)
    flags = _Buffer(store.add_flags)
    handle, reader = _open_csv(path)
    with handle:
        index, width = _header(reader, path, ("START", "PATIENT", "DESCRIPTION"))
        for line_no, row in enumerate(reader, start=2):
            stats.rows_read += 1
            if len(row) != width:
                _queue(rejects, stats, path.name, line_no, "bad_columns",
                       f"expected {width} columns, found {len(row)}")
                continue
            raw_id = normalize.clean_text(row[index["PATIENT"]])
            description = normalize.clean_text(row[index["DESCRIPTION"]])
            if not raw_id:
                _queue(rejects, stats, path.name, line_no, "missing_field", "PATIENT")
                continue
            if not description:
                _queue(rejects, stats, path.name, line_no, "missing_field", "DESCRIPTION")
                continue
            if raw_id not in people.pid:
                _queue(rejects, stats, path.name, line_no, "unknown_patient",
                       "PATIENT not in patients.csv")
                continue
            start, _ = util.parse_date(row[index["START"]])
            if start is None:
                _queue(rejects, stats, path.name, line_no, "bad_date", "START")
                continue
            if not (config.MIN_PLAUSIBLE_YEAR <= start.year <= config.MAX_PLAUSIBLE_YEAR):
                _queue(rejects, stats, path.name, line_no, "date_out_of_range",
                       f"START {start.isoformat()}")
                continue
            if start < people.birth[raw_id]:
                _queue(rejects, stats, path.name, line_no, "event_before_birth", "START")
                continue
            if raw_id in people.death and start > people.death[raw_id]:
                _queue(rejects, stats, path.name, line_no, "event_after_death", "START")
                continue
            stop = None
            raw_stop = row[index["STOP"]] if "STOP" in index else ""
            if normalize.clean_text(raw_stop):
                stop, _ = util.parse_date(raw_stop)
                if stop is None:
                    _queue(rejects, stats, path.name, line_no, "bad_date", "STOP")
                    continue
                if stop < start:
                    flags.add((path.name, line_no, "stop_before_start", "STOP cleared"))
                    stats.flagged += 1
                    stop = None
            generic, mapped = normalize.generic_drug(description)
            if not mapped:
                flags.add((path.name, line_no, "drug_name_unmapped", description[:120]))
                stats.flagged += 1
            code = normalize.clean_text(row[index["CODE"]]) if "CODE" in index else ""
            start_stored = people.shifted(raw_id, start)
            stop_stored = people.shifted(raw_id, stop) if stop else None
            pid = people.pid[raw_id]
            buffer.add((
                pid, code, generic, description,
                start_stored.isoformat(),
                stop_stored.isoformat() if stop_stored else "",
                line_no,
                _dedupe_key(pid, code, generic, start_stored, stop_stored, description),
            ))
            stats.inserted += 1
    buffer.flush()
    rejects.flush()
    flags.flush()
    store.commit()
    return stats


# --- observations -----------------------------------------------------------
def read_observations(
    store: Store, path: Path, people: Patients, census: dict[str, Counter]
) -> FileStats:
    stats = FileStats()
    buffer = _Buffer(store.add_observations)
    rejects = _Buffer(store.add_rejections)
    canonical = {code: normalize.canonical_unit(code, dict(counts)) for code, counts in census.items()}
    converted: Counter = Counter()
    unit_rejected: Counter = Counter()

    handle, reader = _open_csv(path)
    with handle:
        index, width = _header(
            reader, path, ("DATE", "PATIENT", "CODE", "VALUE", "UNITS", "TYPE")
        )
        date_at = index["DATE"]
        patient_at = index["PATIENT"]
        code_at = index["CODE"]
        value_at = index["VALUE"]
        unit_at = index["UNITS"]
        type_at = index["TYPE"]
        description_at = index.get("DESCRIPTION")
        for line_no, row in enumerate(reader, start=2):
            stats.rows_read += 1
            if len(row) != width:
                _queue(rejects, stats, path.name, line_no, "bad_columns",
                       f"expected {width} columns, found {len(row)}")
                continue
            raw_id = normalize.clean_text(row[patient_at])
            code = normalize.clean_text(row[code_at])
            kind = normalize.clean_text(row[type_at]).lower()
            if not raw_id:
                _queue(rejects, stats, path.name, line_no, "missing_field", "PATIENT")
                continue
            if not code:
                _queue(rejects, stats, path.name, line_no, "missing_field", "CODE")
                continue
            if raw_id not in people.pid:
                _queue(rejects, stats, path.name, line_no, "unknown_patient",
                       "PATIENT not in patients.csv")
                continue
            obs_date, _ = util.parse_date(row[date_at])
            if obs_date is None:
                _queue(rejects, stats, path.name, line_no, "bad_date", "DATE")
                continue
            if not (config.MIN_PLAUSIBLE_YEAR <= obs_date.year <= config.MAX_PLAUSIBLE_YEAR):
                _queue(rejects, stats, path.name, line_no, "date_out_of_range",
                       f"DATE {obs_date.isoformat()}")
                continue
            if obs_date < people.birth[raw_id]:
                _queue(rejects, stats, path.name, line_no, "event_before_birth", "DATE")
                continue
            if raw_id in people.death and obs_date > people.death[raw_id]:
                _queue(rejects, stats, path.name, line_no, "event_after_death", "DATE")
                continue

            raw_value = normalize.clean_text(row[value_at])
            unit = normalize.clean_text(row[unit_at])
            value_num = None
            value_text = ""
            if kind == "numeric":
                if not raw_value:
                    _queue(rejects, stats, path.name, line_no, "missing_field", "VALUE")
                    continue
                try:
                    value_num = float(raw_value)
                except ValueError:
                    # The value itself may be free text that names somebody, so
                    # the ledger records its shape, not its contents.
                    _queue(rejects, stats, path.name, line_no, "bad_value",
                           f"non-numeric, {len(raw_value)} chars")
                    continue
                if abs(value_num) > config.MAX_PLAUSIBLE_VALUE:
                    _queue(rejects, stats, path.name, line_no, "value_out_of_range",
                           f"outside the plausible range, {len(raw_value)} chars")
                    continue
                if not unit:
                    _queue(rejects, stats, path.name, line_no, "missing_unit", code)
                    continue
                target = canonical.get(code, unit)
                converted_value, was_converted = normalize.convert_value(code, value_num, unit, target)
                if converted_value is None:
                    unit_rejected[code] += 1
                    _queue(rejects, stats, path.name, line_no, "unconvertible_unit",
                           f"{code} {unit} -> {target}")
                    continue
                if was_converted:
                    converted[code] += 1
                value_num = converted_value
                unit = target
            else:
                value_text = raw_value

            description = normalize.clean_text(row[description_at]) if description_at is not None else ""
            obs_stored = people.shifted(raw_id, obs_date)
            pid = people.pid[raw_id]
            buffer.add((
                pid, code, description, value_num, value_text, unit,
                obs_stored.isoformat(),
                line_no,
                _dedupe_key(pid, code, obs_stored, value_num, value_text, unit),
            ))
            stats.inserted += 1
    buffer.flush()
    rejects.flush()
    for code, target in canonical.items():
        store.set_unit_map(code, target, converted.get(code, 0), unit_rejected.get(code, 0))
    store.commit()
    return stats


def _queue(rejects: _Buffer, stats: FileStats, source: str, line_no: int, reason: str, detail: str = "") -> None:
    rejects.add((source, line_no, reason, detail))
    stats.rejected += 1


def file_manifest(paths: list[Path]) -> dict:
    """SHA-256 and size of each input file, so a run can be tied to its data."""

    manifest = {}
    for path in paths:
        digest = hashlib.sha256()
        size = 0
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
        manifest[path.name] = {"sha256": digest.hexdigest(), "bytes": size}
    return manifest
