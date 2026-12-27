# Mini Clinical Data Platform

Turns the four Coherent Data Set CSV files into one clean, de-identified store
and answers cohort questions over it without ever returning a patient record.

The research question:

> How many patients aged 18 or over when they started metformin, with type 2
> diabetes, had at least one HbA1c above 5.7% after their first metformin date?

**Answer on the supplied data: 66 patients.**

```
3,539 patients in the store
  382  have a type 2 diabetes diagnosis (SNOMED 44054006, any date)
  215  also have a metformin prescription
  215  were 18 or over on their first metformin start date
   66  also had an HbA1c (LOINC 4548-4) above 5.7% on a later calendar day
```

## Run it

Nothing to install: Python 3.9 or newer and its standard library, nothing else.

```bash
python run.py --data ./data
```

`--data` is a folder holding `patients.csv`, `conditions.csv`,
`medications.csv` and `observations.csv`. Any folder with that layout works;
no patient id, count or answer is written into the code.

Useful flags:

| flag | what it does |
| --- | --- |
| `--out DIR` | where the store and reports go (default `out/`) |
| `--audit` | run the invariant checks against the finished store |
| `--export-public` | write the de-identified CSV dataset to `out/public/` (only on a store built with `--shift-dates`) |
| `--shift-dates` | shift every patient's dates by a stable random offset |
| `--min-cell N` | smallest reportable count (default 10; anything lower is refused) |

Then serve the query API:

```bash
python -m dumroo.api --db out/store.sqlite --port 8000
```

A full run over the real files takes about a minute and produces a 570 MB
store, a `report.json` with every number below, and `rejections.csv` with one
line per refused row.

## What each stage does

**1. Ingestion.** All four files are read row by row. Every row that does not
reach the store is written to `rejected_rows` with its line number and a reason
code, so nothing is dropped silently:

| file | rows read | kept | rejected | why |
| --- | ---: | ---: | ---: | --- |
| patients.csv | 3,539 | 3,539 | 0 | — |
| conditions.csv | 35,874 | 35,874 | 0 | — |
| medications.csv | 371,210 | 370,976 | 234 | 93 duplicates, 141 dated after the patient's death |
| observations.csv | 1,480,409 | 1,462,108 | 18,301 | 14,639 unconvertible units, 2,081 after death, 1,581 duplicates |

**2. Normalisation.** Rules, and what each one touched:

- *One date format.* Conditions store calendar dates, medications and
  observations store UTC timestamps. Everything is written as an ISO calendar
  date; the time of day is discarded because the question is asked in days.
  A date that does not exist (`2024-02-31`) or is outside 1900-2100 is refused.
- *Generic drug names.* RxNorm descriptions are reduced to the ingredient by
  cutting at the strength and removing salt and form words, so
  "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet" becomes
  `metformin`. Combination products are split on `/`. Descriptions the rule
  cannot reduce are kept as-is and flagged, never guessed.
- *One unit per lab test.* For each numeric test the unit most rows already use
  becomes the canonical unit. Values in another unit are converted only when
  the conversion is exact: IFCC to NGSP for HbA1c, g/dL to g/L for globulin,
  and `[iU]/L` to `U/L` for the enzyme tests. 40 values were converted this way.
  A unit with no exact conversion is refused, not merged: 14,639 eGFR rows
  reported in mL/min against the file's mL/min/1.73 m² are rejected and counted.
- *Repeated rows.* Two rows that agree on every stored clinical field are one
  fact; the later copy is removed and reported. 1,674 rows across medications
  and observations.
- *Blank and impossible values.* A numeric result with no value, no unit, or a
  value that is not a number is refused. A stop date before its start date is
  cleared and flagged (70 medication rows) rather than deleting a prescription
  whose start date is still usable.
- *Referential integrity.* Every record must belong to a patient in
  `patients.csv`; anything else is refused as `unknown_patient`.

**3. Privacy.** Names, addresses, ID numbers, birthplaces, postcodes and
coordinates never enter the store. Patient ids are replaced by a keyed
pseudonym (`P-` plus ten hex characters, HMAC-SHA256 with a per-build salt kept
outside the repository), so the mapping cannot be reversed from the published
data. The optional `--shift-dates` mode moves every date of a patient by the
same offset in all four files, which leaves intervals, ages and the answer
unchanged while the calendar dates stop matching any real record. The public
export writes pseudonyms, birth year, gender and clinical fields only: no
free-text results, because a text result is exactly where a name or an address
can hide, and no race or ethnicity, which narrow a pseudonym without being
needed for a clinical question. It also refuses to run at all on a store built
without `--shift-dates`, since a calendar date plus a birth year re-identifies a
patient in a small cohort. It was run and checked on the real data: no raw
patient id, no ID number, no identifier column, and none of the 106,789 text
values in the store looks like a name, an address, a phone number or an ID.

**4. Query API.** Counts by diagnosis, drug, lab value and age, with a
waterfall that shows where patients leave the cohort. Every count below ten is
refused, not rounded, and every query is logged, including the ones that were
refused: a refusal is the most informative query in the log. There is no endpoint that
returns a patient row and none that takes a patient id.

```
GET  /healthz                     GET  /meta          GET  /rejections
GET  /units                       GET  /queries       GET  /research/metformin-hba1c
POST /cohort/count                POST /cohort/explain
```

```bash
curl -s localhost:8000/research/metformin-hba1c

curl -s -X POST localhost:8000/cohort/count -H 'Content-Type: application/json' \
  -d '{"diagnosis":["44054006"],"drug":"metformin","age_min":18}'
```

## Checked a second way

```bash
python tools/verify_answer.py --data ./data
```

Recomputes the research answer directly from the four CSVs with nothing but the
`csv` module: no store, no SQL, no shared code with the pipeline. It prints the
same funnel (3,539 patients, 382 with type 2 diabetes, 215 on metformin) and the
same 66, and it reports the HbA1c unit census, which is how the claim that no
HbA1c row was lost to a unit rule is checked rather than assumed.

## Breaking it on purpose

```bash
python tests/run_bad_input_tests.py --data ./data
```

Builds four damaged copies of the data and checks what happens: a lab result in
the wrong unit (converted when the conversion is exact, refused when it is not),
impossible dates, a record for an unknown patient, a short row and duplicate
rows. It then probes the query layer with a count that would single out one
patient, a filter key that looks like a patient id, and a misspelled filter key.
All checks pass; the script exits non-zero if any of them stops working.

## Self-audit

```bash
python run.py --data ./data --audit
```

Eight invariant checks run against the finished store, and the command exits
non-zero if any of them stops holding:

| check | what it protects |
| --- | --- |
| accounting | every input row is either stored or rejected, per file |
| privacy, columns | no identifier column, no raw patient id, no ID number anywhere |
| privacy, free text | no text value or ledger entry looks like a name, address, phone number or ID, and no free text is exported |
| normalisation | every numeric lab test is reported in exactly one unit |
| integrity | every record joins to a known patient |
| disclosure, small cells | a one-patient cohort is refused at the floor of ten |
| disclosure, floor | the store was built with a floor at or above the minimum |
| plausibility, years | every birth year is inside the accepted range |

## Limits, and what was left out

- **eGFR loses 14,639 rows.** The file reports it in two units that cannot be
  converted without body surface area. Refusing them keeps the "one unit per
  test" promise; an eGFR study on this store would need height and weight
  joined in first.
- **`event_after_death` is a judgement call.** 2,222 rows are dated after the
  patient's recorded death and are refused as impossible. If the death dates
  are the unreliable field rather than the events, that rule should be relaxed
  and the rows kept.
- **Duplicates are decided on stored fields.** Two genuinely separate
  measurements that happen to share patient, test, date, value and unit are
  kept once. That cannot change a patient-level count, which is all the
  platform answers.
- **Differencing protection is partly coded.** In code: counts under ten are
  refused; a waterfall step whose difference from the step before it is under
  ten is withheld, along with the difference of the step after it, so two
  published numbers cannot be subtracted down to one patient; and every query is
  logged, refusals included. Not in code: treating one researcher's queries as a
  single disclosure problem, with a budget and a comparison against the cohorts
  already returned. That needs a researcher session, which a single-operator
  local API does not have. The design note says how it would work.
- **No authentication.** The API binds to localhost and assumes one trusted
  operator. Real deployment needs accounts, per-user query budgets and TLS.
- **Single machine, single file.** SQLite is enough for 1.5 million rows and
  keeps the demo honest, but it is not a multi-user warehouse.

## Layout

```
run.py                     one command: build the store and answer the question
dumroo/config.py           constants and the research question as a filter spec
dumroo/util.py             dates, ages, pseudonyms, date-shift offsets
dumroo/normalize.py        drug names, unit conversions, text cleaning
dumroo/ingest.py           row validation and the rejection ledger
dumroo/store.py            SQLite schema and batched writes
dumroo/cohort.py           filter validation, counts, waterfall, small-cell rule
dumroo/api.py              the JSON API
dumroo/pipeline.py         the run, the report, the public export, the self-audit
tools/verify_answer.py     recomputes the answer from the CSVs, independent of the pipeline
tools/compare_shift.py     shows the dates moved and the answer did not
tools/capture_demo.py      runs the demo commands and records their real output
tools/render_demo.py       turns that recording into the video
tests/test_core.py         the rules, one test each
tests/test_regressions.py  one test per hole an external review found
tests/make_bad_cases.py    builds the damaged fixtures
tests/run_bad_input_tests.py  the bad-input suite
DESIGN.md                  one-page design note and limits
AI_LOG.md                  what AI did here, what it got wrong, what was changed
```

Data: Coherent Data Set, The MITRE Corporation, CC BY 4.0. All patients are
synthetic.
