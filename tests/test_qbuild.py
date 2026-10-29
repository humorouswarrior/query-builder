#!/usr/bin/env python3
"""Tests for qbuild (regex/SQL builder).

  python3 tests/test_qbuild.py           all tests (needs `llm start` for the WithServer group)
  python3 tests/test_qbuild.py Offline   only the tests that don't need the server
"""
import hashlib, importlib.machinery, importlib.util, json, os, re, shutil, sqlite3, subprocess, sys, tempfile
import unittest, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(ROOT, "qbuild")
SHOP_SQL = os.path.join(ROOT, "examples", "shop.sql")
SHOP_DB = os.path.join(ROOT, "examples", "shop.db")

loader = importlib.machinery.SourceFileLoader("qbuild", SCRIPT)
spec = importlib.util.spec_from_loader("qbuild", loader)
qb = importlib.util.module_from_spec(spec)
loader.exec_module(qb)


def server_up():
    try:
        urllib.request.urlopen(qb.URL + "/health", timeout=3)
        return True
    except OSError:
        return False


def sha1(path):
    with open(path, "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()


def run(*args, env=None):
    return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True, timeout=900,
                          env={**os.environ, **(env or {})})


class Offline(unittest.TestCase):
    """Verification logic and safety rules, no server needed."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qb-test-")
        self.db = os.path.join(self.tmp, "shop.db")
        shutil.copy(SHOP_DB, self.db)
        with open(SHOP_SQL) as f:
            self.schema = f.read()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    # regex verification
    def test_regex_all_examples_pass(self):
        ans = {"pattern": r"\d{3}", "flags": "", "should_match": ["123"], "should_not_match": ["12", "abcd"]}
        rep = qb.check_regex(ans, ["999"], ["1234"])
        self.assertTrue(rep["ok"])
        self.assertEqual(len(rep["results"]), 5)

    def test_regex_user_example_failure_is_not_verified(self):
        ans = {"pattern": r"\d{3}", "flags": "", "should_match": ["123"], "should_not_match": []}
        rep = qb.check_regex(ans, ["12a"], [])
        self.assertFalse(rep["ok"])
        self.assertFalse(rep["user_ok"])
        self.assertIn("'12a' should match", rep["feedback"])

    def test_regex_model_self_contradiction_is_flagged_not_blamed_on_user(self):
        ans = {"pattern": r"\d{4}-\d{2}-\d{2}", "flags": "", "should_match": ["2026-01-01"],
               "should_not_match": ["2026-02-30"]}  # model example demands calendar validation
        rep = qb.check_regex(ans, ["2026-10-26"], [])
        self.assertFalse(rep["ok"])
        self.assertTrue(rep["user_ok"])
        self.assertEqual(rep["model_wrong"], 1)
        self.assertIn("drop or correct that example", rep["feedback"])

    def test_regex_compile_error_is_reported(self):
        rep = qb.check_regex({"pattern": "(unclosed", "flags": "", "should_match": [], "should_not_match": []})
        self.assertFalse(rep["ok"])
        self.assertIn("does not compile", rep["summary"])

    def test_regex_flags(self):
        rx = qb.compile_regex("abc", "i")
        self.assertTrue(rx.fullmatch("ABC"))

    # SQL safety + verification
    def test_read_only_detection(self):
        for s in ["SELECT 1", "  with t as (select 1) select * from t", "select * from orders where note='x'"]:
            self.assertTrue(qb.is_read_only(s), s)
        for s in ["DELETE FROM orders", "update customers set city='x'", "DROP TABLE t",
                  "SELECT 1; DELETE FROM orders", "insert into t values (1)", "PRAGMA writable_schema=1"]:
            self.assertFalse(qb.is_read_only(s), s)

    def test_schema_from_db_reads_tables(self):
        schema = qb.schema_from_db(self.db)
        for table in ["customers", "products", "orders", "order_items"]:
            self.assertIn(f"CREATE TABLE {table}", schema)

    def test_check_sql_good_query(self):
        ans = {"sql": "SELECT name, city FROM customers ORDER BY name",
               "sample_data": "INSERT INTO customers VALUES (1,'A','a@x.io','Pune','2026-01-01');"}
        rep = qb.check_sql(ans, self.schema, self.db, "sqlite")
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["sample_rows"], [("A", "Pune")])

    def test_check_sql_bad_column_fails_with_feedback(self):
        ans = {"sql": "SELECT nickname FROM customers", "sample_data": ""}
        rep = qb.check_sql(ans, self.schema, self.db, "sqlite")
        self.assertFalse(rep["ok"])
        self.assertIn("no such column", rep["feedback"])

    def test_check_sql_never_writes_to_real_db(self):
        before = sha1(self.db)
        ans = {"sql": "DELETE FROM orders", "sample_data": ""}
        qb.check_sql(ans, self.schema, self.db, "sqlite")
        self.assertEqual(before, sha1(self.db))

    def test_other_dialects_are_not_falsely_verified(self):
        rep = qb.check_sql({"sql": "SELECT 1", "sample_data": ""}, self.schema, None, "postgres")
        self.assertIn("skipped for postgres", rep["note"])
        self.assertEqual(rep["results"], [])

    # CLI errors
    def test_sql_needs_db_or_schema(self):
        r = run("sql", "anything")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--db", r.stderr)

    def test_server_down_message(self):
        r = run("regex", "digits", env={"LLM_PORT": "9"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("llm start", r.stderr)

    # independent tests, ranking, normalisation, hints
    def test_independent_tests_count_toward_verification(self):
        ans = {"pattern": r"[a-z]+", "flags": "", "should_match": ["abc"], "should_not_match": ["123"]}
        rep = qb.check_regex(ans, [], [], ["abc", "xyz"], ["ABC"])
        self.assertTrue(rep["core_ok"])
        rep = qb.check_regex({**ans, "pattern": r"[a-zA-Z]+"}, [], [], ["abc"], ["ABC"])  # test says ABC must fail
        self.assertFalse(rep["core_ok"])
        self.assertEqual(rep["tests_wrong"], 1)

    def test_ranking_user_beats_tests_beats_model(self):
        ans = {"pattern": r"\d+", "flags": "", "should_match": [], "should_not_match": ["42"]}  # model: 42 ✗
        rep = qb.check_regex(ans, ["42"], [], [], ["42"])  # user: 42 must match; test: 42 must not
        self.assertTrue(rep["core_ok"])  # the user's claim wins; contradicting test + model claims are overruled
        self.assertEqual([r["source"] for r in rep["results"] if r["overruled"]], ["tests", "model"])

    def test_normalize_moves_inline_flags_and_strips_anchors(self):
        for pat, flags, want_pat, want_flags in [("(?i)^(A|B)$", "", "(A|B)", "i"), (r"^\d+\$$", "", r"\d+\$", ""),
                                                 ("[a-z]+", "m", "[a-z]+", "m"), ("^(unclosed$", "", "^(unclosed$", "")]:
            a = qb.normalize({"pattern": pat, "flags": flags})
            self.assertEqual((a["pattern"], a["flags"]), (want_pat, want_flags), pat)

    def test_hints_for_case_and_length_mistakes(self):
        rep = qb.check_regex({"pattern": "(?i)INFO|WARN", "flags": ""}, [], [], ["INFO", "WARN"], ["info"])
        self.assertIn("case-sensitive", rep["feedback"])
        rep = qb.check_regex({"pattern": "[a-z]{2,5}", "flags": ""}, [], [], ["a", "abc"], [])
        self.assertIn("minimum length", rep["feedback"])

    def test_read_only_ignores_keywords_in_strings_and_comments(self):
        for s in ["SELECT * FROM orders WHERE status = 'replace'", "select updated_at, created_at from t",
                  "SELECT 1 -- delete later", 'select "drop" from t', "SELECT 1;"]:
            self.assertTrue(qb.is_read_only(s), s)
        for s in ["SELECT 1; SELECT 2", "WITH x AS (SELECT 1) DELETE FROM t", "select 1 /* ok */; drop table t"]:
            self.assertFalse(qb.is_read_only(s), s)

    # adaptive retries + SQL cross-check (fake model, no server)
    def _fake(self, replies):
        it = iter(replies)
        original = qb.ask_json
        qb.ask_json = lambda *a, **k: (lambda r: (r, json.dumps(r)))(next(it))
        return original

    def test_same_result_ignores_order_and_extra_columns(self):
        self.assertTrue(qb.same_result([("a", 1), ("b", 2)], [(2, "b", "x"), (1, "a", "y")]))
        self.assertFalse(qb.same_result([("a", 1)], [("a", 2)]))
        self.assertFalse(qb.same_result([("a",)], [("a",), ("b",)]))
        self.assertTrue(qb.same_result([(1.004,)], [(1.0,)]))

    def test_retries_extend_only_while_improving(self):
        bad_counts = iter([5, 4, 3, 2, 1])  # keeps improving → may use all 5 attempts
        original = self._fake([{"x": i} for i in range(6)])
        try:
            verify = lambda ans: {"ok": False, "n_bad": next(bad_counts), "summary": "s", "feedback": "f"}
            _, _, attempts = qb.solve("m", "sys", "task", {}, verify, "x")
            self.assertEqual(attempts, 5)
            stuck = iter([3, 3, 3, 3, 3])  # no progress → stops at the normal budget
            qb.ask_json = lambda *a, **k: ({"x": 1}, "{}")
            verify = lambda ans: {"ok": False, "n_bad": next(stuck), "summary": "s", "feedback": "f"}
            _, _, attempts = qb.solve("m", "sys", "task", {}, verify, "x")
            self.assertEqual(attempts, 3)
        finally:
            qb.ask_json = original

    def test_cross_check_agree(self):
        primary = {"sql": "SELECT count(*) FROM customers", "explanation": "", "sample_data": ""}
        original = self._fake([{"sql": "SELECT count(id) FROM customers", "explanation": "", "sample_data": ""}])
        try:
            ans, status, _ = qb.cross_check("m", "sys", self.schema, "how many customers?", primary, self.db)
            self.assertEqual(status, "agree")
            self.assertIs(ans, primary)
        finally:
            qb.ask_json = original

    def test_cross_check_disagreement_is_reconciled_or_flagged(self):
        wrong = {"sql": "SELECT count(*) FROM orders", "explanation": "", "sample_data": ""}
        alt = {"sql": "SELECT count(id) FROM customers", "explanation": "", "sample_data": ""}
        fixed = {"sql": "SELECT count(*) FROM customers", "explanation": "", "sample_data": ""}
        original = self._fake([alt, fixed])
        try:
            ans, status, _ = qb.cross_check("m", "sys", self.schema, "how many customers?", wrong, self.db)
            self.assertEqual(status, "reconciled")
            self.assertEqual(ans["sql"], fixed["sql"])
            qb.ask_json = original
            self._fake([alt, wrong])  # the model sticks with a third, unmatched answer → flagged
            ans, status, _ = qb.cross_check("m", "sys", self.schema, "how many customers?",
                                            {**wrong, "sql": "SELECT 999"}, self.db)
            self.assertEqual(status, "disagree")
        finally:
            qb.ask_json = original

    # input validation happens before any model call (LLM_PORT=9: would fail if the model were asked)
    def test_bad_inputs_fail_fast_with_clear_messages(self):
        notdb = os.path.join(self.tmp, "notdb.db")
        bad_sql = os.path.join(self.tmp, "bad.sql")
        empty_sql = os.path.join(self.tmp, "empty.sql")
        for path, text in [(notdb, "hello"), (bad_sql, "CREATE TABLE (oops"), (empty_sql, "")]:
            with open(path, "w") as f:
                f.write(text)
        cases = [(["sql", "x", "--db", "/nonexistent.db"], "database not found"),
                 (["sql", "x", "--db", notdb], "not a readable SQLite database"),
                 (["sql", "x", "--schema", "/nonexistent.sql"], "cannot read schema file"),
                 (["sql", "x", "--schema", bad_sql], "not valid SQLite schema SQL"),
                 (["sql", "x", "--schema", empty_sql], "defines no tables"),
                 (["sql", " ", "--db", self.db], "question is empty"),
                 (["sql", "x", "--db", self.db, "--run", "--limit", "0"], "--limit must be at least 1"),
                 (["regex", ""], "description is empty"),
                 (["regex", "digits", "--on", "/nonexistent.txt"], "cannot read --on file")]
        for args, message in cases:
            r = run(*args, env={"LLM_PORT": "9"})
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn(message, r.stderr, args)
            self.assertNotIn("Traceback", r.stderr, args)


@unittest.skipUnless(server_up(), "local LLM server not running (llm start)")
class WithServer(unittest.TestCase):
    """End-to-end with the local model."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qb-test-")
        self.db = os.path.join(self.tmp, "shop.db")
        shutil.copy(SHOP_DB, self.db)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_regex_meets_user_examples(self):
        r = run("--json", "regex", "a hex colour like #fff or #A1B2C3",
                "-m", "#fff", "-m", "#A1B2C3", "-n", "fff", "-n", "#abcd", "-n", "#GGG")
        out = json.loads(r.stdout)
        print(f"\n  hex colour → {out['pattern']}  (attempts: {out['attempts']})")
        self.assertTrue(out["verified_against_user_examples"])
        rx = re.compile(out["pattern"], re.I if "i" in out["flags"] else 0)
        for s in ["#fff", "#A1B2C3"]:
            self.assertTrue(rx.fullmatch(s), s)
        for s in ["fff", "#abcd", "#GGG"]:
            self.assertFalse(rx.fullmatch(s), s)

    def test_regex_on_file(self):
        log = os.path.join(self.tmp, "app.log")
        with open(log, "w") as f:
            f.write("ok 10.0.0.1 login\nno ip here\nfail 192.168.1.20 timeout\n")
        r = run("regex", "an IPv4 address like 192.168.1.20", "-m", "10.0.0.1", "-n", "10.0.0", "--on", log)
        print(f"\n  IPv4 --on → {re.search(r'Matches in .*', r.stdout).group(0)}")
        self.assertIn("(2 lines", r.stdout)

    def test_sql_matches_independent_answer(self):
        r = run("--json", "sql", "top 3 customers by total spent on orders that are not cancelled; "
                "return name and total", "--db", self.db, "--run", "--limit", "3")
        out = json.loads(r.stdout)
        print(f"\n  SQL → {' '.join(out['sql'].split())[:110]}…")
        self.assertTrue(out["verified"], out["checks"])
        expected = sqlite3.connect(self.db).execute(
            "SELECT c.name FROM orders o JOIN customers c ON c.id=o.customer_id JOIN order_items oi ON oi.order_id=o.id "
            "JOIN products p ON p.id=oi.product_id WHERE o.status<>'cancelled' GROUP BY c.id "
            "ORDER BY SUM(oi.quantity*p.price) DESC LIMIT 3").fetchall()
        self.assertEqual([row[0] for row in out["rows"]], [e[0] for e in expected])

    def test_sql_delete_is_never_run(self):
        before = sha1(self.db)
        r = run("sql", "delete all cancelled orders", "--db", self.db, "--run")
        self.assertIn("not run", r.stdout)
        self.assertEqual(before, sha1(self.db))

    def test_sql_schema_mode_tests_on_sample_data(self):
        r = run("--json", "sql", "number of orders per status", "--schema", SHOP_SQL)
        out = json.loads(r.stdout)
        print(f"\n  --schema → {' '.join(out['sql'].split())}")
        self.assertTrue(out["verified"], out["checks"])
        self.assertTrue(any(c["check"] == "runs on the sample data" and c["ok"] for c in out["checks"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
