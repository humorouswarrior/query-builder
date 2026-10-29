# How to Use `qbuild`

A step-by-step guide to turning plain English into a **regex** or a **SQL query**. For how verification works and the accuracy results, see [README.md](README.md).

---

## Contents

1. [Before you start](#1-before-you-start)
2. [Regex: step by step](#2-regex-step-by-step)
3. [Reading the result](#3-reading-the-result)
4. [SQL: step by step](#4-sql-step-by-step)
5. [Getting better answers](#5-getting-better-answers)
6. [Use it in scripts](#6-use-it-in-scripts)
7. [Troubleshooting](#7-troubleshooting)
8. [Cheat sheet](#8-cheat-sheet)

---

## 1. Before you start

| Check | Command | Expected |
|---|---|---|
| The local server is running | `llm status` | `server: running` (if not: `llm start`) |
| The tool is installed | `qbuild -h` | a usage message |
| Example database to practise on | `ls ~/Desktop/LlamaCpp\ setup/projects/query-builder/examples/` | `shop.db  shop.sql` |

> 💡 **Time per request:** regex ~18–40 s (it writes independent tests first, then the pattern); SQL ~16–20 s (it cross-checks with a second, differently-written query). For speed with less checking: `--no-tests` (regex, ~5 s) or `--no-cross-check` (SQL, ~8–10 s).

---

## 2. Regex: step by step

**Step 1: describe it precisely.** State every rule: length, allowed characters, letter case, optional parts.

```fish
qbuild regex "a 24-hour time HH:MM from 00:00 to 23:59, always two digits"
```

**Step 2 (recommended): add examples you know.** `-m` = must match, `-n` = must not match. Your examples always win.

```fish
qbuild regex "a 24-hour time HH:MM" -m "09:05" -m "23:59" -n "24:00" -n "9:05"
```

**Step 3 (optional): try it on a real file.**

```fish
qbuild regex "an IPv4 address" --on /var/log/myapp.log
```

**Step 4: copy the pattern** from the `Use` line, ready for Python or `grep -P`:

```text
Use      python: re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d', s)
         grep:   grep -P '([01]\d|2[0-3]):[0-5]\d' FILE
```

```mermaid
flowchart LR
    A["describe it<br/>+ -m / -n examples"] --> B["model writes<br/>independent tests"]
    B --> C["model writes<br/>the pattern"]
    C --> D{"all tests pass?"}
    D -- no --> E["exact failures + hints<br/>sent back (up to 3×)"] --> C
    D -- yes --> F(["✓ pattern + explanation<br/>+ copy-ready usage"])
```

---

## 3. Reading the result

Every test case is listed with where it came from:

| Source | Meaning | Authority |
|---|---|---|
| `(you)` | Your `-m` / `-n` examples | Highest: always respected |
| `(tests)` | Independent tests, written from your description **before** the pattern existed | Middle |
| `(model)` | Examples the pattern-writer added itself | Lowest; dropped if they contradict the above |

| Result line | What it means | What to do |
|---|---|---|
| `verified: all examples pass` | Everything passed | Use it |
| `verified against … tests; N of the pattern-writer's own examples disagree` | Your examples and the independent tests pass; the writer's extra examples asked for something you didn't | Usually fine; glance at the ✗ lines |
| `NOT verified: N independent test(s) fail` | The pattern breaks a test written from your description | Read the ✗ lines. If the test is right, rephrase or retry. If it's wrong for your needs, give the right answer with `-m` / `-n`. |
| `NOT verified: your examples fail` | The pattern doesn't meet **your** examples, even after 3 tries | Make the description more precise, or simplify the request |

> ⚠️ **"Verified" means it passed every test that was written, not that it's perfect.** In the final accuracy evaluation, "verified" regexes were right 10/11 times with `chat`, 18/22 with `fast` and 14/19 with `coder`, and **much less reliably on intricate patterns** (5 of 9 hard ones were wrong). For anything important, add a few `-m` / `-n` examples of your own.

---

## 4. SQL: step by step

**Step 1: point it at your schema.** Either a SQLite database file:

```fish
qbuild sql "number of orders per status" --db projects/query-builder/examples/shop.db
```

…or a `.sql` file with `CREATE TABLE` statements (no data needed):

```fish
qbuild sql "number of orders per status" --schema projects/query-builder/examples/shop.sql
```

**Step 2: check the verification lines.**

```text
  ✓ compiles against your database (read-only)
  ✓ sample data loads
  ✓ runs on the sample data  3 row(s)
  ✓ cross-checked with a different method  3 row(s) from both methods
```

| Cross-check line | Meaning |
|---|---|
| `✓ … from both methods` | A second query written a different way returned the same result |
| `✓ … the methods disagreed; the model re-derived the answer…` | They disagreed; the model compared both results and settled on one. Worth a glance at the rows. |
| `✗ … two methods return different results` | **NOT verified**: one of them is wrong. Rephrase the question more precisely, or check the rows yourself. |

**Step 3 (optional): see real results** with `--run` (database files only):

```fish
qbuild sql "top 5 customers by total spent, with city" --db shop.db --run
qbuild sql "…" --db shop.db --run --limit 100       # more rows
```

**Step 4: copy the SQL** from the `SQL` block.

| Good to know | |
|---|---|
| Your database is never modified | It's always opened read-only |
| `DELETE` / `UPDATE` / `DROP` requests | Written and tested on throwaway sample data only, shown with ⚠, **never run** |
| Postgres / MySQL | `--dialect postgres` writes for that dialect but **can't verify it** (verification uses SQLite) |

---

## 5. Getting better answers

| Do | Example |
|---|---|
| State every rule explicitly | ❌ "a phone number" → ✅ "10 digits, first digit 6–9, optional +91 prefix" |
| Say the letter case | "uppercase only" / "any letter case" |
| Say what's optional | "commas are optional", "cents optional, exactly 2 digits if present" |
| Give 2–3 examples of each kind | `-m "1,234" -m "1234" -n "1,23"` |
| Name the columns you want back (SQL) | "…: name and total spent, highest first" |
| Say how to treat edge cases (SQL) | "orders that are not cancelled", "including customers with no orders" |

**Which model?** By default `qbuild` uses whichever model is loaded, to avoid a swap. From the accuracy evaluation (see [README](README.md#accuracy-evaluation)):

| Task | Best choice | Evidence (hidden-answer evaluation) |
|---|---|---|
| SQL | **any loaded model** | 15/15 on `coder`, `fast` and `chat` |
| Regex, most trustworthy | **`--model chat`** | 17/20 standard + 5/8 hard, and 10/11 of its "verified" answers were right; ~38 s each |
| Regex, faster | default `coder` or `fast` | 16–17/20, 13/16 and 16/18 "verified" right; ~18–22 s each |

---

## 6. Use it in scripts

`--json` prints machine-readable output:

```fish
qbuild --json regex "a UUID" | python3 -c 'import sys,json; print(json.load(sys.stdin)["pattern"])'
qbuild --json sql "count customers" --db shop.db --run | python3 -c 'import sys,json; print(json.load(sys.stdin)["rows"])'
```

| JSON field | Meaning |
|---|---|
| `pattern`, `flags`, `explanation` | regex answer |
| `sql`, `explanation`, `sample_data` | SQL answer |
| `verified` | every check passed |
| `verified_against_tests` (regex) | your examples + independent tests passed |
| `attempts` | 1–3 |
| `tests` (regex) / `checks` (SQL) | every check with its result |
| `rows` (SQL with `--run`) | real result rows |

**Exit code:** `0` when verified (regex: against your examples and the independent tests), `1` otherwise. Errors print a one-line message to stderr.

---

## 7. Troubleshooting

| Message | Fix |
|---|---|
| `no local LLM server` | `llm start` |
| `database not found` / `not a readable SQLite database` | Check the path; `--db` needs a SQLite file |
| `cannot read schema file` / `not valid SQLite schema SQL` / `defines no tables` | Fix the `.sql` file; it needs valid `CREATE TABLE` statements |
| `the description is empty` / `the question is empty` | Describe what you want |
| `the model did not return valid JSON in 3 attempts` | Rephrase more simply, or `--model coder` |
| `NOT verified …` | See [section 3](#3-reading-the-result) |
| `not run: only verified, read-only SELECT queries are executed` | Expected for data-changing SQL, or if verification failed |
| Slow first request | A model is loading (5–12 s); later requests are faster |

---

## 8. Cheat sheet

```text
REGEX                                                   SQL
qbuild regex "description"                              qbuild sql "question" --db file.db
qbuild regex "…" -m "yes" -n "no"    your examples      qbuild sql "…" --db file.db --run    + real rows
qbuild regex "…" --on file.log       search a file      qbuild sql "…" --schema schema.sql   no database needed
qbuild regex "…" --no-tests          faster, less sure  qbuild sql "…" --dialect postgres    not verified

                                                        qbuild sql "…" --no-cross-check      faster, less sure
BOTH:  --model coder|fast|chat   --json   (exit 0 = verified)
```
