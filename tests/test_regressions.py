"""Regression tests for the holes an external review found.

One test per finding, each one written so it fails against the code as it was
before the fix. Run with the rest:

    python -m unittest discover -s tests -p 'test_*.py'
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dumroo import api, cohort, config, pipeline  # noqa: E402
from dumroo.store import Store  # noqa: E402

STORE = ROOT / "out" / "store.sqlite"


class WaterfallCannotBeSubtracted(unittest.TestCase):
    """Finding 1: a waterfall step could publish a difference of one patient."""

    def test_a_small_difference_is_withheld(self):
        scripted = iter([100, 40, 39, 39, 20])
        original = cohort._count
        cohort._count = lambda conn, spec, up_to: next(scripted)  # type: ignore[assignment]
        try:
            funnel = cohort.explain(None, {"diagnosis": ["44054006"]}, min_cell=10)  # type: ignore[arg-type]
        finally:
            cohort._count = original  # type: ignore[assignment]

        steps = funnel["steps"]
        # 100 -> 40 is a difference of 60, both publishable.
        self.assertEqual(steps[0]["count"], 100)
        self.assertEqual(steps[1]["count"], 40)
        # 40 -> 39 is a difference of one: the later step is withheld entirely.
        self.assertIsNone(steps[2]["count"])
        self.assertIsNone(steps[2]["removed"])
        self.assertTrue(steps[2]["suppressed"])
        # The step after it keeps its count but loses its difference, because a
        # published count plus a published difference would rebuild step 3.
        self.assertEqual(steps[3]["count"], 39)
        self.assertIsNone(steps[3]["removed"])

    def test_no_published_difference_is_below_the_floor(self):
        for values in ([500, 490, 489, 480, 470], [60, 59, 20, 20, 11], [100, 91, 90, 80, 80]):
            scripted = iter(values)
            original = cohort._count
            cohort._count = lambda conn, spec, up_to: next(scripted)  # type: ignore[assignment]
            try:
                funnel = cohort.explain(None, {"diagnosis": ["44054006"]}, min_cell=10)  # type: ignore[arg-type]
            finally:
                cohort._count = original  # type: ignore[assignment]
            for step in funnel["steps"]:
                removed = step.get("removed")
                if removed is not None:
                    self.assertTrue(
                        removed == 0 or removed >= 10,
                        f"{values} published a difference of {removed} at step {step['step']}",
                    )


class RefusalsAreLogged(unittest.TestCase):
    """Finding 2: a refused query left no trace in the query log."""

    def setUp(self):
        if not STORE.exists():
            raise unittest.SkipTest("out/store.sqlite not built yet")
        api.Handler.db_path = str(STORE)
        api.Handler.min_cell = config.MIN_CELL
        self.httpd = api.ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def _post(self, payload: dict) -> tuple[int, dict]:
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/cohort/count",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_a_refused_query_is_in_the_log(self):
        status, body = self._post({"lab": {"code": "4548-4", "op": ">", "value": 9.5}})
        self.assertEqual(status, 403)
        self.assertEqual(body["error"], "small_cell_suppressed")

        conn = sqlite3.connect(str(STORE))
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT endpoint, result, suppressed, params FROM query_log ORDER BY id DESC LIMIT 1"
        ).fetchone()
        conn.close()
        self.assertIsNotNone(row, "the refusal was not logged")
        self.assertEqual(row["suppressed"], 1)
        self.assertIsNone(row["result"])
        self.assertIn("4548-4", row["params"])


class FreeTextIsNotDisclosed(unittest.TestCase):
    """Finding 3: a name in a free-text value reached the export and the ledger."""

    def test_the_export_carries_no_free_text_and_no_quasi_identifiers(self):
        observation_columns = pipeline.PUBLIC_FILES["observations"]
        self.assertNotIn("value_text", observation_columns)
        patient_columns = pipeline.PUBLIC_FILES["patients"]
        self.assertNotIn("race", patient_columns)
        self.assertNotIn("ethnicity", patient_columns)

    def test_identifier_shapes_are_recognised(self):
        for sample in (
            "Patient Mr Smith reports improvement",
            "12 Elm Street, flat 3",
            "call 98765 43210",
            "SSN 123-45-6789",
            "8b0484cd-3dbd-8b8d-1b72-a32f74a5a846",
        ):
            hit = (
                pipeline.HONORIFIC_RE.search(sample)
                or pipeline.STREET_RE.search(sample)
                or pipeline.PHONE_RE.search(sample)
                or pipeline.SSN_RE.search(sample)
                or pipeline.UUID_RE.search(sample)
            )
            self.assertIsNotNone(hit, f"not recognised as identifier-shaped: {sample!r}")

    def test_clinical_text_is_not_flagged(self):
        for sample in ("Negative", "Mild", "Body Height", "not done"):
            self.assertIsNone(pipeline.HONORIFIC_RE.search(sample))
            self.assertIsNone(pipeline.STREET_RE.search(sample))


class AgeReferenceIsAnchored(unittest.TestCase):
    """Finding 4: diagnosis_start used the earliest date of any condition."""

    def test_diagnosis_start_uses_the_queried_diagnosis(self):
        spec = cohort.validate_spec({"diagnosis": ["44054006"], "age_min": 18, "age_at": "diagnosis_start"})
        sql, params = cohort._build(spec, up_to=4)
        self.assertIn("c.code IN", sql)
        self.assertIn(":dx0", sql)
        self.assertEqual(params["dx0"], "44054006")

    def test_diagnosis_start_without_a_diagnosis_is_refused(self):
        with self.assertRaises(cohort.QueryError):
            cohort.validate_spec({"age_min": 18, "age_at": "diagnosis_start"})

    def test_drug_start_without_a_drug_is_refused(self):
        # Finding 6: this used to reach the SQL builder and return a 500.
        with self.assertRaises(cohort.QueryError):
            cohort.validate_spec({"age_min": 18, "age_at": "drug_start"})


class TheFloorCannotBeLowered(unittest.TestCase):
    """Finding 5: --min-cell 0 switched the protection off."""

    def test_the_api_refuses_a_floor_below_ten(self):
        for value in (0, 1, 9, -5):
            with self.assertRaises(SystemExit):
                api._checked_min_cell(value)
        self.assertEqual(api._checked_min_cell(10), 10)
        self.assertEqual(api._checked_min_cell(25), 25)

    def test_the_command_line_refuses_a_floor_below_ten(self):
        with self.assertRaises(SystemExit):
            sys.argv = ["run.py"]
            from run import main as run_main

            run_main(["--data", "data", "--out", "/tmp/should-not-run", "--min-cell", "0"])


class TheExportRefusesUnshiftedDates(unittest.TestCase):
    """Finding 7: the export shipped real calendar dates by default."""

    def test_export_refuses_a_store_without_date_shifting(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            store_path = Path(tmp) / "store.sqlite"
            store = Store(store_path)
            store.set_meta("shift_days", "0")
            store.set_meta("min_cell", "10")
            store.commit()
            store.close()
            with self.assertRaises(SystemExit):
                pipeline.export_public(store_path, Path(tmp) / "public")


class BadInputSuiteTakesAFolder(unittest.TestCase):
    """Finding 9: the suite read ./data even when the demo pointed elsewhere."""

    def test_the_suite_accepts_a_data_folder(self):
        result = subprocess.run(
            [sys.executable, "tests/run_bad_input_tests.py", "--help"],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn("--data", result.stdout)


if __name__ == "__main__":
    unittest.main()
