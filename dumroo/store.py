"""The one store: a single SQLite file with the cleaned data and the audit trail.

SQLite is used because it is in the Python standard library, keeps the whole
platform to one file that fits on a laptop, and answers the cohort queries in
milliseconds. Nothing here stores a name, an address, an ID number or an
original patient identifier.

Rows are written in batches and duplicates are removed in SQL after the load.
That keeps a full run on 1.5 million observations inside a couple of minutes on
a laptop, and it still lets every removed duplicate be reported with the line
number it came from, which a plain ``INSERT OR IGNORE`` cannot do.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA cache_size = -64000;

CREATE TABLE IF NOT EXISTS patients (
    pid         TEXT PRIMARY KEY,
    birth_date  TEXT NOT NULL,
    birth_year  INTEGER NOT NULL,
    gender      TEXT,
    race        TEXT,
    ethnicity   TEXT
);

CREATE TABLE IF NOT EXISTS conditions (
    id          INTEGER PRIMARY KEY,
    pid         TEXT NOT NULL,
    code        TEXT NOT NULL,
    description TEXT,
    start_date  TEXT NOT NULL,
    stop_date   TEXT NOT NULL DEFAULT '',
    src_line    INTEGER NOT NULL,
    dedupe_key  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS medications (
    id          INTEGER PRIMARY KEY,
    pid         TEXT NOT NULL,
    code        TEXT,
    generic     TEXT NOT NULL,
    description TEXT,
    start_date  TEXT NOT NULL,
    stop_date   TEXT NOT NULL DEFAULT '',
    src_line    INTEGER NOT NULL,
    dedupe_key  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS observations (
    id          INTEGER PRIMARY KEY,
    pid         TEXT NOT NULL,
    code        TEXT NOT NULL,
    description TEXT,
    value_num   REAL,
    value_text  TEXT,
    unit        TEXT,
    obs_date    TEXT NOT NULL,
    src_line    INTEGER NOT NULL,
    dedupe_key  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rejected_rows (
    id      INTEGER PRIMARY KEY,
    source  TEXT NOT NULL,
    line_no INTEGER NOT NULL,
    reason  TEXT NOT NULL,
    detail  TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS flagged_rows (
    id      INTEGER PRIMARY KEY,
    source  TEXT NOT NULL,
    line_no INTEGER NOT NULL,
    flag    TEXT NOT NULL,
    detail  TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS unit_map (
    code            TEXT PRIMARY KEY,
    canonical_unit  TEXT NOT NULL,
    converted_rows  INTEGER NOT NULL DEFAULT 0,
    rejected_rows   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS run_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS query_log (
    id         INTEGER PRIMARY KEY,
    ts         TEXT NOT NULL,
    endpoint   TEXT NOT NULL,
    params     TEXT NOT NULL,
    result     INTEGER,
    suppressed INTEGER NOT NULL DEFAULT 0
);
"""

POST_LOAD = """
CREATE UNIQUE INDEX IF NOT EXISTS ux_conditions_key  ON conditions(dedupe_key);
CREATE UNIQUE INDEX IF NOT EXISTS ux_medications_key ON medications(dedupe_key);
CREATE UNIQUE INDEX IF NOT EXISTS ux_observations_key ON observations(dedupe_key);
CREATE INDEX IF NOT EXISTS ix_conditions_code ON conditions(code, pid);
CREATE INDEX IF NOT EXISTS ix_conditions_pid  ON conditions(pid);
CREATE INDEX IF NOT EXISTS ix_medications_generic ON medications(generic, pid);
CREATE INDEX IF NOT EXISTS ix_medications_pid     ON medications(pid);
CREATE INDEX IF NOT EXISTS ix_observations_code ON observations(code, pid);
CREATE INDEX IF NOT EXISTS ix_observations_pid  ON observations(pid);
CREATE INDEX IF NOT EXISTS ix_rejected_reason ON rejected_rows(reason);
"""

TABLES = ("patients", "conditions", "medications", "observations")


class Store:
    """Thin, explicit wrapper over the SQLite file."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    # -- lifecycle ---------------------------------------------------------
    def commit(self) -> None:
        self.conn.commit()

    def close(self) -> None:
        self.conn.commit()
        self.conn.close()

    def finish_load(self) -> None:
        """Build the indexes once the data is in, which is much faster."""

        self.conn.executescript(POST_LOAD)
        self.conn.commit()

    # -- writes ------------------------------------------------------------
    def add_patient(
        self,
        pid: str,
        birth_date: str,
        birth_year: int,
        gender: str,
        race: str,
        ethnicity: str,
    ) -> bool:
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO patients (pid, birth_date, birth_year, gender, race, ethnicity)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (pid, birth_date, birth_year, gender, race, ethnicity),
        )
        return cur.rowcount == 1

    def add_conditions(self, rows: list[tuple]) -> None:
        self.conn.executemany(
            "INSERT INTO conditions (pid, code, description, start_date, stop_date, src_line, dedupe_key)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            rows,
        )

    def add_medications(self, rows: list[tuple]) -> None:
        self.conn.executemany(
            "INSERT INTO medications"
            " (pid, code, generic, description, start_date, stop_date, src_line, dedupe_key)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )

    def add_observations(self, rows: list[tuple]) -> None:
        self.conn.executemany(
            "INSERT INTO observations"
            " (pid, code, description, value_num, value_text, unit, obs_date, src_line, dedupe_key)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )

    def add_rejections(self, rows: list[tuple]) -> None:
        if rows:
            self.conn.executemany(
                "INSERT INTO rejected_rows (source, line_no, reason, detail) VALUES (?, ?, ?, ?)",
                rows,
            )

    def add_flags(self, rows: list[tuple]) -> None:
        if rows:
            self.conn.executemany(
                "INSERT INTO flagged_rows (source, line_no, flag, detail) VALUES (?, ?, ?, ?)",
                rows,
            )

    def remove_duplicates(self, table: str, source: str) -> int:
        """Keep the first row of each identical clinical fact, report the rest.

        Duplicates are decided on the stored clinical fields only: the encounter
        id and the cost columns are not part of the store, so two rows that agree
        on everything a researcher can see are the same fact.
        """

        if table not in TABLES:
            raise ValueError(f"unknown table {table!r}")
        cur = self.conn.execute(
            f"SELECT id, src_line FROM {table} WHERE id NOT IN"
            f" (SELECT MIN(id) FROM {table} GROUP BY dedupe_key)"
        )
        duplicates = cur.fetchall()
        if duplicates:
            self.conn.executemany(
                "INSERT INTO rejected_rows (source, line_no, reason, detail)"
                " VALUES (?, ?, 'duplicate_row', 'identical clinical fields')",
                [(source, row["src_line"]) for row in duplicates],
            )
            self.conn.execute(
                f"DELETE FROM {table} WHERE id NOT IN"
                f" (SELECT MIN(id) FROM {table} GROUP BY dedupe_key)"
            )
        return len(duplicates)

    def set_unit_map(
        self, code: str, canonical: str, converted: int = 0, rejected: int = 0
    ) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO unit_map (code, canonical_unit, converted_rows, rejected_rows)"
            " VALUES (?, ?, ?, ?)",
            (code, canonical, converted, rejected),
        )

    def set_meta(self, key: str, value) -> None:
        if not isinstance(value, str):
            value = json.dumps(value, sort_keys=True)
        self.conn.execute(
            "INSERT OR REPLACE INTO run_meta (key, value) VALUES (?, ?)", (key, value)
        )

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM run_meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def log_query(self, ts: str, endpoint: str, params: dict, result: int | None, suppressed: bool) -> None:
        self.conn.execute(
            "INSERT INTO query_log (ts, endpoint, params, result, suppressed) VALUES (?, ?, ?, ?, ?)",
            (ts, endpoint, json.dumps(params, sort_keys=True), result, 1 if suppressed else 0),
        )

    # -- reads -------------------------------------------------------------
    def count(self, table: str) -> int:
        if table not in TABLES:
            raise ValueError(f"unknown table {table!r}")
        return self.conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]

    def rejected_count(self, source: str) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) AS n FROM rejected_rows WHERE source = ?", (source,)
        ).fetchone()["n"]

    def rejection_summary(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT source, reason, COUNT(*) AS n FROM rejected_rows"
            " GROUP BY source, reason ORDER BY source, n DESC"
        ).fetchall()
        return [dict(row) for row in rows]

    def flag_summary(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT source, flag, COUNT(*) AS n FROM flagged_rows"
            " GROUP BY source, flag ORDER BY source, n DESC"
        ).fetchall()
        return [dict(row) for row in rows]

    def unit_rows(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT code, canonical_unit, converted_rows, rejected_rows FROM unit_map ORDER BY code"
        ).fetchall()
        return [dict(row) for row in rows]

    def recent_queries(self, limit: int = 50) -> list[dict]:
        rows = self.conn.execute(
            "SELECT ts, endpoint, params, result, suppressed FROM query_log"
            " ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]
