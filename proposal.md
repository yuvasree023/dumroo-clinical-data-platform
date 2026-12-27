# Mini Clinical Data Platform

**Dumroo Hackathon 2026, Problem 3.** Four raw patient CSVs in, one clean
de-identified store out, and a query API that answers cohort questions without
ever returning a patient record.

**The answer: 66 patients.** 3,539 in the store, 382 with a type 2 diabetes
diagnosis (SNOMED 44054006, any date), 215 of those with a metformin
prescription, all 215 aged 18 or over at their earliest metformin start, 66 with
an HbA1c (LOINC 4548-4) above 5.7% on a strictly later calendar day. The number
is computed from whatever folder the pipeline is pointed at; no patient id or
count is written into the code.

## Design

**Every row has a fate.** Validation runs in a fixed order per row (column
count, required fields, known patient, date, value, unit) and anything that
fails is written to a rejection ledger with its source line and a reason code.
On this data that is 18,535 rows explained rather than dropped: 14,639 lab
results in a unit with no exact conversion, 2,222 events dated after the
patient's death, 1,674 duplicate rows, 93 of them prescriptions. The run
reconciles every file (rows read = kept + rejected) and that reconciliation is
a self-audit check, so a silent drop fails the build.

**Normalisation is a set of named rules with counts.** One ISO calendar date
everywhere, timestamps reduced to the day. RxNorm descriptions reduced to the
ingredient ("24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet"
becomes `metformin`), with unmappable names flagged rather than guessed. One
unit per lab test: 40 values converted on exact, documented conversions (IFCC to
NGSP, g/dL to g/L, `[iU]/L` to `U/L`). A stop date before its start is cleared
and flagged, not used to delete a prescription whose start date still matters.

**Small numbers are not answers.** The API refuses any count under ten and says
why; the waterfall withholds any step under ten and any step whose change from
the step before is under ten, so two published numbers cannot be subtracted down
to one patient; and every query is logged, refusals included.

**Two things beyond the brief.** The *waterfall* is the answer plus its audit
trail, showing which rule removed which patients. The *date-shift mode* moves
every date of a patient by the same stable offset across all four files; the
answer stays 66, which is the proof that no step depends on absolute dates.

## Limits and what was left out

- eGFR (33914-3) arrives in mL/min and mL/min/1.73 m²; the conversion needs body
  surface area, so 14,639 rows are refused rather than merged. Any eGFR study
  needs height and weight joined in first.
- 2,222 rows after the recorded death are refused as impossible. If the death
  dates are the unreliable field, that rule should be relaxed.
- Differencing protection is partly coded, partly designed. Coded: counts under
  ten are refused; a waterfall step whose difference from the step before is
  under ten is withheld, and the step after it loses its difference, so two
  published numbers cannot be subtracted to one patient; every query is logged,
  refusals included. Designed, not coded: one researcher's queries treated as one
  disclosure problem, with a per-researcher budget and a comparison against the
  cohorts already returned. That needs a researcher session this local
  single-operator API does not have.
- No authentication: the API binds to localhost for one trusted operator. A
  warehouse, not SQLite, would be the answer for concurrent researchers.
- No UI. It adds nothing to data correctness and a lot to the surface that can
  leak a record.

## AI log

Built with an AI assistant, and the brief asks for that on the record.

**Used for:** profiling the four files before writing anything (the repeats,
blanks, mixed units and date shapes all became rules with counts); drafting the
pipeline, the cohort SQL, the API and the tests; drafting this page.

**What it got wrong, and what changed.** (1) The query builder joined the drug
cohort into every lab subquery, so a lab filter with no drug produced a 500;
found by the probe, fixed, probe kept. (2) The first loader used per-row
`INSERT OR IGNORE` and ran over two minutes before being killed; rewritten to
batch and de-duplicate in SQL, which also gave duplicates their line numbers
back, 64 seconds now. (3) eGFR's two units were treated as convertible; they are
not without body surface area, so the rule became "convert only what is exact,
refuse and count the rest". (4) A stop-before-start date was going to delete the
row; it now clears the stop and flags it, because deleting it would move a
first-metformin date. (5) FastAPI was the first API choice and was rejected: the
judge's machine should not need a package index to run the demo.

**What the review found.** An external review found nine holes and every one was
real: a waterfall that could publish a difference of one patient; refusals that
were never logged; free text that could carry a name into the export; an age
reference measured from any condition rather than the one asked about; a floor
that could be set to zero; a 500 where a 400 belonged; an export that kept
quasi-identifiers and real dates; a demo that never showed the bonus; and a test
script that ignored the folder it was given. All nine are fixed, each with a
regression test, and the answer did not move.

**Rejected:** rewriting eGFR with height and weight (a bigger join, more ways to
be wrong, not needed here); a web UI; storing the raw patient id anywhere.

## Run it

`python run.py --data ./data` builds the store and prints the answer: 66
patients, in 64 seconds, on the real files. `python -m dumroo.api --db
out/store.sqlite` serves the API. `python tests/run_bad_input_tests.py` runs the
four damaged datasets and the query probes; `python -m unittest discover -s
tests` runs the 43 unit tests. Python 3.9+, standard library only, no installs.
The answer is also checked a second way: `python tools/verify_answer.py` rebuilds
it straight from the four CSVs with nothing but the csv module, sharing no code
with the pipeline, and gets the same 66.
