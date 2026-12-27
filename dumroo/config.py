"""Constants for the Coherent clinical platform.

Everything here describes the data or the platform's own rules. No patient
identifier and no expected answer appears in the code: the research question
is expressed as a filter over codes and thresholds, and the number is computed
from whatever folder the pipeline is pointed at.
"""

from __future__ import annotations

SCHEMA_VERSION = "1.0"
APP_NAME = "coherent-clinical-platform"

# --- files the pipeline expects ---------------------------------------------
PATIENTS_FILE = "patients.csv"
CONDITIONS_FILE = "conditions.csv"
MEDICATIONS_FILE = "medications.csv"
OBSERVATIONS_FILE = "observations.csv"
REQUIRED_FILES = (
    PATIENTS_FILE,
    CONDITIONS_FILE,
    MEDICATIONS_FILE,
    OBSERVATIONS_FILE,
)

# --- privacy and disclosure -------------------------------------------------
MIN_CELL = 10  # smallest patient count the platform will ever report
MIN_CELL_FLOOR = 10  # the entry points refuse anything lower; this is not tunable
DEFAULT_DATE_SHIFT_DAYS = 365  # half-width of the per-patient shift window

# --- plausibility bounds (used to reject, never to correct) -----------------
MIN_PLAUSIBLE_YEAR = 1900
MAX_PLAUSIBLE_YEAR = 2100
MAX_PLAUSIBLE_AGE = 120
MAX_PLAUSIBLE_VALUE = 1_000_000.0

# --- the built-in research question, as data facts --------------------------
SNOMED_TYPE2_DIABETES = "44054006"
LOINC_HBA1C = "4548-4"
HBA1C_THRESHOLD_PCT = 5.7
METFORMIN_GENERIC = "metformin"
MIN_AGE_AT_START = 18

# --- the built-in research question, as a query spec ------------------------
RESEARCH_QUESTION = {
    "title": (
        "Patients aged 18 or over at their first metformin start, with type 2 "
        "diabetes, who had at least one HbA1c above 5.7% on a later calendar day"
    ),
    "spec": {
        "diagnosis": [SNOMED_TYPE2_DIABETES],
        "drug": METFORMIN_GENERIC,
        "age_min": MIN_AGE_AT_START,
        "age_at": "drug_start",
        "lab": {
            "code": LOINC_HBA1C,
            "op": ">",
            "value": HBA1C_THRESHOLD_PCT,
            "after_drug_start": True,
        },
    },
}
