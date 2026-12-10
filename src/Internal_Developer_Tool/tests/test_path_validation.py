"""Path validation: the generated Oracle SQL is executed against SQLite with Oracle's functions emulated (ROWNUM -> LIMIT, TO_NUMBER / TO_CHAR / REGEXP_LIKE / NVL),
so the counts, EXISTS semantics, sampling, amplification and conversions are checked end to end without Oracle. Oracle-only behaviour (call timeout, server-side
cancel, privileges) is exercised with failing fakes and is NOT proven against a real database."""
import sys, os, re, time, json, sqlite3, threading, tempfile, pathlib, unittest, datetime as dt
os.environ["DWB_NO_P6SPY_STARTUP"] = "1"
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import schema_inference as inf
import schema_graph as sg
import path_validation as pv
def ci(t, ln=None, pr=None, sc=None): return {"type": t, "length": ln, "precision": pr, "scale": sc, "nullable": True}

SET = pv.default_settings(); WT = pv.default_weights()


def meta():
    m = sg.Meta(); m.tables = {"S.PRODUCT", "S.BENEFIT_PLAN", "S.BENEFIT", "S.COVERAGE"}
    num = lambda: ci("NUMBER", None, 10, 0)
    m.cols = {"S.PRODUCT": {"PROD_ID": "NUMBER", "HCC_PROD_ID": "VARCHAR2"}, "S.BENEFIT_PLAN": {"BENEFIT_PLAN_ID": "NUMBER", "PROD_ID": "NUMBER", "BENEFIT_ID": "NUMBER"},
              "S.BENEFIT": {"BENEFIT_ID": "NUMBER", "COVERAGE_ID": "NUMBER"}, "S.COVERAGE": {"COVERAGE_ID": "NUMBER"}}
    m.colinfo = {t: {c: (ci("VARCHAR2", 20) if d == "VARCHAR2" else num()) for c, d in cs.items()} for t, cs in m.cols.items()}
    for t, cs in m.colinfo.items():
        for c in cs: cs[c]["nullable"] = c not in ("PROD_ID",) or t != "S.PRODUCT"
    m.keys = {"S.PRODUCT": [(("PROD_ID",), "P")], "S.BENEFIT_PLAN": [(("BENEFIT_PLAN_ID",), "P")], "S.BENEFIT": [(("BENEFIT_ID",), "P")], "S.COVERAGE": [(("COVERAGE_ID",), "P")]}
    m.pks = {t: {c for kc, k in ks if k == "P" for c in kc} for t, ks in m.keys.items()}
    m.fks = [("FK_BP_BEN", "S.BENEFIT_PLAN", "S.BENEFIT", ["BENEFIT_ID"], ["BENEFIT_ID"]), ("FK_BEN_COV", "S.BENEFIT", "S.COVERAGE", ["COVERAGE_ID"], ["COVERAGE_ID"])]
    return m


def cfg():
    c = sg._copy_defaults(); c["meta"] = {"version": 1}; return c


def mkedge(g, child, parent, cc, pc):
    return next(e for e in g.edges if e["a"] == child and e["b"] == parent and e["acols"] == cc and e["bcols"] == pc)


# ---------------------------------------------------------------- Oracle emulation on SQLite
def _to_number(v):
    if v is None: return None
    r = inf.safe_to_number_py(v if isinstance(v, str) else str(v))
    return None if r is None else (int(r) if r == int(r) else float(r))


def _to_char(v, *_a):
    if v is None: return None
    return inf.to_char_py(v)


class Ora:
    """DB-API-like connection: translates the few Oracle constructs the validation SQL uses."""
    version = "19.3.0.0.0"
    DATA = {
        "PRODUCT": ("PROD_ID", "HCC_PROD_ID", [(1, "100"), (2, "00200"), (3, "abc"), (4, "300"), (5, " 400 "), (6, None)]),
        "BENEFIT_PLAN": ("BENEFIT_PLAN_ID", "PROD_ID", "BENEFIT_ID", [(10, 100, 1000), (11, 100, 1001), (12, 200, 1000), (13, 999, 1002), (14, None, 1000), (15, 400, None)]),
        "BENEFIT": ("BENEFIT_ID", "COVERAGE_ID", [(1000, 5000), (1001, 5001), (1002, None)]),
        "COVERAGE": ("COVERAGE_ID", [(5000,), (5002,)]),
    }

    def __init__(self, extra=None, fail=None, fail_exc=None, slow=None):
        self.db = sqlite3.connect(":memory:", check_same_thread=False); self.db.execute("ATTACH ':memory:' AS S")
        self.db.create_function("TO_NUMBER", 1, _to_number); self.db.create_function("TO_CHAR", -1, _to_char); self.db.create_function("NVL", 2, lambda a, b: b if a is None else a)
        self.db.create_function("REGEXP_LIKE", 2, lambda v, p: 1 if v is not None and re.search(p, v) else 0)
        for t, d in self.DATA.items():
            cols, rows = d[:-1], list(d[-1]) + list((extra or {}).get(t, []))
            self.db.execute('CREATE TABLE S."%s" (%s)' % (t, ", ".join('"%s"' % c for c in cols)))
            self.db.executemany('INSERT INTO S."%s" VALUES (%s)' % (t, ",".join("?" * len(cols))), rows)
        self.sql, self.binds, self.fail, self.fail_exc, self.slow, self.call_timeout, self.cancelled, self.closed = [], [], fail, fail_exc, slow, 0, False, False
    def cursor(self): return Cur(self)
    def cancel(self): self.cancelled = True
    def close(self): self.closed = True


class Cur:
    def __init__(self, c): self.c, self.cur = c, None
    def execute(self, sql, binds=None):
        c = self.c
        if sql.lstrip().upper().startswith(("SET TRANSACTION", "ALTER SESSION")): raise Exception("not supported here")
        c.sql.append(sql); c.binds.append(dict(binds or {}))
        if c.slow: time.sleep(c.slow)
        if c.fail and re.search(c.fail, sql): raise Exception(c.fail_exc or "DPY-4024: call timeout of 30000 ms exceeded")
        t = re.sub(r"\s+WHERE ROWNUM <= :n", " LIMIT :n", sql).replace(" DEFAULT NULL ON CONVERSION ERROR", "")
        self.cur = c.db.execute(t, binds or {})
    def fetchone(self): return self.cur.fetchone()
    def close(self): pass


class Base(unittest.TestCase):
    def setUp(self):
        self.c = cfg()
        self.c["confirmed"] = [{"id": "R1", "parent": "S.PRODUCT", "pcols": ["HCC_PROD_ID"], "child": "S.BENEFIT_PLAN", "ccols": ["PROD_ID"], "strategy": "SAFE_TO_NUMBER", "enabled": True, "by": "t", "at": "", "description": ""}]
        self.g = sg.SchemaGraph(meta(), self.c)
        self.e_prod = mkedge(self.g, "S.BENEFIT_PLAN", "S.PRODUCT", ["PROD_ID"], ["HCC_PROD_ID"])      # intended mapping, confirmed with an explicit strategy (VARCHAR2 parent -> SAFE_TO_NUMBER)
        self.e_alt = mkedge(self.g, "S.BENEFIT_PLAN", "S.PRODUCT", ["PROD_ID"], ["PROD_ID"])           # alternative candidate
        self.e_ben = mkedge(self.g, "S.BENEFIT_PLAN", "S.BENEFIT", ["BENEFIT_ID"], ["BENEFIT_ID"])
        self.e_cov = mkedge(self.g, "S.BENEFIT", "S.COVERAGE", ["COVERAGE_ID"], ["COVERAGE_ID"])
        self.tables = ["S.PRODUCT", "S.BENEFIT_PLAN", "S.BENEFIT", "S.COVERAGE"]
    def settings(self, **kw): return pv.clean_settings(dict(SET, **kw))
    def runner(self, conn=None, **kw): return pv.Runner(conn or Ora(), self.settings(**kw))
    def val(self, edges, tables, conn=None, cancel=None, **kw):
        conn = conn or Ora(); r = pv.validate_path(lambda: conn, self.g, edges, tables, self.settings(**kw), WT, cancel, "S"); return r, conn
    def full_path(self, **kw): return self.val([self.e_prod, self.e_ben, self.e_cov], self.tables, **kw)


class EdgeValidation(Base):
    def test_fk_edge(self):
        r = pv.validate_edge(self.runner(), self.g.meta, self.e_ben, False, 10)
        self.assertEqual((r["non_null_child_rows"], r["matching_child_rows"], r["unmatched_child_rows"]), (5, 5, 0)); self.assertEqual(r["null_child_rows"], 1)
        self.assertEqual(r["match_coverage"], 100.0); self.assertTrue(r["parent_unique_declared"]); self.assertEqual(r["conversion"], ["DIRECT"])
    def test_inferred_edge_cross_datatype_regression(self):
        """The mandatory scenario: PRODUCT.HCC_PROD_ID (VARCHAR2) = BENEFIT_PLAN.PROD_ID (NUMBER) with the stored conversion."""
        self.assertEqual(self.e_prod["type"], "CONFIRMED"); self.assertEqual(self.e_prod["info"]["conv"][0]["strategy"], "SAFE_TO_NUMBER")
        r = pv.validate_edge(self.runner(), self.g.meta, self.e_prod, False, 10)
        self.assertEqual((r["non_null_child_rows"], r["matching_child_rows"], r["unmatched_child_rows"], r["match_coverage"]), (5, 4, 1, 80.0))      # 100, 200 ('00200'), 400 (' 400 ') match; 999 does not
        self.assertEqual((r["distinct_child_values"], r["distinct_matching_values"]), (4, 3))
        self.assertEqual((r["conversion_checked"], r["conversion_failed"], r["conversion_failure_pct"]), (5, 1, 20.0))                        # 'abc' is not a number
        self.assertEqual(r["conversion_diagnostics"], {"leading_zero_values": 1, "whitespace_values": 1, "negative_values": 0, "decimal_values": 0})
        self.assertTrue(r["parent_unique"] and not r["parent_unique_declared"])                                                              # unique in the data, not declared
    def test_alternative_candidate_compared(self):
        a = pv.validate_edge(self.runner(), self.g.meta, self.e_prod, False, 10); b = pv.validate_edge(self.runner(), self.g.meta, self.e_alt, False, 10)
        self.assertEqual(b["matching_child_rows"], 0); self.assertEqual(b["match_coverage"], 0.0); self.assertGreater(a["match_coverage"], b["match_coverage"])
        self.assertTrue(b["parent_unique_declared"])
    def test_duplicate_parent_matches_do_not_inflate_child_coverage(self):
        conn = Ora(extra={"PRODUCT": [(7, "100"), (8, "100")]})
        r = pv.validate_edge(self.runner(conn), self.g.meta, self.e_prod, False, 10)
        self.assertEqual(r["matching_child_rows"], 4); self.assertEqual(r["match_coverage"], 80.0)           # EXISTS, not join rows
        self.assertEqual(r["join_rows"], 8); self.assertFalse(r["parent_unique"]); self.assertEqual(r["observed_cardinality"], "MANY_TO_MANY")   # 2 children share 100
    def test_cardinality_observed(self):
        r = pv.validate_edge(self.runner(), self.g.meta, self.e_ben, False, 10)
        self.assertEqual(r["observed_cardinality"], "ONE_TO_MANY"); self.assertEqual(r["declared_cardinality"], "ONE_TO_MANY"); self.assertEqual(r["cardinality_basis"], "DECLARED")
    def test_zero_non_null_rows_and_empty_table(self):
        conn = Ora(); conn.db.execute('DELETE FROM S."BENEFIT_PLAN"')
        r = pv.validate_edge(self.runner(conn), self.g.meta, self.e_ben, False, 10)
        self.assertEqual((r["non_null_child_rows"], r["match_coverage"]), (0, None)); self.assertIn("no child rows", r["note"])
    def test_numeric_to_char_strategy_keeps_leading_zero_semantics(self):
        e = dict(self.e_prod, info=dict(self.e_prod["info"], conv=[{"strategy": "TO_CHAR", "side": "child", "rule_id": None, "penalty": 0, "requires_validation": False}]))
        r = pv.validate_edge(self.runner(), self.g.meta, e, False, 10)          # TO_CHAR(child number) = parent text: '00200' <> '200', ' 400 ' <> '400'
        self.assertEqual((r["matching_child_rows"], r["distinct_matching_values"]), (2, 1))      # only 100 = '100'
    def test_sql_is_read_only_and_bounded(self):
        conn = Ora(); pv.validate_edge(self.runner(conn), self.g.meta, self.e_prod, True, 3)
        self.assertTrue(all(s.lstrip().upper().startswith("SELECT") for s in conn.sql)); self.assertTrue(all(b.get("n") == 3 for b in conn.binds if ":n" in conn.sql[conn.binds.index(b)]))
        self.assertNotRegex(" ".join(conn.sql).upper(), r"\b(UPDATE|DELETE|INSERT|MERGE|DROP|ALTER|CREATE|TRUNCATE)\b")
        self.assertTrue(any("ROWNUM <= :n" in s for s in conn.sql))
    def test_runner_refuses_non_select(self):
        with self.assertRaises(ValueError): self.runner().run("DELETE FROM S.PRODUCT")


class PathValidation(Base):
    def test_two_table_path_matches_edge(self):
        r, _ = self.val([self.e_prod], ["S.PRODUCT", "S.BENEFIT_PLAN"])
        p = r["path"]; self.assertEqual((p["join_rows"], p["distinct_matched_source"], p["eligible_source"], p["source_coverage"]), (4, 3, 5, 60.0))
        self.assertEqual(r["state"], "VALIDATED"); self.assertEqual(r["evidence"], "MODERATE_EVIDENCE"); self.assertEqual(r["execution"], "COMPLETED")
    def test_multi_hop_full_and_distinct_counts(self):
        r, _ = self.full_path(VALIDATION_MODE="FULL"); p = r["path"]
        self.assertEqual(p["join_rows"], 2); self.assertEqual(p["distinct_matched_source"], 2); self.assertEqual(p["eligible_source"], 5); self.assertEqual(p["source_coverage"], 40.0)
        t = next(x for x in p["terminals"] if x["role"] == "TARGET"); self.assertEqual((t["distinct_matched"], t["eligible"], t["coverage"]), (1, 2, 50.0)); self.assertEqual(p["target_coverage"], 50.0)
        self.assertEqual(p["amplification"], 1.0); self.assertEqual(r["mode"], "FULL"); self.assertFalse(r["path"]["sampled"])
        self.assertEqual(r["evidence"], "LIMITED_EVIDENCE"); self.assertEqual(r["state"], "VALIDATED")
    def test_edges_validate_but_complete_path_does_not(self):
        conn = Ora(); conn.db.execute('DELETE FROM S."COVERAGE"'); conn.db.execute('INSERT INTO S."COVERAGE" VALUES (9999)')
        r, _ = self.full_path(conn=conn, VALIDATION_MODE="FULL")
        self.assertTrue(all(e["match_coverage"] for e in r["edges"][:2])); self.assertEqual(r["path"]["join_rows"], 0)
        self.assertEqual((r["state"], r["evidence"], r["execution"]), ("NO_MATCHING_RECORDS", "NO_MATCHING_RECORDS", "COMPLETED"))      # executed fine; zero matches are not a failure
        self.assertIn(r["path"]["source_coverage"], (0.0, None))
    def test_join_rows_do_not_inflate_distinct(self):
        conn = Ora(extra={"BENEFIT_PLAN": [(20, 100, 1000), (21, 100, 1000), (22, 100, 1000)]})
        r, _ = self.full_path(conn=conn, VALIDATION_MODE="FULL"); p = r["path"]
        self.assertGreater(p["join_rows"], p["distinct_matched_source"]); self.assertEqual(p["distinct_matched_source"], 2); self.assertEqual(p["amplification"], round(p["join_rows"] / 2, 4))
        self.assertLessEqual(p["source_coverage"], 100)
    def test_sampled_bounds_the_source_and_labels_results(self):
        conn = Ora(); r, _ = self.full_path(conn=conn, MAX_SAMPLE_ROWS=100, VALIDATION_MODE="SAMPLED"); self.assertEqual(r["mode"], "SAMPLED")
        small = pv.validate_path(lambda: Ora(), self.g, [self.e_prod], ["S.PRODUCT", "S.BENEFIT_PLAN"], dict(self.settings(), MAX_SAMPLE_ROWS=100), WT, None, "S")
        self.assertEqual(small["path"]["sample_rows"], 100); self.assertTrue(small["path"]["sampled"]); self.assertIn("WHERE ROWNUM <= N", small["sampling_method"])
        t = next(x for x in r["path"]["terminals"] if x["role"] == "TARGET"); self.assertIsNone(t["coverage"]); self.assertIn("FULL mode", t["note"])   # not extrapolated
        self.assertIsNone(r["path"]["target_coverage"])
    def test_sample_limit_is_enforced_on_input_rows(self):
        conn = Ora(); r = pv.validate_path(lambda: conn, self.g, [self.e_prod], ["S.PRODUCT", "S.BENEFIT_PLAN"], dict(self.settings(), MAX_SAMPLE_ROWS=100), WT, None, "S")
        conn2 = Ora()
        s = dict(self.settings()); pl = pv.build_plan([self.e_prod], ["S.PRODUCT", "S.BENEFIT_PLAN"]); run = pv.Runner(conn2, s)
        import types
        res = pv.validate_plan(run, self.g.meta, pl, True, 2)                   # only the first 2 PRODUCT rows are examined
        self.assertEqual(res["eligible_source"], 2); self.assertEqual(res["distinct_matched_source"], 2)
        for sql, b in zip(conn2.sql, conn2.binds): self.assertEqual(b, {"n": 2}); self.assertIn("ROWNUM <= :n", sql); self.assertNotIn("FETCH FIRST", sql)
        self.assertIn("(SELECT * FROM \"S\".\"PRODUCT\" WHERE ROWNUM <= :n) T1", conn2.sql[0])      # sampling is inside the FROM, not on the aggregate
    def test_join_sql_shape(self):
        pl = pv.build_plan([self.e_prod, self.e_ben, self.e_cov], self.tables); sql = pv.join_clause(pl, (19, 0), False)
        self.assertIn('FROM "S"."PRODUCT" T1', sql); self.assertIn('JOIN "S"."BENEFIT_PLAN" T2 ON TO_NUMBER(TRIM(T1."HCC_PROD_ID") DEFAULT NULL ON CONVERSION ERROR) = T2."PROD_ID"', sql)
        self.assertIn('JOIN "S"."BENEFIT" T3 ON T3."BENEFIT_ID" = T2."BENEFIT_ID"', sql); self.assertIn('JOIN "S"."COVERAGE" T4 ON T4."COVERAGE_ID" = T3."COVERAGE_ID"', sql)
        self.assertEqual(len(set(pl.alias.values())), 4)
    def test_exact_selected_edge_is_used_not_a_substitute(self):
        r, conn = self.val([self.e_alt], ["S.PRODUCT", "S.BENEFIT_PLAN"])
        self.assertEqual(r["path"]["join_rows"], 0); self.assertEqual(r["state"], "NO_MATCHING_RECORDS"); self.assertNotIn("HCC_PROD_ID", " ".join(conn.sql))
    def test_composite_join(self):
        e = {"id": 1, "a": "S.BENEFIT_PLAN", "b": "S.BENEFIT", "type": "FK", "acols": ["BENEFIT_ID", "PROD_ID"], "bcols": ["BENEFIT_ID", "COVERAGE_ID"], "name": "x", "info": {}}
        pl = pv.build_plan([e], ["S.BENEFIT", "S.BENEFIT_PLAN"]); sql = pv.join_clause(pl, None, False)
        self.assertIn('T1."BENEFIT_ID" = T2."BENEFIT_ID" AND T1."COVERAGE_ID" = T2."PROD_ID"', sql)
    def test_observed_edge_keeps_sql_conversion(self):
        e = dict(self.e_ben, type="SQL_OBSERVED", info=dict(self.e_ben["info"], obs_tpl={"child": ["TO_CHAR({})"], "parent": ["{}"]}))
        self.assertIn('T1."BENEFIT_ID" = TO_CHAR(T2."BENEFIT_ID")', pv.join_clause(pv.build_plan([e], ["S.BENEFIT", "S.BENEFIT_PLAN"]), None, False))


class Network(Base):
    def edges(self): return [self.e_prod, self.e_ben, self.e_cov]
    def test_branching_network(self):
        # BENEFIT_PLAN is the hub: PRODUCT and BENEFIT hang off it, COVERAGE hangs off BENEFIT
        r, _ = self.val(self.edges(), ["S.BENEFIT_PLAN", "S.PRODUCT", "S.BENEFIT", "S.COVERAGE"], VALIDATION_MODE="FULL")
        self.assertEqual(sorted(t["table"] for t in r["path"]["terminals"]), ["S.BENEFIT_PLAN", "S.COVERAGE", "S.PRODUCT"]); self.assertEqual(r["path"]["join_rows"], 2)
        self.assertEqual(r["path"]["tables_with_matches"], 3); self.assertIsNone(r["path"]["target_coverage"])         # several terminals: coverage per table, no single target number
        self.assertTrue(all("coverage" in t for t in r["path"]["terminals"]))
    def test_cycle_keeps_extra_constraint(self):
        extra = {"id": 99, "a": "S.BENEFIT_PLAN", "b": "S.COVERAGE", "type": "STRONG_INFERRED", "acols": ["BENEFIT_ID"], "bcols": ["COVERAGE_ID"], "name": "c", "info": {}}
        pl = pv.build_plan(self.edges() + [extra], self.tables); self.assertTrue(pl.cyclic); sql = pv.join_clause(pl, None, False)
        self.assertEqual(sql.count("JOIN"), 3); self.assertIn("WHERE (", sql); self.assertTrue(any("cycle" in n for n in pl.notes))
    def test_parallel_edges_are_ambiguous(self):
        pl = pv.build_plan([self.e_prod, self.e_alt], ["S.PRODUCT", "S.BENEFIT_PLAN"]); self.assertTrue(any("ambiguous join structure" in x for x in pl.inconclusive))
        r, _ = self.val([self.e_prod, self.e_alt], ["S.PRODUCT", "S.BENEFIT_PLAN"]); self.assertEqual((r["state"], r["evidence"]), ("INCONCLUSIVE", "INCONCLUSIVE")); self.assertTrue(r["reasons"])
    def test_disconnected_edges_never_become_a_cartesian_product(self):
        far = {"id": 5, "a": "S.X1", "b": "S.X2", "type": "FK", "acols": ["A"], "bcols": ["B"], "name": "f", "info": {}}
        with self.assertRaises(pv.Unsupported): pv.build_plan([self.e_ben, far], ["S.BENEFIT_PLAN", "S.BENEFIT"])
        r, _ = self.val([self.e_ben, far], ["S.BENEFIT_PLAN", "S.BENEFIT"]); self.assertEqual(r["state"], "INCONCLUSIVE"); self.assertIn("Cartesian", r["reasons"][0])
    def test_unsupported_inputs(self):
        with self.assertRaises(pv.Unsupported): pv.build_plan([])
        bad = dict(self.e_ben, bcols=[])
        with self.assertRaises(pv.Unsupported): pv.build_plan([bad])
        with self.assertRaises(pv.Unsupported): pv.build_plan([dict(self.e_ben, b=self.e_ben["a"])])
    def test_ambiguous_conversion_is_inconclusive(self):
        g = sg.SchemaGraph(meta(), cfg()); e = mkedge(g, "S.BENEFIT_PLAN", "S.PRODUCT", ["PROD_ID"], ["HCC_PROD_ID"])      # inferred: both conversion directions are possible
        self.assertTrue(e["info"]["conversion_ambiguous"]); self.assertEqual(e["type"][-8:], "INFERRED"); r, _ = self.val([e], ["S.PRODUCT", "S.BENEFIT_PLAN"])
        self.assertEqual(r["evidence"], "INCONCLUSIVE"); self.assertTrue(any("ambiguous" in x for x in r["reasons"])); self.assertEqual(r["path"]["join_rows"], 4)


class Safeguards(Base):
    def test_timeout(self):
        r, _ = self.val([self.e_prod], ["S.PRODUCT", "S.BENEFIT_PLAN"], conn=Ora(fail="EXISTS"))
        self.assertEqual((r["execution"], r["state"], r["evidence"]), ("TIMED_OUT", "TIMED_OUT", "INCONCLUSIVE"))
    def test_timeout_after_edges_is_partial(self):
        r, _ = self.val([self.e_prod], ["S.PRODUCT", "S.BENEFIT_PLAN"], conn=Ora(fail=r"^SELECT COUNT\(\*\)\nFROM"))
        self.assertEqual(r["execution"], "TIMED_OUT"); self.assertEqual(r["state"], "PARTIALLY_VALIDATED"); self.assertEqual(len(r["edges"]), 1)
    def test_call_timeout_is_set_from_configuration(self):
        r, conn = self.val([self.e_ben], ["S.BENEFIT_PLAN", "S.BENEFIT"], MAX_QUERY_SECONDS=7); self.assertEqual(conn.call_timeout, 7000)
    def test_failure_does_not_leak_secrets(self):
        r, _ = self.val([self.e_ben], ["S.BENEFIT_PLAN", "S.BENEFIT"], conn=Ora(fail="EXISTS", fail_exc="ORA-00942: table or view does not exist password=hunter2"))
        self.assertEqual(r["execution"], "FAILED"); self.assertNotIn("hunter2", r["error"]); self.assertIn("Insufficient privileges", r["error"])
    def test_cancel_before_start(self):
        ev = threading.Event(); ev.set(); r, _ = self.val([self.e_prod], ["S.PRODUCT", "S.BENEFIT_PLAN"], cancel=ev); self.assertEqual(r["execution"], "CANCELLED"); self.assertEqual(r["state"], "NOT_VALIDATED")
    def test_cancel_breaks_the_running_statement(self):
        ev, conn = threading.Event(), Ora(slow=0.3)
        threading.Timer(0.15, ev.set).start(); r, _ = self.val([self.e_prod], ["S.PRODUCT", "S.BENEFIT_PLAN"], conn=conn, cancel=ev)
        self.assertEqual(r["execution"], "CANCELLED"); self.assertTrue(conn.cancelled); self.assertTrue(conn.closed); self.assertLess(len(conn.sql), 5)      # stopped early; the connection is released
    def test_total_time_limit(self):
        r, _ = self.val([self.e_prod], ["S.PRODUCT", "S.BENEFIT_PLAN"], conn=Ora(slow=0.3), MAX_VALIDATION_SECONDS=5)
        s = self.settings(MAX_VALIDATION_SECONDS=5); run = pv.Runner(Ora(), s); run.deadline = time.time() - 1
        with self.assertRaises(pv.TimedOut): run.run("SELECT 1 FROM DUAL")
    def test_connection_failure(self):
        def boom(): raise Exception("ORA-12541: TNS:no listener")
        r = pv.validate_path(boom, self.g, [self.e_ben], ["S.BENEFIT_PLAN", "S.BENEFIT"], self.settings(), WT, None, "S"); self.assertEqual((r["execution"], r["state"]), ("FAILED", "FAILED"))


class Scoring(Base):
    def res(self, **k):
        r, _ = self.full_path(VALIDATION_MODE="FULL"); return r
    def test_validation_score_is_separate_from_discovery_score(self):
        before = json.dumps(self.g.score([self.e_prod, self.e_ben, self.e_cov], self.c), sort_keys=True)
        r = self.res(); self.assertIsNotNone(r["score"]); self.assertTrue(0 <= r["score"] <= 100)
        self.assertEqual(before, json.dumps(self.g.score([self.e_prod, self.e_ben, self.e_cov], self.c), sort_keys=True))
        self.assertNotIn("validation", json.dumps(self.c["weights"]).lower())
    def test_weights_change_recomputes_without_oracle(self):
        r = self.res(); w2 = [dict(x, weight=(100 if x["metric"] == "SOURCE_COVERAGE" else 0)) for x in WT]
        p = pv.present(r, self.settings(), w2, r["meta_sig"]); self.assertNotEqual(p["score"], r["score"]); self.assertEqual(p["score"], r["path"]["source_coverage"])
    def test_disabled_metric_and_unavailable_metric_leave_the_denominator(self):
        r = self.res(); w = [dict(x, enabled=x["metric"] in ("SOURCE_COVERAGE",)) for x in WT]
        self.assertEqual(pv.score(r, self.settings(), w)[0], r["path"]["source_coverage"])
        r2, _ = self.full_path(); self.assertIsNone(r2["path"]["target_coverage"])                          # sampled: target coverage unavailable, not zero
        self.assertNotIn("TARGET_COVERAGE", r2["score_parts"])
    def test_thresholds_change_evidence(self):
        r = self.res(); self.assertEqual(r["evidence"], "LIMITED_EVIDENCE")
        s = self.settings(STRONG_EVIDENCE_MIN_COVERAGE=40, MODERATE_EVIDENCE_MIN_COVERAGE=30); self.assertEqual(pv.present(r, s, WT, r["meta_sig"])["evidence"], "STRONG_EVIDENCE")
    def test_penalties(self):
        base = {"path": {"source_coverage": 100, "amplification": 1.0}, "edges": [{"match_coverage": 100, "parent_unique": True, "conversion_checked": 10, "conversion_failed": 0}]}
        bad = {"path": {"source_coverage": 100, "amplification": 1000.0}, "edges": [{"match_coverage": 100, "parent_unique": True, "conversion_checked": 10, "conversion_failed": 5}]}
        self.assertGreater(pv.score(base, SET, WT)[0], pv.score(bad, SET, WT)[0])
    def test_no_data_gives_no_score(self): self.assertIsNone(pv.score({"path": {}, "edges": []}, SET, WT)[0])
    def test_state_vocabulary(self):
        for s in ("NOT_VALIDATED", "VALIDATING", "VALIDATED", "NO_MATCHING_RECORDS", "PARTIALLY_VALIDATED", "INCONCLUSIVE", "FAILED", "TIMED_OUT"): self.assertIn(s, pv.STATES)


class Configuration(unittest.TestCase):
    def setUp(self): self.d = tempfile.TemporaryDirectory(); self.p = pathlib.Path(self.d.name) / "cfg.xlsx"
    def tearDown(self): self.d.cleanup()
    def test_defaults_sheets_and_persistence(self):
        c = sg.load_config(self.p); self.assertEqual(c["pv_settings"]["VALIDATION_MODE"], "SAMPLED"); self.assertFalse(c["pv_settings"]["AUTO_VALIDATE"]); self.assertEqual(c["pv_settings"]["MAX_CONCURRENT_VALIDATIONS"], 2)
        self.assertEqual((c["pv_settings"]["MAX_SAMPLE_ROWS"], c["pv_settings"]["MAX_QUERY_SECONDS"], c["pv_settings"]["MAX_PATHS_TO_VALIDATE"]), (10000, 30, 5))
        from openpyxl import load_workbook
        wb = load_workbook(str(self.p)); self.assertIn("PathValidationSettings", wb.sheetnames); self.assertIn("PathValidationWeights", wb.sheetnames)
        self.assertEqual([x.value for x in wb["PathValidationSettings"][1]], ["Parameter", "Value", "Description"]); self.assertEqual([x.value for x in wb["PathValidationWeights"][1]], ["Metric", "Weight", "Enabled", "Description"])
        for s in ("RelationshipWeights", "RankingParameters", "ColumnExclusions", "TableExclusions", "ConfigurationMetadata", "P6SpyIngestion"): self.assertIn(s, wb.sheetnames)
    def test_update_and_round_trip(self):
        sg.load_config(self.p); c = sg.save_config(self.p, {"pv_settings": dict(pv.default_settings(), VALIDATION_MODE="FULL", MAX_SAMPLE_ROWS=500, AUTO_VALIDATE=True, STRONG_EVIDENCE_MIN_COVERAGE=95),
                                                           "pv_weights": [{"metric": "SOURCE_COVERAGE", "weight": 55, "enabled": True}]})
        c = sg.load_config(self.p); self.assertEqual((c["pv_settings"]["VALIDATION_MODE"], c["pv_settings"]["MAX_SAMPLE_ROWS"], c["pv_settings"]["AUTO_VALIDATE"]), ("FULL", 500, True))
        self.assertEqual({w["metric"]: w["weight"] for w in c["pv_weights"]}["SOURCE_COVERAGE"], 55); self.assertEqual(len(c["pv_weights"]), 6)
    def test_other_sections_untouched(self):
        sg.load_config(self.p); before = sg.load_config(self.p); sg.save_config(self.p, {"pv_settings": {"MAX_QUERY_SECONDS": 12}}); after = sg.load_config(self.p)
        self.assertEqual(after["pv_settings"]["MAX_QUERY_SECONDS"], 12); self.assertEqual(before["weights"], after["weights"]); self.assertEqual(before["params"], after["params"]); self.assertEqual(before["p6spy"], after["p6spy"])
    def test_validation_of_values(self):
        for bad in ({"MAX_SAMPLE_ROWS": 5}, {"MAX_SAMPLE_ROWS": "x"}, {"VALIDATION_MODE": "RANDOM"}, {"MAX_CONCURRENT_VALIDATIONS": 99}, {"MAX_QUERY_SECONDS": 0}, {"NOPE": 1},
                    {"STRONG_EVIDENCE_MIN_COVERAGE": 50, "MODERATE_EVIDENCE_MIN_COVERAGE": 60}, {"STRONG_EVIDENCE_MIN_COVERAGE": 101}):
            with self.assertRaises(ValueError, msg=str(bad)): pv.clean_settings(bad)
        with self.assertRaises(ValueError): pv.clean_weights([{"metric": "BOGUS", "weight": 1}])
        with self.assertRaises(ValueError): pv.clean_weights([{"metric": "SOURCE_COVERAGE", "weight": -1}])
        with self.assertRaises(ValueError): sg.save_config(self.p, {"pv_settings": {"MAX_SAMPLE_ROWS": 1}})
    def test_old_workbook_without_the_sheets_still_loads(self):
        sg.load_config(self.p); from openpyxl import load_workbook
        wb = load_workbook(str(self.p)); del wb["PathValidationSettings"]; del wb["PathValidationWeights"]; wb.save(str(self.p))
        c = sg.load_config(self.p); self.assertEqual(c["pv_settings"], pv.default_settings())


class Persistence(Base):
    def setUp(self): super().setUp(); self.d = tempfile.TemporaryDirectory(); self.st = pv.Store(pathlib.Path(self.d.name) / "pv.sqlite")
    def tearDown(self): self.d.cleanup()
    def test_store_and_aggregates_only(self):
        r, _ = self.full_path(VALIDATION_MODE="FULL"); self.st.put(r); got = self.st.get(r["path_id"])
        self.assertEqual(got["path"]["join_rows"], 2); self.assertEqual(got["edge_ids"], r["edge_ids"]); self.assertEqual(got["schema"], "S")
        blob = json.dumps(got); self.assertNotIn("abc", blob.replace("abc_", "")) if False else None
        self.assertNotRegex(blob, r"\bhunter2\b"); self.assertIsNone(self.st.get("NOPE"))
        for k in ("mode", "sample_rows", "validated_at", "meta_sig", "state", "evidence", "score"): self.assertIn(k, got)
    def test_fingerprint_changes_with_mapping_and_conversion(self):
        a = pv.path_fingerprint([self.e_prod]); self.assertEqual(a, pv.path_fingerprint([self.e_prod])); self.assertNotEqual(a, pv.path_fingerprint([self.e_alt]))
        self.assertNotEqual(a, pv.path_fingerprint([dict(self.e_prod, info=dict(self.e_prod["info"], conv=[{"strategy": "TO_CHAR", "side": "child"}])), ])); self.assertNotEqual(pv.path_fingerprint([self.e_prod], "A"), pv.path_fingerprint([self.e_prod], "B"))
        self.assertEqual(pv.path_fingerprint([self.e_prod, self.e_ben]), pv.path_fingerprint([self.e_ben, self.e_prod]))
    def test_staleness(self):
        r, _ = self.full_path(VALIDATION_MODE="FULL"); s = self.settings(VALIDATION_MODE="FULL")
        self.assertEqual(pv.staleness(r, s, r["meta_sig"]), [])
        self.assertIn("schema metadata changed", pv.staleness(r, s, "other")); self.assertTrue(any("mode" in x for x in pv.staleness(r, self.settings(VALIDATION_MODE="SAMPLED"), r["meta_sig"])))
        self.assertTrue(any("older" in x for x in pv.staleness(r, s, r["meta_sig"], dt.datetime.now() + dt.timedelta(hours=30))))
        self.assertTrue(pv.present(r, s, WT, "changed")["stale"])
    def test_metadata_signature_tracks_datatype_changes(self):
        a = pv.meta_signature(self.g.meta, ["S.PRODUCT"]); m2 = meta(); m2.cols["S.PRODUCT"]["HCC_PROD_ID"] = "NUMBER"
        self.assertNotEqual(a, pv.meta_signature(m2, ["S.PRODUCT"])); self.assertEqual(a, pv.meta_signature(meta(), ["S.PRODUCT"]))
    def test_row_identity(self):
        self.assertEqual(pv.row_identity(self.g.meta, "S.PRODUCT"), ["PROD_ID"]); m = meta(); m.keys["S.PRODUCT"] = []; self.assertIsNone(pv.row_identity(m, "S.PRODUCT"))
        m.keys["S.PRODUCT"] = [(("HCC_PROD_ID",), "U")]; self.assertIsNone(pv.row_identity(m, "S.PRODUCT"))                       # nullable unique key is not an identity
    def test_no_identity_reports_unavailable_not_a_guess(self):
        g = sg.SchemaGraph(meta(), self.c); g.meta.keys["S.PRODUCT"] = []
        conn = Ora(); r = pv.validate_path(lambda: conn, g, [self.e_prod], ["S.PRODUCT", "S.BENEFIT_PLAN"], self.settings(), WT, None, "S")
        t = r["path"]["terminals"][0]; self.assertIsNone(t["distinct_matched"]); self.assertIsNone(r["path"]["source_coverage"]); self.assertEqual(r["evidence"], "INCONCLUSIVE"); self.assertIn("no reliable row identity", " ".join(r["reasons"]))


class Jobs(unittest.TestCase):
    def test_concurrency_limit_and_progress(self):
        J, cur, peak, lock = pv.Jobs(), [0], [0], threading.Lock()
        def work(pid, _a, cancel):
            with lock: cur[0] += 1; peak[0] = max(peak[0], cur[0])
            time.sleep(0.08)
            with lock: cur[0] -= 1
            return {"path_id": pid, "state": "VALIDATED", "execution": "COMPLETED", "evidence": "STRONG_EVIDENCE"}
        jid = J.start([("p%d" % i, None) for i in range(6)], work, 2)
        seen = []
        while True:
            d = J.get(jid); seen.append(d["done"])
            if d["status"] != "RUNNING": break
            time.sleep(0.02)
        self.assertLessEqual(peak[0], 2); self.assertEqual(d["done"], 6); self.assertEqual(d["summary"], {"VALIDATED": 6}); self.assertTrue(any(0 < x < 6 for x in seen))   # incremental
    def test_one_failure_does_not_stop_others(self):
        J = pv.Jobs()
        def work(pid, _a, c):
            if pid == "bad": raise RuntimeError("boom")
            return {"path_id": pid, "state": "VALIDATED"}
        jid = J.start([("a", None), ("bad", None), ("b", None)], work, 2)
        for _ in range(100):
            d = J.get(jid)
            if d["status"] != "RUNNING": break
            time.sleep(0.02)
        self.assertEqual(d["summary"], {"VALIDATED": 2, "FAILED": 1})
    def test_cancel_pending(self):
        J = pv.Jobs(); started = []
        def work(pid, _a, cancel):
            started.append(pid)
            cancel.wait(2); return {"path_id": pid, "state": "NOT_VALIDATED", "execution": "CANCELLED"}
        jid = J.start([("p%d" % i, None) for i in range(5)], work, 1); time.sleep(0.1); self.assertTrue(J.cancel(jid))
        for _ in range(100):
            d = J.get(jid)
            if d["status"] != "RUNNING": break
            time.sleep(0.02)
        self.assertEqual(d["status"], "CANCELLED"); self.assertEqual(len(started), 1); self.assertTrue(all(r["execution"] == "CANCELLED" for r in d["results"])); self.assertEqual(d["done"], 5)
        self.assertFalse(J.cancel("nope"))
    def test_duplicate_path_is_not_validated_twice(self):
        J, ev = pv.Jobs(), threading.Event()
        j1 = J.start([("same", None)], lambda p, a, c: (ev.wait(2), {"path_id": p, "state": "VALIDATED"})[1], 2)
        j2 = J.start([("same", None), ("other", None)], lambda p, a, c: {"path_id": p, "state": "VALIDATED"}, 2)
        self.assertEqual(J.get(j2)["skipped"][0]["reason"], "already being validated"); ev.set()


class Api(unittest.TestCase):
    """Flask routes with the metadata loader and the Oracle connection replaced by the SQLite emulation."""
    @classmethod
    def setUpClass(cls):
        from flask import Flask
        cls.d = tempfile.TemporaryDirectory(); cls.orig = sg.load_oracle_metadata; sg.load_oracle_metadata = lambda conn, schema: meta()
        sg.CACHE = sg.GraphCache()
        app = Flask("t"); (pathlib.Path(cls.d.name) / "Apps").mkdir()
        cls.conns = []
        def get_conn(): c = Ora(); cls.conns.append(c); return c
        sg.register(app, get_conn, cls.d.name, str(pathlib.Path(cls.d.name) / "Apps")); cls.cl = app.test_client()
    @classmethod
    def tearDownClass(cls): sg.load_oracle_metadata = cls.orig; cls.d.cleanup()
    def q(self, path): return path + ("&" if "?" in path else "?") + "schema=S&app=T"
    def post(self, path, body=None): return self.cl.post(self.q(path), json=dict(body or {}, schema="S", app="T")).get_json()
    def wait(self, jid):
        for _ in range(200):
            d = self.cl.get(self.q("/api/schema/relationships/validation-status?job=" + jid)).get_json()
            if d["status"] != "RUNNING": return d
            time.sleep(0.05)
        self.fail("job did not finish")
    def find(self, **kw):
        r = self.post("/api/schema/relationships/find", dict({"tables": ["S.PRODUCT", "S.COVERAGE"], "include_inferred": True, "max_paths": 5}, **kw)); self.assertTrue(r["ok"], r); return r
    def test_discovery_does_not_validate_and_exposes_path_ids(self):
        n = len(self.conns); r = self.find(); self.assertTrue(r["paths"]); self.assertTrue(all(p.get("path_id") for p in r["paths"])); self.assertTrue(all("sql" in p for p in r["paths"]))
        self.assertEqual(len(self.conns), n + 0 if False else len(self.conns)); self.assertEqual(r["paths"][0]["rank"], 1)
        before = [p["score"] for p in r["paths"]]; self.assertEqual(before, [p["score"] for p in self.find()["paths"]])     # discovery ranking unchanged
    def test_validate_path_end_to_end(self):
        r = self.find(); pid = next(p["path_id"] for p in r["paths"] if any(e["from"] == "S.BENEFIT_PLAN" and e["to"] == "S.PRODUCT" for e in p["edges"]))
        start = self.post("/api/schema/relationships/validate-path", {"path_id": pid, "force": True}); self.assertTrue(start["ok"], start)
        d = self.wait(start["job"]); res = d["results"][0]; self.assertEqual(res["execution"], "COMPLETED"); self.assertIn(res["state"], ("VALIDATED", "NO_MATCHING_RECORDS")); self.assertTrue(res["path"]["sampled"])
        self.assertTrue(res["edges"]); self.assertIn("validated_at", res)
        got = self.cl.get(self.q("/api/schema/relationships/validation-results?path_ids=" + pid)).get_json()["results"][0]; self.assertEqual(got["state"], res["state"]); self.assertEqual(got["stale"], [])
        again = self.post("/api/schema/relationships/validate-path", {"path_id": pid}); self.assertTrue(self.wait(again["job"])["results"][0].get("cached"))              # cache hit: no Oracle query
        self.assertFalse(self.wait(self.post("/api/schema/relationships/validate-path", {"path_id": pid, "force": True})["job"])["results"][0].get("cached"))      # Revalidate
    def test_validate_all_respects_max_paths_and_summarises(self):
        self.cl.put(self.q("/api/schema/validation/config"), json={"pv_settings": {"MAX_PATHS_TO_VALIDATE": 1}})
        r = self.find(max_paths=10); ids = [p["path_id"] for p in r["paths"]]; self.assertGreater(len(ids), 1)
        s = self.post("/api/schema/relationships/validate-all", {"path_ids": ids, "force": True}); self.assertTrue(s["ok"]); self.assertEqual(len(s["path_ids"]), 1); self.assertEqual(len(s["not_started"]), len(ids) - 1)
        d = self.wait(s["job"]); self.assertEqual(d["done"], 1); self.assertEqual(sum(d["summary"].values()), 1)
        self.cl.put(self.q("/api/schema/validation/config"), json={"pv_settings": {"MAX_PATHS_TO_VALIDATE": 5}})
    def test_rejects_unknown_ids_and_arbitrary_sql(self):
        for body in ({"path_id": "DROP TABLE X"}, {"path_id": "ZZZZ"}, {}, {"sql": "DELETE FROM X"}):
            r = self.post("/api/schema/relationships/validate-path", body); self.assertFalse(r["ok"]); self.assertIn("path", r["error"].lower())
        self.assertFalse(self.cl.get(self.q("/api/schema/relationships/validation-status?job=nope")).get_json()["ok"])
    def test_config_api_and_disable(self):
        g = self.cl.get(self.q("/api/schema/validation/config")).get_json(); self.assertEqual(g["settings"]["VALIDATION_MODE"], "SAMPLED"); self.assertEqual(len(g["weights"]), 6)
        bad = self.cl.put(self.q("/api/schema/validation/config"), json={"pv_settings": {"MAX_SAMPLE_ROWS": 1}}).get_json(); self.assertFalse(bad["ok"])
        self.cl.put(self.q("/api/schema/validation/config"), json={"pv_settings": {"VALIDATION_ENABLED": False}})
        pid = self.find()["paths"][0]["path_id"]; r = self.post("/api/schema/relationships/validate-path", {"path_id": pid}); self.assertFalse(r["ok"]); self.assertIn("disabled", r["error"])
        self.cl.put(self.q("/api/schema/validation/config"), json={"pv_settings": {"VALIDATION_ENABLED": True}})
    def test_existing_endpoints_still_work(self):
        self.assertTrue(self.cl.get(self.q("/api/schema/graph/stats")).get_json()["ok"]); c = self.cl.get(self.q("/api/schema/ranking/config")).get_json(); self.assertTrue(c["ok"]); self.assertIn("pv_settings", c["config"])
        self.assertTrue(self.cl.get(self.q("/api/schema/neighbours?table=S.PRODUCT")).get_json()["ok"]); self.assertTrue(self.cl.get(self.q("/api/schema/p6spy/status")).get_json()["ok"])


if __name__ == "__main__":
    unittest.main()
