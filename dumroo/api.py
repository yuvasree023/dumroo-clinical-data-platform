"""A small JSON API over the store.

Standard library only: the platform has to run on a laptop with nothing
installed, and a live demo must not depend on a package index being reachable.
The surface is deliberately narrow, and every response is either an aggregate
or a metadata row. There is no endpoint that returns a patient record, and no
endpoint takes a patient identifier.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import cohort, config, ui, util

ROUTES_GET = (
    "/",
    "/healthz",
    "/meta",
    "/rejections",
    "/ingest",
    "/units",
    "/queries",
    "/research/metformin-hba1c",
)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class Handler(BaseHTTPRequestHandler):
    server_version = "coherent-clinical/" + config.SCHEMA_VERSION
    db_path = ""
    report_path = "out/report.json"
    min_cell = config.MIN_CELL

    # -- plumbing ----------------------------------------------------------
    def log_message(self, fmt, *args):  # keep the console clean for the demo
        return

    def _connect(self, writable: bool = False) -> sqlite3.Connection:
        mode = "rw" if writable else "ro"
        conn = sqlite3.connect(f"file:{self.db_path}?mode={mode}", uri=True, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _html(self, status: int, page: str) -> None:
        body = page.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            raise ApiError(400, "bad_request", "Send a JSON object as the request body.")
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError(400, "bad_request", "The request body is not valid JSON.") from None
        if not isinstance(payload, dict):
            raise ApiError(400, "bad_request", "The request body must be a JSON object.")
        return payload

    # -- routing -----------------------------------------------------------
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)
        try:
            if path == "/":
                self._html(200, ui.PAGE)
            elif path == "/healthz":
                self._json(200, {"status": "ok", "schema_version": config.SCHEMA_VERSION})
            elif path == "/meta":
                self._json(200, self._meta())
            elif path == "/rejections":
                self._json(200, self._rejections())
            elif path == "/ingest":
                self._json(200, ui.ingest_payload(self.report_path))
            elif path == "/units":
                self._json(200, self._units())
            elif path == "/queries":
                limit = int((query.get("limit") or ["20"])[0])
                self._json(200, {"queries": self._recent_queries(max(1, min(limit, 200)))})
            elif path == "/research/metformin-hba1c":
                self._json(200, self._research())
            elif path in ROUTES_GET:
                self._json(405, {"error": "method_not_allowed", "message": "Use POST here."})
            else:
                raise ApiError(404, "not_found", f"No route for {path}.")
        except ApiError as error:
            self._json(error.status, {"error": error.code, "message": error.message})
        except Exception as error:  # noqa: BLE001 - never leak a traceback to a caller
            self._json(500, {"error": "internal_error", "message": str(error)})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        try:
            if path not in ("/cohort/count", "/cohort/explain"):
                raise ApiError(404, "not_found", f"No route for {path}.")
            spec = self._body()
            self._json(200, self._cohort(path, spec))
        except ApiError as error:
            self._json(error.status, {"error": error.code, "message": error.message})
        except cohort.QueryError as error:
            self._json(400, {"error": "invalid_query", "message": str(error)})
        except cohort.SmallCell as error:
            self._json(403, {
                "error": "small_cell_suppressed",
                "message": str(error),
                "min_cell": error.min_cell,
            })
        except Exception as error:  # noqa: BLE001
            self._json(500, {"error": "internal_error", "message": str(error)})

    # -- handlers ----------------------------------------------------------
    def _cohort(self, path: str, spec: dict) -> dict:
        conn = self._connect()
        try:
            if path == "/cohort/count":
                result = cohort.count(conn, spec, min_cell=self.min_cell)
                result["endpoint"] = "/cohort/count"
                outcome = result.get("count")
            else:
                result = cohort.explain(conn, spec, min_cell=self.min_cell)
                result["endpoint"] = "/cohort/explain"
                outcome = result.get("final")
        except cohort.SmallCell:
            # A refusal is a query too, and the log is what makes a run of
            # overlapping queries reviewable. Log it before the error leaves.
            self._log(path, spec, None, True)
            raise
        finally:
            conn.close()
        self._log(path, spec, outcome, bool(result.get("suppressed", False)))
        return result

    def _research(self) -> dict:
        conn = self._connect()
        try:
            result = cohort.research_question(conn, min_cell=self.min_cell)
        finally:
            conn.close()
        self._log("/research/metformin-hba1c", {"named_question": True}, result.get("count"), False)
        return result

    def _meta(self) -> dict:
        conn = self._connect()
        try:
            counts = {
                table: conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
                for table in ("patients", "conditions", "medications", "observations")
            }
            meta = {row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM run_meta")}
        finally:
            conn.close()
        return {
            "app": config.APP_NAME,
            "schema_version": meta.get("schema_version", config.SCHEMA_VERSION),
            "built_at": meta.get("created_at"),
            "counts": counts,
            "min_cell": int(meta.get("min_cell", self.min_cell)),
            "date_shift_days": int(meta.get("shift_days", 0)),
            "salt_id": meta.get("salt_id"),
            "disclosure_rule": (
                f"Counts below {self.min_cell} patients are refused. Responses contain "
                "aggregates only; no endpoint returns a patient record."
            ),
            "endpoints": {
                "GET": list(ROUTES_GET),
                "POST": ["/cohort/count", "/cohort/explain"],
            },
        }

    def _rejections(self) -> dict:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT source, reason, COUNT(*) AS n FROM rejected_rows"
                " GROUP BY source, reason ORDER BY source, n DESC"
            ).fetchall()
            total = conn.execute("SELECT COUNT(*) AS n FROM rejected_rows").fetchone()["n"]
        finally:
            conn.close()
        return {"total_rejected": total, "by_file_and_reason": [dict(row) for row in rows]}

    def _units(self) -> dict:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT code, canonical_unit, converted_rows, rejected_rows FROM unit_map ORDER BY code"
            ).fetchall()
        finally:
            conn.close()
        return {"lab_tests": [dict(row) for row in rows]}

    def _recent_queries(self, limit: int) -> list[dict]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT ts, endpoint, params, result, suppressed FROM query_log"
                " ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        finally:
            conn.close()
        return [dict(row) for row in rows]

    def _log(self, endpoint: str, spec: dict, result, suppressed: bool) -> None:
        conn = self._connect(writable=True)
        try:
            conn.execute(
                "INSERT INTO query_log (ts, endpoint, params, result, suppressed) VALUES (?, ?, ?, ?, ?)",
                (util.utc_now(), endpoint, json.dumps(spec, sort_keys=True), result, 1 if suppressed else 0),
            )
            conn.commit()
        finally:
            conn.close()


def _checked_min_cell(min_cell: int) -> int:
    """The disclosure floor is not a tunable. Refuse anything below it."""

    if not isinstance(min_cell, int) or min_cell < config.MIN_CELL_FLOOR:
        raise SystemExit(
            f"min_cell must be at least {config.MIN_CELL_FLOOR}; "
            f"{min_cell!r} would switch the protection off."
        )
    return min_cell


def serve(
    db_path: str,
    host: str = "127.0.0.1",
    port: int = 8000,
    min_cell: int = config.MIN_CELL,
    report_path: str | None = None,
) -> None:
    min_cell = _checked_min_cell(min_cell)
    Handler.db_path = str(db_path)
    Handler.report_path = str(report_path or Path(db_path).parent / "report.json")
    Handler.min_cell = min_cell
    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"listening on http://{host}:{port}  (store: {db_path}, min_cell: {min_cell})", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped", flush=True)
    finally:
        httpd.server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve the cohort API over a built store.")
    parser.add_argument("--db", default="out/store.sqlite", help="path to store.sqlite")
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default: localhost only)")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--min-cell", type=int, default=config.MIN_CELL)
    parser.add_argument("--report", default=None, help="build report for the ingest ledger")
    args = parser.parse_args(argv)
    serve(args.db, args.host, args.port, _checked_min_cell(args.min_cell), args.report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
