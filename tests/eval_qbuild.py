#!/usr/bin/env python3
"""Accuracy evaluation for qbuild with HIDDEN answers (the model never sees the test data).

  python3 tests/eval_qbuild.py                 evaluate with the loaded model
  python3 tests/eval_qbuild.py --model fast    evaluate a specific model (coder | fast | chat)
  python3 tests/eval_qbuild.py --only regex    just the regex tasks (or: --only sql)

Regex: qbuild gets ONLY the description; its pattern must fullmatch every hidden positive and no hidden negative.
SQL:   qbuild answers questions about examples/shop.db; its rows must equal a hand-written reference query
       (column order/naming ignored, row order checked only where the question asks for an order).
Also reports "verified but wrong" (qbuild said ✓ but the hidden check failed) = false confidence.
Results are written to tests/results/eval-results-<model>.json.
"""
import argparse, json, os, re, shutil, sqlite3, subprocess, sys, tempfile, time
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(ROOT, "qbuild")
SHOP_DB = os.path.join(ROOT, "examples", "shop.db")

# (description, hidden positives, hidden negatives)
REGEX_TASKS = [
    ("a US ZIP code: 5 digits, optionally followed by a hyphen and 4 digits",
     ["12345", "12345-6789", "00501"], ["1234", "123456", "12345-678", "12345-", "abcde"]),
    ("an ISO date YYYY-MM-DD with month 01-12 and day 01-31",
     ["2026-10-26", "1999-01-31", "2000-12-01"], ["2026-13-01", "2026-00-10", "2026-1-1", "26-10-26", "2026-10-32"]),
    ("a 24-hour time HH:MM from 00:00 to 23:59, always two digits for hours and minutes",
     ["00:00", "09:05", "23:59", "14:30"], ["24:00", "9:05", "12:60", "1200", "23:5"]),
    ("a hex colour: # followed by exactly 3 or exactly 6 hex digits, any letter case",
     ["#fff", "#A1b2C3", "#000000"], ["fff", "#ffff", "#ggg", "#12345", "#1234567"]),
    ("an IPv4 address where each of the 4 dot-separated octets is a number from 0 to 255",
     ["192.168.1.1", "0.0.0.0", "255.255.255.255", "10.20.30.40"], ["256.1.1.1", "1.2.3", "1.2.3.4.5", "a.b.c.d", "300.1.1.1"]),
    ("a semantic version: three non-negative integers separated by dots, optionally followed by a hyphen "
     "and a pre-release tag made of letters, digits and dots",
     ["1.2.3", "10.0.1-beta.2", "0.0.1-rc1"], ["1.2", "1.2.3.", "v1.2.3", "1.2.3-", "1..3"]),
    ("a lowercase snake_case identifier: starts with a lowercase letter; lowercase letters and digits, "
     "with words separated by single underscores; no leading, trailing or double underscores",
     ["user_id", "a", "x2_y", "total_count_2"], ["User_id", "_id", "id_", "user__id", "2x"]),
    ("a GitHub-style username: 1 to 39 characters of letters, digits or hyphens; cannot start or end with a "
     "hyphen and cannot contain two hyphens in a row",
     ["octocat", "a", "my-name", "A1-b2"], ["-abc", "abc-", "my--name", "a_b", "x" * 40]),
    ("an integer with optional leading minus sign and optional comma thousands separators, e.g. 1,234,567 "
     "(if commas are used they must be in every group of three)",
     ["0", "-42", "1234567", "1,234,567", "999"], ["1,23", "12,345,67", "1,,234", "+-1", "1,2345"]),
    ("an email address: local part of letters, digits, dots, underscores, plus signs or hyphens; then @; "
     "then a domain containing at least one dot, ending in a top-level domain of 2 or more letters",
     ["a.b+c@example.com", "x@sub.domain.io", "first_last@test.org"], ["a@b", "@example.com", "a@example.c", "a b@example.com", "a@@x.com"]),
    ("a MAC address: six pairs of hex digits separated by colons, any letter case",
     ["00:1A:2b:3C:4d:5E", "ff:ff:ff:ff:ff:ff"], ["00:1A:2B:3C:4D", "00-1A-2B-3C-4D-5E", "00:1A:2B:3C:4D:5G", "001A2B3C4D5E"]),
    ("a UUID in the 8-4-4-4-12 hex-digit format with hyphens, any letter case",
     ["123e4567-e89b-12d3-a456-426614174000", "ABCDEF01-2345-6789-ABCD-EF0123456789"],
     ["123e4567e89b12d3a456426614174000", "123e4567-e89b-12d3-a456-42661417400", "g23e4567-e89b-12d3-a456-426614174000"]),
    ("a US dollar price: a $ sign, a whole number of dollars (optionally with comma thousands separators), "
     "and optionally a dot followed by exactly 2 digits of cents",
     ["$5", "$19.99", "$1,299.00", "$1000"], ["5", "$19.9", "$1,29", "$.99", "$19.999"]),
    ("a Markdown heading line: 1 to 6 # characters, then one space, then at least one more character",
     ["# Title", "###### Small", "## Two words"], ["####### too many", "#NoSpace", " # indented", "#"]),
    ("a git commit hash: 7 to 40 lowercase hexadecimal characters",
     ["abc1234", "0123456789abcdef0123456789abcdef01234567"], ["abc123", "ABC1234", "g12345z", "a" * 41]),
    ("a password with at least 8 characters that contains at least one lowercase letter, at least one "
     "uppercase letter and at least one digit",
     ["Passw0rd", "aB3xxxxx", "XYZabc123"], ["password", "PASSWORD1", "Pass1", "passw0rd", "PassWord"]),
    ("an Indian mobile number: optional +91 prefix, followed by 10 digits where the first digit is 6, 7, 8 or 9",
     ["9876543210", "+919876543210", "6000000000"], ["5876543210", "987654321", "+9198765432100", "91 9876543210"]),
    ("an image file name ending in .jpg, .jpeg or .png, case-insensitive, with no slashes in it",
     ["photo.JPG", "a.png", "my.pic.jpeg"], ["photo.gif", "dir/photo.png", "photojpg", "photo.pngx"]),
    ("exactly one of these uppercase log levels: DEBUG, INFO, WARN, WARNING, ERROR",
     ["INFO", "WARN", "WARNING", "ERROR"], ["info", "WARN!", "ERRORS", "TRACE", "INFOX"]),
    ("a Roman numeral for a number from 1 to 3999 in standard subtractive form",
     ["XIV", "MMMCMXCIX", "IV", "XL", "MCMXC"], ["IIII", "VX", "IC", "MMMM", "XXXX"]),
]

# (question, reference SQL, ordered?)
SQL_TASKS = [
    ("How many customers are there?", "SELECT count(*) FROM customers", False),
    ("List the names of all products in the electronics category, alphabetically.",
     "SELECT name FROM products WHERE category='electronics' ORDER BY name", True),
    ("Number of orders for each status.", "SELECT status, count(*) FROM orders GROUP BY status", False),
    ("Total revenue (quantity times unit price) from all orders that are not cancelled.",
     "SELECT SUM(oi.quantity*p.price) FROM order_items oi JOIN orders o ON o.id=oi.order_id "
     "JOIN products p ON p.id=oi.product_id WHERE o.status<>'cancelled'", False),
    ("The 3 products with the highest total quantity sold in orders that are not cancelled, with that quantity.",
     "SELECT p.name, SUM(oi.quantity) q FROM order_items oi JOIN orders o ON o.id=oi.order_id JOIN products p "
     "ON p.id=oi.product_id WHERE o.status<>'cancelled' GROUP BY p.id ORDER BY q DESC LIMIT 3", False),  # tie at top
    ("Names of customers who have never placed an order.",
     "SELECT name FROM customers WHERE id NOT IN (SELECT customer_id FROM orders)", False),
    ("Average order value for orders that are not cancelled, where an order's value is the sum of quantity "
     "times unit price of its items.",
     "SELECT AVG(v) FROM (SELECT SUM(oi.quantity*p.price) v FROM order_items oi JOIN orders o ON o.id=oi.order_id "
     "JOIN products p ON p.id=oi.product_id WHERE o.status<>'cancelled' GROUP BY o.id)", False),
    ("Number of customers in each city.", "SELECT city, count(*) FROM customers GROUP BY city", False),
    ("Number of orders per month in 2026, with the month as YYYY-MM, in month order.",
     "SELECT strftime('%Y-%m', ordered_at) m, count(*) FROM orders WHERE ordered_at LIKE '2026-%' GROUP BY m ORDER BY m", True),
    ("The most expensive product: its name and price.",
     "SELECT name, price FROM products ORDER BY price DESC LIMIT 1", True),
    ("Customers who spent more than 50000 in total on orders that are not cancelled: name and total spent, "
     "highest first.",
     "SELECT c.name, SUM(oi.quantity*p.price) t FROM customers c JOIN orders o ON o.customer_id=c.id JOIN order_items oi "
     "ON oi.order_id=o.id JOIN products p ON p.id=oi.product_id WHERE o.status<>'cancelled' GROUP BY c.id "
     "HAVING t>50000 ORDER BY t DESC", True),
    ("How many distinct customers have ordered at least one product from the home category?",
     "SELECT count(DISTINCT o.customer_id) FROM orders o JOIN order_items oi ON oi.order_id=o.id "
     "JOIN products p ON p.id=oi.product_id WHERE p.category='home'", False),
    ("Revenue (quantity times unit price) per product category for orders that are not cancelled, highest first.",
     "SELECT p.category, SUM(oi.quantity*p.price) r FROM order_items oi JOIN orders o ON o.id=oi.order_id "
     "JOIN products p ON p.id=oi.product_id WHERE o.status<>'cancelled' GROUP BY p.category ORDER BY r DESC", True),
    ("Orders that contain 3 or more different products: the order id and the number of different products.",
     "SELECT order_id, count(DISTINCT product_id) FROM order_items GROUP BY order_id HAVING count(DISTINCT product_id)>=3", False),
    ("For each customer who has placed at least one order, their name and the date of their most recent order.",
     "SELECT c.name, MAX(o.ordered_at) FROM customers c JOIN orders o ON o.customer_id=c.id GROUP BY c.id", False),
]


# ── harder sets (python3 tests/eval_qbuild.py --set hard) ─────────────────────
HARD_REGEX_TASKS = [
    ("a US phone number in exactly one of these forms: (555) 123-4567, 555-123-4567 or 555.123.4567 "
     "(the separators in one number must be consistent)",
     ["(555) 123-4567", "555-123-4567", "555.123.4567", "(212) 555-0100"],
     ["555-123.4567", "(555)123-4567", "5551234567", "555-1234-567", "(555) 123.4567"]),
    ("a 12-hour clock time like 9:05 AM or 12:30 pm: hour 1-12 without a leading zero, a colon, two-digit "
     "minutes 00-59, one space, then AM or PM in any letter case",
     ["9:05 AM", "12:30 pm", "1:00 Pm", "11:59 PM"], ["13:00 PM", "09:05 AM", "9:5 AM", "9:05AM", "0:30 AM", "9:60 AM"]),
    ("a double-quoted string literal: starts and ends with a double quote; inside, any characters except an "
     "unescaped double quote or backslash, where backslash escapes like \\\" and \\\\ are allowed",
     ['"hello"', '"say \\"hi\\""', '""', '"back\\\\slash"'], ['"unterminated', '"a"b"', "hello", '"end\\"', "'single'"]),
    ("a decimal number literal: optional + or - sign, then digits with an optional fractional part (or a "
     "leading dot followed by digits), then an optional exponent: e or E, optional sign, digits",
     ["3.14", "-0.5", ".5", "1e10", "2.5E-3", "+7", "10."], ["1.2.3", "e10", "1e", "--1", ".", "1e1.5", "+-2"]),
    ("a CSS colour: #rgb or #rrggbb hex (any case), or rgb(r, g, b) where each value is 0-255, with optional "
     "spaces after the commas",
     ["#fff", "#A1b2C3", "rgb(0, 128, 255)", "rgb(255,255,255)"], ["rgb(256, 0, 0)", "rgb(0,0)", "#ffff", "rgba(0,0,0,1)", "rgb( 0,0,0)"]),
    ("a URL slug: lowercase letters and digits forming words separated by single hyphens, 3 to 50 characters long",
     ["my-post", "abc", "post-2026-10", "a1-b2-c3"], ["ab", "My-post", "my--post", "-post", "post-", "a" * 51]),
    ("a date DD/MM/YYYY where the day is valid for the month, ignoring leap years: February has at most 28 days; "
     "April, June, September and November have 30; the other months have 31",
     ["31/01/2026", "28/02/2026", "30/04/2026", "31/12/1999"], ["31/04/2026", "29/02/2026", "32/01/2026", "00/10/2026", "31/06/2026"]),
    ("any line of text that does NOT contain the text 'secret' in any letter case",
     ["hello world", "my token", "sec ret", ""], ["secret", "TopSecret", "a SECRET b", "secrets"]),
]

HARD_SQL_TASKS = [
    ("For each product category, the best-selling product by total quantity in orders that are not cancelled: "
     "category, product name and that quantity.",
     "SELECT category, name, q FROM (SELECT p.category, p.name, SUM(oi.quantity) q, RANK() OVER (PARTITION BY "
     "p.category ORDER BY SUM(oi.quantity) DESC) r FROM order_items oi JOIN orders o ON o.id=oi.order_id JOIN products "
     "p ON p.id=oi.product_id WHERE o.status<>'cancelled' GROUP BY p.id) WHERE r=1", False),
    ("Each customer's share of the total revenue from non-cancelled orders, as a percentage rounded to 1 decimal "
     "place: customer name and percentage. Revenue is quantity times unit price.",
     "SELECT c.name, ROUND(100.0*SUM(oi.quantity*p.price)/(SELECT SUM(oi2.quantity*p2.price) FROM order_items oi2 "
     "JOIN orders o2 ON o2.id=oi2.order_id JOIN products p2 ON p2.id=oi2.product_id WHERE o2.status<>'cancelled'),1) "
     "FROM customers c JOIN orders o ON o.customer_id=c.id JOIN order_items oi ON oi.order_id=o.id JOIN products p "
     "ON p.id=oi.product_id WHERE o.status<>'cancelled' GROUP BY c.id", False),  # rounded ties
    ("Customers whose first order was placed on or after 2026-03-01: name and the date of their first order.",
     "SELECT c.name, MIN(o.ordered_at) f FROM customers c JOIN orders o ON o.customer_id=c.id GROUP BY c.id "
     "HAVING f >= '2026-03-01'", False),
    ("Monthly revenue from non-cancelled orders in 2026 with a running total: month as YYYY-MM, that month's "
     "revenue, and the cumulative revenue up to and including that month, in month order.",
     "SELECT m, rev, SUM(rev) OVER (ORDER BY m) FROM (SELECT strftime('%Y-%m', o.ordered_at) m, SUM(oi.quantity*p.price) "
     "rev FROM orders o JOIN order_items oi ON oi.order_id=o.id JOIN products p ON p.id=oi.product_id WHERE "
     "o.status<>'cancelled' AND o.ordered_at LIKE '2026-%' GROUP BY m) ORDER BY m", True),
    ("Names of products that have never appeared in a cancelled order.",
     "SELECT name FROM products WHERE id NOT IN (SELECT oi.product_id FROM order_items oi JOIN orders o ON "
     "o.id=oi.order_id WHERE o.status='cancelled')", False),
    ("Customers who have ordered at least one electronics product and at least one home product: their names.",
     "SELECT c.name FROM customers c WHERE EXISTS (SELECT 1 FROM orders o JOIN order_items oi ON oi.order_id=o.id "
     "JOIN products p ON p.id=oi.product_id WHERE o.customer_id=c.id AND p.category='electronics') AND EXISTS "
     "(SELECT 1 FROM orders o JOIN order_items oi ON oi.order_id=o.id JOIN products p ON p.id=oi.product_id WHERE "
     "o.customer_id=c.id AND p.category='home')", False),
    ("The second most expensive product: its name and price.",
     "SELECT name, price FROM products ORDER BY price DESC LIMIT 1 OFFSET 1", True),
    ("Number of orders for each day of the week, using SQLite's day-of-week number (0 = Sunday to 6 = Saturday), "
     "in day order.",
     "SELECT CAST(strftime('%w', ordered_at) AS INTEGER) d, count(*) FROM orders GROUP BY d ORDER BY d", True),
    ("For each city, the average number of orders per customer living in that city, counting customers with no "
     "orders as zero, rounded to 2 decimal places: city and average.",
     "SELECT c.city, ROUND(AVG(n),2) FROM customers c JOIN (SELECT cu.id, count(o.id) n FROM customers cu LEFT JOIN "
     "orders o ON o.customer_id=cu.id GROUP BY cu.id) x ON x.id=c.id GROUP BY c.city", False),
    ("Orders whose total value (sum of quantity times unit price) is greater than the average order total across "
     "all orders, including cancelled ones: order id and total value.",
     "SELECT order_id, t FROM (SELECT oi.order_id, SUM(oi.quantity*p.price) t FROM order_items oi JOIN products p ON "
     "p.id=oi.product_id GROUP BY oi.order_id) WHERE t > (SELECT AVG(t2) FROM (SELECT SUM(oi.quantity*p.price) t2 FROM "
     "order_items oi JOIN products p ON p.id=oi.product_id GROUP BY oi.order_id))", False),
]


def norm(v):
    if isinstance(v, float):
        return round(v, 2)
    if isinstance(v, str) and re.fullmatch(r"-?\d+(\.\d+)?", v):
        return round(float(v), 2)
    return v


def rows_match(ref, got, ordered):
    """Match reference rows to qbuild rows, ignoring column names/order and extra columns qbuild may add."""
    ref = [[norm(v) for v in r] for r in ref]
    got = [[norm(v) for v in r] for r in (got or [])]
    if len(ref) != len(got):
        return False
    if not ref:
        return True
    gcols = list(zip(*got)) if got else []
    mapping, used = [], set()
    for rc in zip(*ref):  # pick, for each reference column, a qbuild column with the same values
        key = (lambda c: list(c)) if ordered else (lambda c: sorted(map(str, c)))
        cand = [j for j, gc in enumerate(gcols) if j not in used and key(gc) == key(rc)]
        if not cand:
            return False
        mapping.append(cand[0]); used.add(cand[0])
    projected = [tuple(r[j] for j in mapping) for r in got]
    ref_t = [tuple(r) for r in ref]
    return projected == ref_t if ordered else Counter(map(str, projected)) == Counter(map(str, ref_t))


def run_qbuild(args, model):
    t0 = time.time()
    r = subprocess.run([sys.executable, SCRIPT, "--json", *(["--model", model] if model else []), *args],
                       capture_output=True, text=True, timeout=900)
    secs = time.time() - t0
    try:
        return json.loads(r.stdout), secs, r.stderr
    except ValueError:
        return None, secs, (r.stderr or r.stdout)[-300:]


def eval_regex(model, tasks):
    out = []
    for desc, pos, neg in tasks:
        res, secs, err = run_qbuild(["regex", desc], model)
        rec = {"task": desc[:60], "seconds": round(secs, 1)}
        if not res:
            rec.update(correct=False, verified=False, error=err.strip().splitlines()[-1] if err else "no output")
        else:
            try:
                rx = re.compile(res["pattern"], (re.I if "i" in res.get("flags", "") else 0))
                fails = [s for s in pos if not rx.fullmatch(s)] + [s for s in neg if rx.fullmatch(s)]
            except re.error as e:
                fails = [f"compile error: {e}"]
            rec.update(pattern=res["pattern"], verified=res["verified"], attempts=res["attempts"],
                       correct=not fails, hidden_failures=fails)
        mark = "✓" if rec["correct"] else "✗"
        print(f"  {mark} regex  {rec['seconds']:5.1f}s  {rec['task']}" +
              ("" if rec["correct"] else f"   ← fails on {rec.get('hidden_failures') or rec.get('error')}"), flush=True)
        out.append(rec)
    return out


def eval_sql(model, tasks):
    tmp = tempfile.mkdtemp(prefix="qb-eval-")
    db = os.path.join(tmp, "shop.db")
    shutil.copy(SHOP_DB, db)
    con = sqlite3.connect(db)
    out = []
    try:
        for q, ref_sql, ordered in tasks:
            ref = con.execute(ref_sql).fetchall()
            res, secs, err = run_qbuild(["sql", q, "--db", db, "--run", "--limit", "1000"], model)
            rec = {"task": q[:60], "seconds": round(secs, 1)}
            if not res:
                rec.update(correct=False, verified=False, error=err.strip().splitlines()[-1] if err else "no output")
            else:
                rec.update(sql=" ".join(res["sql"].split()), verified=res["verified"], attempts=res["attempts"],
                           correct=rows_match(ref, res.get("rows"), ordered))
            mark = "✓" if rec["correct"] else "✗"
            print(f"  {mark} sql    {rec['seconds']:5.1f}s  {rec['task']}" +
                  ("" if rec["correct"] else f"   ← {rec.get('sql', rec.get('error'))[:120]}"), flush=True)
            out.append(rec)
    finally:
        con.close()
        shutil.rmtree(tmp)
    return out


def summary(name, recs):
    n = len(recs)
    correct = sum(r["correct"] for r in recs)
    verified = sum(bool(r.get("verified")) for r in recs)
    false_conf = sum(bool(r.get("verified")) and not r["correct"] for r in recs)
    first_try = sum(r.get("attempts") == 1 and r["correct"] for r in recs)
    avg = sum(r["seconds"] for r in recs) / n
    return {"kind": name, "tasks": n, "correct": correct, "accuracy_pct": round(100 * correct / n),
            "self_verified": verified, "verified_but_wrong": false_conf, "correct_first_try": first_try,
            "avg_seconds": round(avg, 1)}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--model")
    p.add_argument("--only", choices=["regex", "sql"])
    p.add_argument("--set", choices=["standard", "hard"], default="standard",
                   help="standard (20 regex + 15 SQL) or hard (8 regex + 10 SQL)")
    a = p.parse_args()
    label = (a.model or "loaded") + ("-hard" if a.set == "hard" else "")
    rx_tasks, sql_tasks = (HARD_REGEX_TASKS, HARD_SQL_TASKS) if a.set == "hard" else (REGEX_TASKS, SQL_TASKS)
    print(f"qbuild evaluation, model: {a.model or 'loaded'}, set: {a.set}")
    results = {}
    if a.only != "sql":
        print(f"\nREGEX ({len(rx_tasks)} tasks, hidden test strings)")
        results["regex"] = eval_regex(a.model, rx_tasks)
    if a.only != "regex":
        print(f"\nSQL ({len(sql_tasks)} questions, compared with reference queries)")
        results["sql"] = eval_sql(a.model, sql_tasks)
    sums = [summary(k, v) for k, v in results.items()]
    print("\n| kind | correct | accuracy | correct 1st try | self-verified | verified but wrong | avg time |")
    print("|---|---|---|---|---|---|---|")
    for s in sums:
        print(f"| {s['kind']} | {s['correct']}/{s['tasks']} | {s['accuracy_pct']}% | {s['correct_first_try']} | "
              f"{s['self_verified']} | {s['verified_but_wrong']} | {s['avg_seconds']} s |")
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    path = os.path.join(HERE, "results", f"eval-results-{label}.json")
    with open(path, "w") as f:
        json.dump({"model": label, "summary": sums, "results": results}, f, indent=2)
    print(f"\nsaved {path}")


if __name__ == "__main__":
    main()
