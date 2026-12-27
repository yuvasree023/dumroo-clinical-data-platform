# Design, limits, and what was left out

*One page. Dumroo Hackathon 2026, Problem 3, Mini Clinical Data Platform.*

## The shape of it

Four CSVs go in; one SQLite file comes out; a small JSON API answers cohort
questions over it. Three decisions carry the design.

**Every row has a fate.** Validation runs in a fixed order per row (column
count, required fields, known patient, date, value, unit) and anything that
fails is written to `rejected_rows` with its line number and reason code. On
the supplied data that is 18,535 rows explained, not dropped, and the run
report reconciles each file: rows read = kept + rejected. That reconciliation
is also a self-audit check, so a silent drop fails the build rather than
quietly moving a number.

**The answer is a query, not a constant.** The research question lives in
`config.py` as a filter: diagnosis 44054006 any date, earliest metformin start,
age at that date, HbA1c 4548-4 strictly above 5.7% on a strictly later calendar
day. The engine turns that filter into one SQL statement, and the same engine
answers any other filter a researcher writes. Nothing about a patient id or an
expected count appears anywhere in the code, so the same command works on
another folder with the same layout.

**Small numbers are not answers.** The API refuses any count under ten and says
why; the waterfall suppresses any step under ten rather than letting a reader
subtract two numbers to recover one patient. Every query is logged with its
parameters and its outcome.

## What it produces

3,539 patients → 382 with a type 2 diabetes diagnosis → 215 on metformin → 215
of them 18 or over at that first start → **66** with a qualifying HbA1c on a
later day.

Two extras beyond the brief. The **waterfall** is the answer plus its own audit
trail: each step is the previous filter plus one more, so the reader sees which
rule removed 149 patients instead of trusting a single number. The
**date-shift mode** moves every date of a patient by the same stable offset in
all four files; the answer is unchanged, which is the proof that no step of the
pipeline quietly depends on absolute calendar dates.

## Limits

- eGFR (LOINC 33914-3) arrives in mL/min and mL/min/1.73 m². The conversion
  needs body surface area, so the 14,639 rows in the minority unit are refused
  rather than merged. Any eGFR analysis on this store needs height and weight
  joined in first.
- 2,222 rows dated after the patient's recorded death are refused as
  impossible. If the death dates are the unreliable field, that rule should be
  relaxed.
- Duplicate detection uses stored clinical fields. Two genuinely separate
  readings that agree on patient, test, date, value and unit collapse into one.
  That cannot change a patient-level count, which is all the platform reports.
- The API has no authentication and binds to localhost. It assumes one trusted
  operator on one machine.

## What was left out, and why

- **Differencing protection is partly coded and partly designed.** In code:
  counts under ten are refused; a waterfall step whose difference from the step
  before it is under ten is withheld, and the step after it loses its
  difference, because two published numbers that differ by one name that one
  patient; and every query is logged, refusals included, since a refusal is the
  most informative query in the log. Not in code: one researcher's queries
  treated as a single disclosure problem, with a per-researcher budget and a
  comparison of a new cohort against the cohorts already returned to that
  researcher. That needs a researcher session, which a single-operator local API
  does not have. The rules are settled: a result that differs from any earlier
  result by fewer than ten patients, in either direction, is refused, which
  covers the subtraction, the one-year age-band narrowing and the added-filter
  walk with one rule; counts only, never rows; suppression rather than rounding;
  and a review of the log before any result leaves.
- **The export is deliberately narrow.** It runs only on a date-shifted store,
  and carries no free-text results and no race or ethnicity. A text result is
  where a name or an address can hide, and a calendar date plus a birth year
  re-identifies a patient in a small cohort.
- **A real database.** SQLite handles 1.5 million rows on a laptop and makes
  the demo one file. A warehouse would be the right answer for concurrent
  researchers and would also make per-session budgets natural.
- **A UI.** The demo is the command line plus the API. A browser front end adds
  nothing to data correctness and a lot to the surface that can leak a record.
- **Automatic unit inference beyond the data.** Conversions are stated
  explicitly for the pairs that appear in the file. A new corpus with a new
  pair will be refused and counted, which is the safe failure, until someone
  writes the conversion down.

## AI log

This project was built with an AI assistant in the loop, and the brief asks for
that to be on the record. The log below is the honest version, including the
parts where it was wrong.

**What it was used for.** Reading the brief and profiling the four files
(which columns are dates, which are timestamps, where the blanks and repeats
actually are); drafting the pipeline, the SQL for the cohort engine, the API and
the tests; writing this page.

**What it got wrong, and what changed.**

1. *A lab filter with no drug crashed.* The query builder joined the drug
   cohort into every lab subquery, so `{"lab": {...}}` on its own produced
   `no such table: drug`. Found by the query probe, fixed by joining the drug
   cohort only when the filter is anchored to a drug start. The probe now
   guards it.
2. *The first loader was too slow to demo.* Per-row `INSERT OR IGNORE` against
   a unique index took over two minutes and died mid-run. Rewritten to batch
   inserts and remove duplicates in SQL afterwards, which also gave the
   duplicate rows their line numbers back: 64 seconds for the full run.
3. *eGFR units were treated as convertible at first.* The draft assumed the two
   eGFR units could be reconciled. They cannot without body surface area, so
   the rule became "convert only what is exact, refuse and count the rest".
4. *A stop-before-start date was going to delete the row.* It now clears the
   stop date and flags the row, because the start date is still usable and
   deleting a prescription would move a first-metformin date.
5. *The first API choice was FastAPI.* Rejected: the judge's machine should not
   need a package index to run the demo, and the standard library's HTTP server
   is enough for a local, read-mostly API.

**What the external review found.** Nine holes, every one of them real, and
every one now fixed with a regression test. The worst: a waterfall could publish
a step of 40 followed by 39, and a difference of one names a patient; a refused
query was never written to the log, so the log could not support the
differencing defence it was supposed to; a free-text result could carry a name
into the public export, and a bad value put its raw text in the rejection
ledger; `age_at: diagnosis_start` measured from the earliest date of any
condition rather than the diagnosis asked about; `--min-cell 0` switched the
protection off; `age_at: drug_start` with no drug returned a 500; the export
kept race, ethnicity and unshifted dates; the demo never showed the one bonus
being claimed; and the bad-input suite ignored the folder it was pointed at.
The lesson worth keeping: the write-up claimed protections the code did not
implement, which is worse than not claiming them.

**What was rejected.** Rewriting eGFR with height and weight (a bigger join,
more ways to be wrong, and not needed for this question); a web UI (surface
without correctness); storing the raw patient id anywhere (the pseudonym is
computed from it and the raw value is discarded).
