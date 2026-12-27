"""Field-level normalisation rules.

Each rule is a named function so the report and the design note can point at
the exact code that made a decision, and so a test can pin its behaviour.
"""

from __future__ import annotations

import re

# --- drug names -------------------------------------------------------------
# Medication descriptions in this data are RxNorm clinical drug strings such as
# "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet". The
# generic ingredient is the part before the strength, with the salt and the
# release/form words removed. Combination products are split on "/" and each
# ingredient is normalised on its own.

_DOSE_RE = re.compile(r"\b\d+(?:\.\d+)?\s*(?:mg|ml|mcg|g|iu|units?|meq|%)\b.*$", re.I)
_LEAD_MARKER_RE = re.compile(r"^(?:\d+\s*hr\s+)+", re.I)
_SALT_WORDS = (
    "hydrochloride",
    "hcl",
    "hydrobromide",
    "sodium",
    "potassium",
    "calcium",
    "magnesium",
    "succinate",
    "tartrate",
    "fumarate",
    "maleate",
    "besylate",
    "mesylate",
    "citrate",
    "sulfate",
    "phosphate",
    "acetate",
    "dihydrate",
    "monohydrate",
    "anhydrous",
)
_FORM_WORDS = (
    "tablet",
    "tablets",
    "capsule",
    "capsules",
    "solution",
    "suspension",
    "injection",
    "injectable",
    "cream",
    "ointment",
    "patch",
    "spray",
    "inhaler",
    "powder",
    "granules",
    "film",
    "gel",
    "drops",
    "syrup",
    "suppository",
    "emulsion",
    "liquid",
    "oral",
    "extended",
    "release",
    "delayed",
    "immediate",
    "er",
    "xr",
    "sr",
    "hr",
    "topical",
    "ophthalmic",
    "nasal",
)
# A few strings keep a number that belongs to the name (vitamin B12), so they
# are mapped by hand rather than by the generic rule.
_OVERRIDES = {
    "vitamin b 12": "vitamin b12",
    "vitamin b 6": "vitamin b6",
    "vitamin d 2": "vitamin d2",
    "vitamin d 3": "vitamin d3",
    "vitamin k 1": "vitamin k1",
}


def _ingredient(part: str) -> str:
    text = part.strip().lower()
    text = _LEAD_MARKER_RE.sub("", text)
    match = _DOSE_RE.search(text)
    if match:
        text = text[: match.start()]
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", text) if tok]
    tokens = [tok for tok in tokens if tok not in _SALT_WORDS and tok not in _FORM_WORDS]
    name = " ".join(tokens).strip()
    return _OVERRIDES.get(name, name)


def generic_drug(description: str) -> tuple[str, bool]:
    """Return ``(generic name, mapped)``.

    ``mapped`` is False when the rule found nothing usable, in which case the
    cleaned original is returned and the caller counts it as unmapped rather
    than pretending it succeeded.
    """

    if not description or not description.strip():
        return "", False
    parts = [p for p in description.split("/") if p.strip()]
    names = [_ingredient(p) for p in parts]
    names = [n for n in names if n]
    if not names:
        cleaned = re.sub(r"\s+", " ", description.strip().lower())
        return cleaned, False
    return " + ".join(names), True


# --- units ------------------------------------------------------------------
# One unit per lab test. The canonical unit is either stated below for codes we
# know to appear in more than one unit, or taken as the unit most rows of that
# code already use. Values in another unit are converted only when the
# conversion is exact and documented; otherwise the row is rejected and the
# reason recorded.

# code -> {unit seen: (canonical unit, factor, offset)}; converted = value*factor + offset
UNIT_CONVERSIONS: dict[str, dict[str, tuple[str, float, float]]] = {
    # HbA1c: IFCC (mmol/mol) to NGSP/DCCT (%). NGSP master equation.
    "4548-4": {"mmol/mol": ("%", 0.09148, 2.152)},
    # Globulin: 1 g/dL = 10 g/L.
    "10834-0": {"g/dL": ("g/L", 10.0, 0.0)},
    # Enzyme activities reported as U/L or [iU]/L: same unit, different spelling.
    "1742-6": {"[iU]/L": ("U/L", 1.0, 0.0)},
    "1920-8": {"[iU]/L": ("U/L", 1.0, 0.0)},
    "6768-6": {"[iU]/L": ("U/L", 1.0, 0.0)},
}


def canonical_unit(code: str, unit_counts: dict[str, int]) -> str:
    """Pick the one unit a lab test is reported in.

    A stated canonical unit wins. Otherwise the unit the most rows already use
    wins, so the rule follows the data instead of a guess.
    """

    known = UNIT_CONVERSIONS.get(code)
    if known:
        targets = {target[0] for target in known.values()}
        if len(targets) == 1:
            return targets.pop()
    if not unit_counts:
        return ""
    return max(unit_counts.items(), key=lambda item: (item[1], item[0]))[0]


def convert_value(
    code: str, value: float, unit: str, canonical: str
) -> tuple[float | None, bool]:
    """Convert one value to the canonical unit.

    Returns ``(value, converted)``. ``value`` is ``None`` when the unit cannot
    be converted, and the caller rejects the row with ``unconvertible_unit``.
    """

    if unit == canonical:
        return value, False
    known = UNIT_CONVERSIONS.get(code, {}).get(unit)
    if known and known[0] == canonical:
        _, factor, offset = known
        return value * factor + offset, True
    return None, False


# --- text -------------------------------------------------------------------
_WHITESPACE_RE = re.compile(r"\s+")


def clean_text(raw: str) -> str:
    """Collapse runs of whitespace and trim. Empty stays empty."""

    if raw is None:
        return ""
    return _WHITESPACE_RE.sub(" ", raw).strip()
