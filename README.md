<p align="center"><img src="assets/banner.svg" alt="query-builder: Plain English to SQL and regex, verified before you see it" width="100%"></p>

# Regex / SQL Builder: `qbuild`

[![CI](https://github.com/humorouswarrior/query-builder/actions/workflows/ci.yml/badge.svg)](https://github.com/humorouswarrior/query-builder/actions/workflows/ci.yml) [![Live demo](https://img.shields.io/badge/live%20demo-try%20it-e0a85a)](https://tools.130-210-42-157.sslip.io/) [![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

> **TL;DR**
>
> - **What:** describe a query or a pattern in English and get SQL or a regular expression from a local LLM.
> - **Why trust it:** SQL is compiled, run and cross-checked against a second query written a different way (74 of 75 right, none confidently wrong); regexes must pass test strings written before the pattern.
> - **Try it:** `qbuild sql "top 5 customers by spend" --db shop.db --run` · `qbuild regex "a 24-hour time HH:MM"`.

**▶ [Try the live demo](https://tools.130-210-42-157.sslip.io/)**: plain English to SQL or a regex in the browser, with every check shown (through [llm-mcp](https://github.com/humorouswarrior/llm-mcp)'s playground). The demo runs on a free cloud model; run it yourself and it uses your own llama.cpp server (or the cloud, if you give it a key).

**Project 1.10** from [PROJECT-IDEAS](https://github.com/humorouswarrior/llamacpp-setup/blob/main/docs/PROJECT-IDEAS.md#level-1--starter-an-afternoon). Describe what you want in plain English and get a **regex** or a **SQL query** from your local LLM. Every answer is **tested on your machine before you see it**.

> 🧭 **New here?** Read the step-by-step **[HOW-TO-USE.md](HOW-TO-USE.md)**. This README covers how it works, how well it works, and the tests.

| | Result (hidden-answer evaluation, final version, 2026-10-26) |
|---|---|
| **SQL** (15 standard + 10 hard questions × 3 models) | **74/75 correct, 0 confidently wrong.** The one miss was flagged "not verified". |
| **Regex, standard** (20 tasks) | **85%** `chat` / `fast` · 80% `coder` |
| **Regex, hard** (8 tasks) | 62% `chat` · 50% `fast` · 25% `coder`: real limits, see below |
| **When a regex says "verified"** | right 10/11 with `chat` · 18/22 `fast` · 14/19 `coder` (both sets) |
| **Tests** | 28 unit/end-to-end tests ✅ + a 53-task accuracy evaluation |
| **Safety** | Your database is opened read-only; data-changing SQL is never run |

```text
$ qbuild sql "top 5 customers by total amount spent on paid or shipped orders, with their city" --db examples/shop.db --run

SQL
  SELECT c.name, c.city, SUM(oi.quantity * p.price) AS total_spent
  FROM customers c
  JOIN orders o ON o.customer_id = c.id
  JOIN order_items oi ON oi.order_id = o.id
  JOIN products p ON p.id = oi.product_id
  WHERE o.status IN ('paid', 'shipped')
  GROUP BY c.id, c.name, c.city
  ORDER BY total_spent DESC
  LIMIT 5

  ✓ compiles against your database (read-only)
  ✓ sample data loads
  ✓ runs on the sample data  2 row(s)
  ✓ cross-checked with a different method  5 row(s) from both methods

On examples/shop.db (first 20 rows, read-only)
  name   city       total_spent
  ─────  ─────────  ───────────
  Dev    Bengaluru  149766.0
  Meera  Chennai    126421.0
  …
Result verified after 1 attempt(s)
```

---

## Quick reference

```fish
qbuild regex "a 24-hour time HH:MM"                 # pattern + explanation + tested examples
qbuild regex "…" -m "09:05" -n "24:00"              # your examples always win
qbuild regex "…" --on app.log                       # also list matching lines of a file
qbuild sql "orders per status" --db shop.db --run   # schema read from the DB; show real rows
qbuild sql "orders per status" --schema schema.sql  # no database: tested on generated data
```

Faster but less checked: `--no-tests` (regex), `--no-cross-check` (SQL). Full walkthroughs: **[HOW-TO-USE.md](HOW-TO-USE.md)**.

---

## How it works

The difference from asking a chatbot: **answers are tested, and failures go back to the model to fix.**

### Regex: tests first

```mermaid
flowchart TD
    D(["description<br/>+ your -m / -n examples"]) --> T["1. TEST WRITER<br/>independent test cases from the description only:<br/>one string breaking each rule + boundary cases"]
    T --> P["2. PATTERN WRITER<br/>must pass your examples and those tests"]
    P --> N["normalise: move (?i) into flags,<br/>drop redundant ^ / $"]
    N --> V{"3. Python re.fullmatch<br/>on every example"}
    V -- "all pass" --> OK(["✓ verified"])
    V -- "failures" --> F["exact failures + hints<br/>('must be case-sensitive',<br/>'check the minimum length')"] --> P
    V -- "out of attempts" --> X(["result with ✗ lines + clear status"])
```

- **Why tests first:** when one model writes both the pattern and its examples, the examples share the pattern's blind spots. In the first evaluation, 4 of the 6 wrong regexes were marked "verified" that way. Tests written *without seeing the pattern* catch far more.
- **Who's right** when examples disagree: **your examples > independent tests > the pattern-writer's own examples**.
- **Attempts:** 3, extended up to 5 only while each attempt fails fewer checks than the previous one.

### SQL: compile, run, then cross-check with a different method

```mermaid
flowchart TD
    S(["question + schema<br/>(from --db or --schema)"]) --> L["model writes SQL<br/>+ sample INSERTs"]
    L --> E["EXPLAIN on your DB<br/>(read-only, not executed)"]
    E --> M["run on sample data<br/>(in-memory DB)"]
    M --> C{"passed?"}
    C -- "no" --> FB["SQLite's exact error sent back"] --> L
    C -- yes --> X["CROSS-CHECK: an independent query<br/>written a DIFFERENT way<br/>(subquery vs join, window vs GROUP BY…)"]
    X --> R{"same result on your DB<br/>(or on the sample data)?"}
    R -- yes --> OK(["✓ verified"])
    R -- "no" --> RC["model sees both queries + their rows<br/>and decides / writes a corrected one"]
    RC --> R2{"matches one<br/>of the methods?"}
    R2 -- yes --> OK2(["✓ verified (reconciled)"])
    R2 -- no --> NV(["✗ NOT verified:<br/>methods disagree"])
```

**Why the cross-check exists:** the hard evaluation found a query that ran fine on sample data but gave the wrong answer on real data. `chat`'s "best seller per category" used `GROUP BY` with a bare column, which picks an arbitrary row. Running on sample data proves a query *works*, not that it's *right*. Two different methods rarely make the same mistake, so disagreement exposes the error. With the cross-check, that question went from confidently wrong to correct, and the remaining hard-SQL miss is honestly marked **NOT verified**.

### Details

| Part | Detail |
|---|---|
| **Structured replies** | llama-server's `response_format: json_schema` forces valid JSON with exact fields. Length limits (`maxLength`, `maxItems`) stop a looping model from running out of tokens mid-reply. |
| **Failure handling** | A cut-off or invalid JSON reply counts as a failed attempt, not a crash |
| **Input checks first** | Missing or invalid `--db`, `--schema`, `--on`, empty requests and `--limit 0` are rejected **before** any model call, with a one-line message |
| **Read-only detection** | Ignores keywords inside strings, quoted identifiers and comments; rejects hidden second statements (`SELECT 1; DROP …`) |
| **Model choice** | Whichever model is loaded (no 5–12 s swap); `coder` if none is. Override with `--model`. |
| **Speed** | Regex ~18–40 s (test writer + pattern + retries; `--no-tests` ≈ 5 s). SQL ~16–25 s with the cross-check (`--no-cross-check` ≈ 8–10 s). |

### Safety

- Your database is **always opened read-only** (`file:…?mode=ro`). Both the main and the cross-check queries run that way.
- Data-changing SQL (`DELETE`, `UPDATE`, `INSERT`, `DROP`, `ALTER`, `PRAGMA`…) is tested only on **throwaway in-memory sample data**. It's shown with ⚠ and **never run**, even with `--run`; the cross-check is skipped for it.
- **Tested:** "delete all cancelled orders" + `--run` printed the `DELETE`, refused to run it, and the database checksum was unchanged.

---

## Accuracy evaluation

**Script:** [`tests/eval_qbuild.py`](tests/eval_qbuild.py). It measures accuracy against answers the model **never sees**:

| Set | Tasks | What's checked |
|---|---|---|
| **Standard regex** | 20: ZIP, ISO date, 24h time, hex colour, IPv4, semver, snake_case, username, integers with commas, email, MAC, UUID, price, Markdown heading, git hash, password rules, Indian mobile, image file names, log levels, Roman numerals | Pattern must fullmatch 3–5 hidden valid strings and reject 4–5 hidden near-misses |
| **Hard regex** (`--set hard`) | 8: consistent phone separators, 12-hour time, escaped string literals, float literals with exponents, `rgb()` 0–255, length-limited slugs, day-valid-for-month dates, "does not contain" | Same |
| **Standard SQL** | 15: counts, joins, aggregates, `HAVING`, date grouping, anti-join, empty result | Rows must equal a hand-written reference query (column order/names ignored; row order only when asked) |
| **Hard SQL** (`--set hard`) | 10: top-per-group, percentages of a total, running totals (window functions), "both A and B", second-highest, LEFT JOIN with zeros, above-average subquery, weekday numbers, a 0-row trap | Same |

Every hidden regex set was checked against a hand-written correct pattern first (28/28 consistent), and every reference query was run and inspected for ties (one tied question was dropped). So failures are the model's, not the test's. **"Verified but wrong"** (`qbuild` said ✓, but the hidden check failed) is tracked separately: for a self-checking tool it matters more than raw accuracy.

### Final results

One consistent run of the final version; files in `tests/results/eval-results-*.json`.

| | `coder` | `chat` | `fast` |
|---|---|---|---|
| **Standard SQL** | **15/15** · 18 s | **15/15** · 20 s | **15/15** · 16 s |
| **Hard SQL** | **10/10** · 22 s | **10/10** · 25 s | 9/10 (miss flagged) · 23 s |
| **Standard regex** | 16/20 · 3 verified-but-wrong · 18 s | **17/20 · 0 verified-but-wrong** · 38 s | 17/20 · 2 · 22 s |
| **Hard regex** | 2/8 · 2 verified-but-wrong · 28 s | **5/8** · 1 · 37 s | 4/8 · 2 · 36 s |

### How we got here: every change, measured

| Change | Measured effect | Kept? |
|---|---|---|
| Baseline (model writes pattern + its own examples) | Standard regex `coder` 14/20, **4 verified-but-wrong** | — |
| **Independent tests first** + case/length hints | `coder` 16/20, verified-but-wrong 4 → 1 | ✅ |
| **SQL cross-check** with a different method | Hard SQL `chat` 9/10 → 10/10; the remaining miss is flagged instead of confidently wrong | ✅ |
| **Adaptive retries** (up to 5 while improving) | No measurable change (noise); harmless | ✅ |
| **Technique guidance** in the regex prompt (lookaheads, ranges, …) | Hard regex total 14/24 → 12/24; the targeted "does not contain" task still failed | ❌ removed |
| **Mutation tests + model-as-judge** (classify case/separator/bracket variants) | Standard regex `coder` 16/20 → **12/20**: the judge called `001A2B3C4D5E` a valid MAC and `info` an uppercase level, poisoning the tests | ❌ removed |
| Same, using only the judge's "invalid" verdicts | 15/20; no reduction in verified-but-wrong | ❌ removed |

**Two lessons.** First, variance is large: the same configuration scored 5/8 and 2/8 on `coder`'s hard regex set, so only big effects can be trusted with sets this size. Second, ideas that pass their own unit tests can still make results worse. That's why every change was re-measured, and two were rolled back.

**What remains hard** (regex):
- optional separators (`1234567` when commas are optional);
- per-month day validation;
- "does not contain" (negative lookahead);
- spacing rules like "spaces only after commas";
- mixed-case suffixes (`1:00 Pm`).

**On hard tasks, "verified" is not reliable:** 5 of the 9 hard regexes marked verified were wrong, because the independent tests didn't think of the case that broke them. **Giving 1–2 `-m` / `-n` examples of the tricky cases fixes most of these.**

**Takeaways:**
- **SQL:** trustworthy on any model, especially with `--db` (the cross-check runs on your real data).
- **Regex:** `--model chat` is the most accurate and its "verified" is the most trustworthy; `coder` and `fast` are ~2× faster. For intricate patterns, always add your own examples of the edge cases.

**Run it yourself** (~10–15 min per model and set):

```fish
python3 projects/query-builder/tests/eval_qbuild.py --model chat               # standard set
python3 projects/query-builder/tests/eval_qbuild.py --model chat --set hard    # hard set
python3 projects/query-builder/tests/eval_qbuild.py --only sql                 # just SQL, loaded model
```

Results go to `tests/results/eval-results-<model>[-hard].json`. Expect ± 1–3 tasks of run-to-run variation.

---

## Robustness testing

Found by deliberately feeding bad input. All fixed and covered by tests:

| Input | Before | After |
|---|---|---|
| `--db` that doesn't exist / isn't SQLite | Python traceback | `database not found` / `not a readable SQLite database` |
| `--schema` missing / invalid SQL | traceback (after a wasted model call) | `cannot read schema file` / `not valid SQLite schema SQL` |
| `--schema` that's empty | **said "verified"**: the model invented tables | `defines no tables` |
| `--on` file missing | traceback after the model call | `cannot read --on file`, before any model call |
| Empty description or question | model reply cut off → traceback | `the description is empty` |
| `--limit 0` | empty table | `--limit must be at least 1` |
| Model reply cut off mid-JSON | traceback | treated as a failed attempt and retried |
| `WHERE status = 'replace'` | wrongly treated as a write | correctly read-only |

**Found while running the evaluation:** llama-server's default prompt cache (up to 8 GB of RAM) let a long run of distinct prompts trigger the kernel's out-of-memory killer on this 16 GB machine. The fix is in the main setup (`llm start` caps the cache at 1 GB and isolates the server in its own memory group). All later evaluations ran without memory problems.

---

## Files

```text
projects/query-builder/
├── README.md                 this file: how it works, accuracy, tests
├── HOW-TO-USE.md             step-by-step guide
├── qbuild                    the tool (Python 3, standard library only) → ~/.local/bin/qbuild
├── examples/
│   ├── shop.sql              example schema: customers, products, orders, order_items
│   └── shop.db               the same schema with sample data (12 customers, 8 products, 60 orders)
└── tests/
    ├── test_qbuild.py        28 tests: 23 offline + 5 end-to-end with the model
    ├── eval_qbuild.py        accuracy evaluation with hidden answers (standard + hard sets)
    └── results/
        ├── eval-results-{coder,fast,chat}.json          final standard-set results
        ├── eval-results-{coder,fast,chat}-hard.json     final hard-set results
        └── eval-results-coder-baseline.json             before the tests-first change
```

| Path | What it is |
|---|---|
| `qbuild` | The tool, ~580 lines: `regex` and `sql` subcommands, test writer, JSON-schema requests, verification with adaptive retries and hints, SQL cross-check and reconciliation, read-only database access, table output. Honours `LLM_HOST` / `LLM_PORT`. |
| `examples/shop.sql`, `shop.db` | A small realistic schema and database to practise on (seeded data, seed 7). Tests copy it rather than using it directly. |
| `tests/test_qbuild.py` | `unittest` suite (temp dirs, a copy of `shop.db`, a fake model for logic tests) |
| `tests/eval_qbuild.py` | The accuracy evaluation. Writes per-task patterns/SQL, timings and failures to JSON. |

---

## Tests

```fish
python3 projects/query-builder/tests/test_qbuild.py           # all 28 (needs llm start), ~90 s
python3 projects/query-builder/tests/test_qbuild.py Offline   # 23 that don't need the server, < 1 s
```

| Group | Tests | Checks |
|---|---|---|
| Regex verification (offline) | `test_regex_all_examples_pass`, `test_regex_user_example_failure_is_not_verified`, `test_regex_model_self_contradiction_is_flagged_not_blamed_on_user`, `test_regex_compile_error_is_reported`, `test_regex_flags` | Every example evaluated; your examples are authoritative; contradictions flagged; compile errors caught |
| Tests-first logic (offline) | `test_independent_tests_count_toward_verification`, `test_ranking_user_beats_tests_beats_model`, `test_normalize_moves_inline_flags_and_strips_anchors`, `test_hints_for_case_and_length_mistakes` | Independent tests gate "verified"; authority order; `(?i)`/anchor normalisation; hints |
| Retries + cross-check (offline, fake model) | `test_retries_extend_only_while_improving`, `test_same_result_ignores_order_and_extra_columns`, `test_cross_check_agree`, `test_cross_check_disagreement_is_reconciled_or_flagged` | Retries stop when stuck (this test caught an off-by-one in the reported attempt count); result comparison; agree / reconcile / flag paths |
| SQL safety (offline) | `test_read_only_detection`, `test_read_only_ignores_keywords_in_strings_and_comments`, `test_check_sql_never_writes_to_real_db`, `test_schema_from_db_reads_tables` | Writes rejected (incl. hidden second statements); literals/comments ignored; DB byte-identical after checking a `DELETE` |
| SQL verification (offline) | `test_check_sql_good_query`, `test_check_sql_bad_column_fails_with_feedback`, `test_other_dialects_are_not_falsely_verified` | Runs on sample data; SQLite errors fed back; Postgres/MySQL marked "not verified" |
| Input handling (offline) | `test_bad_inputs_fail_fast_with_clear_messages` (9 cases), `test_sql_needs_db_or_schema`, `test_server_down_message` | One-line errors, no tracebacks, no model call |
| End-to-end (server) | `test_regex_meets_user_examples`, `test_regex_on_file`, `test_sql_matches_independent_answer`, `test_sql_delete_is_never_run`, `test_sql_schema_mode_tests_on_sample_data` | Real model; results checked against hand-written answers; DB checksum unchanged |

**Last run (2026-10-26): 28/28 passed in 91 s**, with `-W error::ResourceWarning` (no leaked files or connections).

---

## Limits and ideas

- **Regex flavour:** verified with Python `re`. That's the same as PCRE / `grep -P` for common patterns; JavaScript differs slightly (e.g. lookbehind), and POSIX `grep -E` lacks `\d`.
- **SQL dialects:** only SQLite is verified (including the cross-check); Postgres/MySQL output is written for that dialect but unchecked.
- **Without `--db`**, the cross-check compares both queries on model-generated sample data, which is weaker than comparing on your real data.
- **Ideas:** read schemas from Postgres via `psql -c '\d+'`; a library of saved queries; an `--explain` mode for existing regexes and queries; cross-check regexes against a second model.
