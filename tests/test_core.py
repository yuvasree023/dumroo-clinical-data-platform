"""Unit tests for the rules the pipeline depends on.

    python -m unittest discover -s tests -p 'test_*.py'

These run in a second and need no data. The store-level checks at the bottom use
the built store in ``out/`` and skip themselves when it is not there.
"""

from __future__ import annotations

import sqlite3
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dumroo import cohort, config, normalize, util  # noqa: E402


class DateRules(unittest.TestCase):
    def test_calendar_date(self):
        self.assertEqual(util.parse_date("2012-05-06"), (date(2012, 5, 6), False))

    def test_timestamp_reduces_to_its_calendar_date(self):
        self.assertEqual(util.parse_date("2012-05-06T08:57:56Z"), (date(2012, 5, 6), True))

    def test_impossible_calendar_date_is_refused(self):
        self.assertEqual(util.parse_date("2024-02-31"), (None, False))

    def test_nonsense_is_refused(self):
        self.assertEqual(util.parse_date("not a date"), (None, False))
        self.assertEqual(util.parse_date(""), (None, False))

    def test_age_counts_completed_years(self):
        self.assertEqual(util.age_on(date(2000, 6, 15), date(2018, 6, 14)), 17)
        self.assertEqual(util.age_on(date(2000, 6, 15), date(2018, 6, 15)), 18)
        self.assertEqual(util.age_on(date(2000, 6, 15), date(2018, 6, 16)), 18)


class IdentifierRules(unittest.TestCase):
    def test_pseudonym_is_stable_for_a_salt(self):
        salt = b"x" * 32
        self.assertEqual(util.pseudonym(salt, "abc"), util.pseudonym(salt, "abc"))

    def test_pseudonym_changes_with_the_salt(self):
        self.assertNotEqual(util.pseudonym(b"a" * 32, "abc"), util.pseudonym(b"b" * 32, "abc"))

    def test_pseudonym_hides_the_original(self):
        value = util.pseudonym(b"s" * 32, "8b0484cd-3dbd-8b8d-1b72-a32f74a5a846")
        self.assertTrue(value.startswith("P-"))
        self.assertNotIn("8b0484", value)

    def test_shift_offset_is_stable_and_bounded(self):
        first = util.shift_offset(b"s" * 32, "abc", 365)
        self.assertEqual(first, util.shift_offset(b"s" * 32, "abc", 365))
        self.assertLessEqual(abs(first), 365)


class DrugRules(unittest.TestCase):
    def test_extended_release_product_reduces_to_its_ingredient(self):
        name, mapped = normalize.generic_drug(
            "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet"
        )
        self.assertEqual(name, "metformin")
        self.assertTrue(mapped)

    def test_salt_and_form_are_removed(self):
        name, _ = normalize.generic_drug("Amlodipine besylate 5 MG Oral Tablet")
        self.assertEqual(name, "amlodipine")

    def test_combination_product_keeps_both_ingredients(self):
        name, _ = normalize.generic_drug(
            "Metformin hydrochloride 500 MG / Sitagliptin phosphate 50 MG Oral Tablet"
        )
        self.assertEqual(name, "metformin + sitagliptin")

    def test_unmappable_description_is_reported_not_guessed(self):
        _, mapped = normalize.generic_drug("500 MG")
        self.assertFalse(mapped)


class UnitRules(unittest.TestCase):
    def test_ifcc_converts_to_ngsp(self):
        value, converted = normalize.convert_value("4548-4", 53.0, "mmol/mol", "%")
        self.assertTrue(converted)
        self.assertAlmostEqual(value, 7.00, places=2)

    def test_grams_per_litre_converts_to_grams_per_decilitre_scale(self):
        value, converted = normalize.convert_value("10834-0", 2.5, "g/dL", "g/L")
        self.assertTrue(converted)
        self.assertAlmostEqual(value, 25.0)

    def test_an_undefined_conversion_is_refused(self):
        value, converted = normalize.convert_value("4548-4", 410.0, "mg/dL", "%")
        self.assertIsNone(value)
        self.assertFalse(converted)

    def test_canonical_unit_follows_the_majority_of_the_file(self):
        self.assertEqual(normalize.canonical_unit("9999-9", {"mg/dL": 90, "mmol/L": 10}), "mg/dL")
        self.assertEqual(normalize.canonical_unit("4548-4", {"%": 5}), "%")


class FilterRules(unittest.TestCase):
    def test_unknown_key_is_an_error(self):
        with self.assertRaises(cohort.QueryError):
            cohort.validate_spec({"diagnosiss": ["44054006"]})

    def test_empty_filter_is_refused(self):
        with self.assertRaises(cohort.QueryError):
            cohort.validate_spec({})

    def test_patient_identifier_is_not_a_filter(self):
        with self.assertRaises(cohort.QueryError):
            cohort.validate_spec({"patient": "P-0000000000"})

    def test_unsupported_operator_is_refused(self):
        with self.assertRaises(cohort.QueryError):
            cohort.validate_spec({"lab": {"code": "4548-4", "op": "like", "value": 5.7}})

    def test_lab_anchored_to_a_drug_needs_the_drug(self):
        with self.assertRaises(cohort.QueryError):
            cohort.validate_spec({"lab": {"code": "4548-4", "op": ">", "value": 5.7, "after_drug_start": True}})

    def test_age_range_is_ordered(self):
        with self.assertRaises(cohort.QueryError):
            cohort.validate_spec({"age_min": 40, "age_max": 30})


class ResearchQuestion(unittest.TestCase):
    def test_the_question_is_expressed_as_a_filter(self):
        spec = cohort.validate_spec(config.RESEARCH_QUESTION["spec"])
        self.assertEqual(spec["diagnosis"], [config.SNOMED_TYPE2_DIABETES])
        self.assertEqual(spec["drug"], "metformin")
        self.assertEqual(spec["age_min"], 18)
        self.assertEqual(spec["lab"]["code"], config.LOINC_HBA1C)
        self.assertEqual(spec["lab"]["value"], 5.7)
        self.assertTrue(spec["lab"]["after_drug_start"])

    def test_no_answer_is_hardcoded(self):
        source = (ROOT / "dumroo" / "config.py").read_text(encoding="utf-8")
        self.assertNotIn("66", source)


class BuiltStore(unittest.TestCase):
    """Checks that need the real store; skipped when it has not been built."""

    @classmethod
    def setUpClass(cls):
        cls.path = ROOT / "out" / "store.sqlite"
        if not cls.path.exists():
            raise unittest.SkipTest("out/store.sqlite not built yet")
        cls.conn = sqlite3.connect(str(cls.path))
        cls.conn.row_factory = sqlite3.Row

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def test_sql_age_matches_python_age_for_every_patient(self):
        rows = self.conn.execute(
            "SELECT p.birth_date, m.first_date,"
            " CAST((CAST(strftime('%Y.%m%d', m.first_date) AS REAL) -"
            " CAST(strftime('%Y.%m%d', p.birth_date) AS REAL)) AS INTEGER) AS sql_age"
            " FROM patients p JOIN (SELECT pid, MIN(start_date) AS first_date"
            " FROM medications GROUP BY pid) m ON m.pid = p.pid"
        ).fetchall()
        self.assertTrue(rows)
        mismatches = 0
        for row in rows:
            expected = util.age_on(
                date.fromisoformat(row["birth_date"]), date.fromisoformat(row["first_date"])
            )
            if expected != row["sql_age"]:
                mismatches += 1
        self.assertEqual(mismatches, 0)

    def test_every_record_belongs_to_a_patient(self):
        for table in ("conditions", "medications", "observations"):
            orphans = self.conn.execute(
                f"SELECT COUNT(*) AS n FROM {table} t LEFT JOIN patients p"
                " ON p.pid = t.pid WHERE p.pid IS NULL"
            ).fetchone()["n"]
            self.assertEqual(orphans, 0, table)

    def test_small_counts_are_refused(self):
        with self.assertRaises(cohort.SmallCell):
            cohort.count(self.conn, {"lab": {"code": "4548-4", "op": ">", "value": 9.5}})

    def test_the_answer_is_above_the_disclosure_floor(self):
        result = cohort.count(self.conn, config.RESEARCH_QUESTION["spec"])
        self.assertGreaterEqual(result["count"], config.MIN_CELL)

    def test_waterfall_ends_where_the_count_ends(self):
        spec = config.RESEARCH_QUESTION["spec"]
        funnel = cohort.explain(self.conn, spec)
        self.assertEqual(funnel["final"], cohort.count(self.conn, spec)["count"])


if __name__ == "__main__":
    unittest.main()
