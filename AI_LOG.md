# AI log

Kept while building, not written afterwards. One entry per thing AI was used
for, and one per thing it got wrong.

The assistant here was an AI agent working under the author's direction. It read
the brief, profiled the data, and wrote the code and the docs. The author set
the scope, chose the problem, and is the one who has to defend every line in the
live call. Every claim below is checkable against the code.

## 27 Dec, kickoff

- **Used for:** reading the problem brief and the four CSVs before writing
  anything. It profiled blanks, duplicates, date shapes and unit variants. The
  profile found: 1,249 exactly repeated observation rows, 70 medication rows
  with a stop before their start, 51,831 blank units (all on text results), five
  lab tests reported in more than one unit, and no record outside the patient
  list. Every one of those numbers is now a rule with a count in the report.
- **Used for:** checking the data source. The brief's SharePoint link returns
  403 without a Microsoft sign-in, so the files came from MITRE's public
  Coherent Data Set bucket instead. Row counts match the brief exactly
  (3,539 / 35,874 / 371,210 / 1,480,409), so it is the same data.
- **Got wrong:** the first loader used per-row `INSERT OR IGNORE` against a
  unique index. It took over two minutes and was killed mid-run. Rewritten to
  batch inserts and de-duplicate in SQL afterwards: 64 seconds, and duplicates
  keep their source line numbers, which the first version could not report.
- **Got wrong:** a conditional expression inside an `if` in the stop-date parser
  (`if clean_text(x) if "STOP" in index else ""`). It ran, but it is unreadable
  and it hid the fact that the column might be absent. Replaced with an
  explicit `raw_stop` variable.
- **Rejected:** FastAPI for the API. It needs a package install on the judge's
  machine, and a live demo should not depend on a package index. The standard
  library's HTTP server is enough for a local, read-mostly API.

## 27 Dec, query layer

- **Got wrong:** the cohort builder joined the drug cohort into every lab
  subquery, so a lab filter with no drug in it produced `no such table: drug`
  and a 500. Found by the query probe in the bad-input suite, fixed by joining
  only when the filter is anchored to a drug start, and the probe now guards it.
- **Got wrong:** eGFR (LOINC 33914-3) arrives in two units. The first draft
  treated them as convertible. They are not convertible without body surface
  area, so the rule became: convert only exact conversions, refuse and count the
  rest. That costs 14,639 rows and the README says so.
- **Decision the author should be able to defend:** refusing events dated after
  the patient's death (2,222 rows). It is a judgement about which field is
  unreliable, not a fact about the data.

## 27 Dec, tests

- **Used for:** writing the damaged fixtures and the probe list. The probes that
  earn their keep are the ones aimed at the query layer: a count that would
  single out one patient, a filter key that looks like a patient id, and a
  misspelled filter key that would otherwise widen a cohort.
- **Got wrong:** the first fixture builder re-read the 244 MB observations file
  for every case, so the suite took three minutes. It now builds one small
  dataset and copies it per case: ten seconds.
- **Got wrong:** the pipeline crashed with a small-cell exception when run on a
  cut-down folder. A folder small enough to fall under the floor is a valid
  run whose answer is not reportable, so the pipeline now reports it that way
  instead of failing.

## What is still open

- The eGFR conversion with height and weight.
- The differencing protection described in `DESIGN.md`, which the brief asks
  for in writing only.
- A second corpus with a new unit pair: the pipeline refuses it and counts it,
  which is the safe outcome, but it is untested against a real second corpus.
