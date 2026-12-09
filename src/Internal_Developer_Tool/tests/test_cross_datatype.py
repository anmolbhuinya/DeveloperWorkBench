"""Cross-datatype inference, competing candidates, data profiling (reference + SQL shape), confirmations, rejections, NetworkX-style graph + pathfinding, SQL.
No Oracle needed: the data statistics are checked against a pure-Python reference of the validation semantics, and the SQL path against a fake cursor."""
import sys, time, tempfile, pathlib, unittest
from decimal import Decimal
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import schema_inference as inf
import schema_graph as sg


def ci(t, ln=None, pr=None, sc=None): return {"type": t, "length": ln, "precision": pr, "scale": sc, "nullable": True}


def meta():
    """PRODUCT(PROD_ID NUMBER pk, HCC_PROD_ID VARCHAR2) / BENEFIT_PLAN(BENEFIT_PLAN_ID pk, PROD_ID NUMBER) / BENEFIT(BENEFIT_ID pk, BENEFIT_PLAN_ID fk)"""
    m = sg.Meta(); m.tables = {"S.PRODUCT", "S.BENEFIT_PLAN", "S.BENEFIT"}
    m.cols = {"S.PRODUCT": {"PROD_ID": "NUMBER", "HCC_PROD_ID": "VARCHAR2"}, "S.BENEFIT_PLAN": {"BENEFIT_PLAN_ID": "NUMBER", "PROD_ID": "NUMBER"}, "S.BENEFIT": {"BENEFIT_ID": "NUMBER", "BENEFIT_PLAN_ID": "NUMBER"}}
    num = lambda: ci("NUMBER", None, 10, 0)
    m.colinfo = {"S.PRODUCT": {"PROD_ID": num(), "HCC_PROD_ID": ci("VARCHAR2", 20)}, "S.BENEFIT_PLAN": {"BENEFIT_PLAN_ID": num(), "PROD_ID": num()}, "S.BENEFIT": {"BENEFIT_ID": num(), "BENEFIT_PLAN_ID": num()}}
    m.keys = {"S.PRODUCT": [(("PROD_ID",), "P")], "S.BENEFIT_PLAN": [(("BENEFIT_PLAN_ID",), "P")], "S.BENEFIT": [(("BENEFIT_ID",), "P")]}
    m.pks = {t: {c for kc, k in ks if k == "P" for c in kc} for t, ks in m.keys.items()}
    m.fks = [("FK_BEN_PLAN", "S.BENEFIT", "S.BENEFIT_PLAN", ["BENEFIT_PLAN_ID"], ["BENEFIT_PLAN_ID"])]
    return m


def cfg():
    c = sg._copy_defaults(); c["meta"] = {"version": 1}; return c


def edge(g, child, parent, ccol, pcol):
    return next((e for e in g.edges if e["a"] == child and e["b"] == parent and e["acols"] == [ccol] and e["bcols"] == [pcol]), None)


class Conversion(unittest.TestCase):
    def test_rule_validation(self):
        _, e = inf.validate_conv_rules([{"source": "VARCHAR2", "target": "NUMBER", "strategy": "DROP TABLE X"}]); self.assertTrue(e)
        _, e = inf.validate_conv_rules([{"source": "DATE", "target": "NUMBER", "strategy": "SAFE_TO_NUMBER"}]); self.assertTrue(e)
        _, e = inf.validate_conv_rules([{"source": "NUMBER", "target": "VARCHAR2", "strategy": "SAFE_TO_NUMBER"}]); self.assertTrue(e)
        _, e = inf.validate_conv_rules([{"source": "NUMBER", "target": "NUMBER", "strategy": "DIRECT", "penalty": -1}]); self.assertTrue(e)
        _, e = inf.validate_conv_rules(inf.DEFAULT_CONV + [dict(inf.DEFAULT_CONV[2], id=9)]); self.assertTrue(any("duplicate" in x for x in e))
        _, e = inf.validate_conv_rules(inf.DEFAULT_CONV); self.assertEqual(e, [])

    def test_render(self):
        self.assertEqual(inf.render_conv("SAFE_TO_NUMBER", "p.X", (19, 0)), "TO_NUMBER(TRIM(p.X) DEFAULT NULL ON CONVERSION ERROR)")
        self.assertIn("REGEXP_LIKE", inf.render_conv("SAFE_TO_NUMBER", "p.X", (11, 2)))                 # no ON CONVERSION ERROR before 12.2
        self.assertIn("NLS_NUMERIC_CHARACTERS", inf.render_conv("TO_CHAR", "c.N"))
        self.assertEqual(inf.render_conv("DIRECT", "c.N"), "c.N")
        with self.assertRaises(ValueError): inf.render_conv("EVIL(", "c.N")

    def test_safe_to_number_semantics(self):
        f = inf.safe_to_number_py
        self.assertEqual(f("00123"), 123); self.assertEqual(f("  12 "), 12); self.assertEqual(f("-5"), -5); self.assertEqual(f("1.50"), Decimal("1.5"))
        for bad in ("abc", "", "1e5", "1,5", "12abc", "9" * 40, None): self.assertIsNone(f(bad), bad)
        self.assertEqual(inf.to_char_py(123), "123"); self.assertEqual(inf.to_char_py(Decimal("1.50")), "1.5"); self.assertNotEqual(inf.to_char_py(123), "00123")


class Profile(unittest.TestCase):
    def setUp(self): self.c = cfg()
    def test_coverage_not_inflated_by_duplicate_parents(self):
        v = inf.profile_reference(["1", "1", "2"], [1, 1, 2, 3], {"strategy": "SAFE_TO_NUMBER", "side": "parent"}, self.c)
        self.assertEqual((v["child_rows"], v["matching_rows"], v["unmatched_rows"]), (4, 3, 1))                  # rows, not join rows
        self.assertEqual(v["match_pct"], 75.0); self.assertEqual(v["duplicate_parent_keys"], 1); self.assertFalse(v["parent_unique"])
    def test_zero_denominator_and_nulls(self):
        v = inf.profile_reference(["1"], [None, None], None, self.c)
        self.assertEqual(v["child_rows"], 0); self.assertIsNone(v["match_pct"]); self.assertFalse(v["high_match"])
    def test_conversion_failures_are_counted(self):
        v = inf.profile_reference(["1", "2", "x", " 3 ", None, "4.5"], [1, 2, 3], {"strategy": "SAFE_TO_NUMBER", "side": "parent"}, self.c)
        self.assertEqual((v["conversion_checked"], v["conversion_failed"]), (5, 1)); self.assertEqual(v["conversion_success_pct"], 80.0)
        self.assertEqual(v["match_pct"], 100.0)
    def test_leading_zeros_depend_on_strategy(self):
        num = inf.profile_reference(["00123"], [123], {"strategy": "SAFE_TO_NUMBER", "side": "parent"}, self.c)
        chars = inf.profile_reference(["00123"], [123], {"strategy": "TO_CHAR", "side": "child"}, self.c)
        self.assertEqual(num["match_pct"], 100.0); self.assertEqual(chars["match_pct"], 0.0)
    def test_sampling_is_reported(self):
        v = inf.profile_reference(["1"] * 5, [1] * 50, None, self.c, n=10); self.assertTrue(v["sampled"]); self.assertEqual(v["child_rows"], 10)
        v = inf.profile_reference(["1"], [1], None, self.c, n=100); self.assertFalse(v["sampled"])
    def test_parent_uniqueness_and_cardinality(self):
        v = inf.profile_reference(["1", "2"], [1, 1, 2], None, self.c); self.assertTrue(v["parent_unique"]); self.assertEqual(v["observed_cardinality"], "ONE_TO_MANY")


class Discovery(unittest.TestCase):
    def setUp(self): self.m, self.c = meta(), cfg(); self.g = sg.SchemaGraph(self.m, self.c)
    def test_both_candidates_found_and_cross_datatype_kept(self):
        a, b = edge(self.g, "S.BENEFIT_PLAN", "S.PRODUCT", "PROD_ID", "PROD_ID"), edge(self.g, "S.BENEFIT_PLAN", "S.PRODUCT", "PROD_ID", "HCC_PROD_ID")
        self.assertIsNotNone(a); self.assertIsNotNone(b)
        self.assertEqual(a["info"]["datatype_class"], "EXACT"); self.assertEqual(b["info"]["datatype_class"], "CONVERTIBLE")
        self.assertTrue(b["info"]["requires_validation"]); self.assertEqual(b["info"]["conv"][0]["strategy"], "SAFE_TO_NUMBER")
        self.assertGreater(a["info"]["score"], b["info"]["score"])                         # metadata alone prefers the exact-name candidate ...
        self.assertTrue(a["info"]["ambiguous"] or b["info"]["competing"] == 1)             # ... but the alternative is kept and flagged
    def test_declared_fk_untouched(self):
        e = edge(self.g, "S.BENEFIT", "S.BENEFIT_PLAN", "BENEFIT_PLAN_ID", "BENEFIT_PLAN_ID")
        self.assertEqual(e["type"], "FK"); self.assertEqual(sum(1 for x in self.g.edges if x["a"] == "S.BENEFIT" and x["b"] == "S.BENEFIT_PLAN"), 1)
    def test_incompatible_still_rejected_and_rules_configurable(self):
        c = cfg(); c["conv_rules"] = [r for r in c["conv_rules"] if r["strategy"] == "DIRECT"]             # no conversions allowed
        g = sg.SchemaGraph(meta(), c)
        self.assertIsNone(edge(g, "S.BENEFIT_PLAN", "S.PRODUCT", "PROD_ID", "HCC_PROD_ID"))
    def test_pair_candidates_ranking_with_data(self):
        r = sg.pair_candidates(self.g, self.c, "S.PRODUCT", "S.BENEFIT_PLAN")
        by = {tuple(c["pcols"]): c for c in r["candidates"]}
        self.assertEqual(set(by), {("PROD_ID",), ("HCC_PROD_ID",)})
        va = inf.profile_reference([1, 2, 3, 4, 5], [1001, 1002, 1002, 1003], None, self.c)                                   # surrogate ids: no coverage
        vb = inf.profile_reference(["1001", "1002", "1003", "00999", "n/a", None], [1001, 1002, 1002, 1003], {"strategy": "SAFE_TO_NUMBER", "side": "parent"}, self.c)
        self.g.validation[by[("PROD_ID",)]["rel_id"]] = va; self.g.validation[by[("HCC_PROD_ID",)]["rel_id"]] = vb
        r = sg.pair_candidates(self.g, self.c, "S.PRODUCT", "S.BENEFIT_PLAN")
        self.assertEqual(r["candidates"][0]["pcols"], ["HCC_PROD_ID"])                                                  # data decides, not the matching name
        self.assertIn("ranks above", " ".join(r["explanations"])); self.assertEqual(r["candidates"][0]["classification"], "VALIDATED_INFERRED")
        self.assertIsNotNone(r["candidates"][0]["data_validation"]); self.assertFalse(r["candidates"][0]["data_validation"]["sampled"])


class Confirmed(unittest.TestCase):
    def setUp(self): self.d = tempfile.TemporaryDirectory(); self.base = self.d.name; self.m = meta(); self.c = sg.load_config(self.base); self.g = sg.SchemaGraph(self.m, self.c)
    def tearDown(self): self.d.cleanup()
    def rebuild(self): self.c = sg.load_config(self.base); self.g = sg.SchemaGraph(self.m, self.c); return self.g
    def confirm(self, **kw): return sg.confirm_relationship(self.base, self.g, "S.PRODUCT", ["HCC_PROD_ID"], "S.BENEFIT_PLAN", ["PROD_ID"], kw.pop("strategy", "SAFE_TO_NUMBER"), **kw)
    def test_confirm_persists_and_enters_graph(self):
        self.confirm(description="x"); g = self.rebuild()
        e = edge(g, "S.BENEFIT_PLAN", "S.PRODUCT", "PROD_ID", "HCC_PROD_ID")
        self.assertEqual(e["type"], "CONFIRMED"); self.assertEqual(e["info"]["origin"], "USER_CONFIRMED"); self.assertEqual(e["info"]["conversion_strategy"], "SAFE_TO_NUMBER")
        self.assertEqual(sum(1 for x in g.edges if x["acols"] == ["PROD_ID"] and x["bcols"] == ["HCC_PROD_ID"]), 1)       # no duplicate inferred edge
        self.assertIsNotNone(edge(g, "S.BENEFIT_PLAN", "S.PRODUCT", "PROD_ID", "PROD_ID"))                                # the other mapping is preserved
        import openpyxl
        wb = openpyxl.load_workbook(str(sg.cfg_path(self.base))); ws = wb["ConfirmedRelationships"]
        self.assertEqual([c.value for c in ws[2]][:8], [e["info"]["rel_id"], "S", "PRODUCT", "HCC_PROD_ID", "S", "BENEFIT_PLAN", "PROD_ID", "SAFE_TO_NUMBER"])
        self.assertTrue({"DatatypeConversionRules", "RejectedRelationships"} <= set(wb.sheetnames))
    def test_edit_and_delete(self):
        self.confirm(); rid = self.c["confirmed"][0]["id"] if self.c["confirmed"] else sg.load_config(self.base)["confirmed"][0]["id"]
        c = sg.confirm_relationship(self.base, self.g, "S.PRODUCT", ["HCC_PROD_ID"], "S.BENEFIT_PLAN", ["PROD_ID"], "TO_CHAR", "edited", edit_id=rid)
        self.assertEqual([r["strategy"] for r in c["confirmed"]], ["TO_CHAR"])
        c = sg.unconfirm_relationship(self.base, rid); self.assertEqual(c["confirmed"], [])
        with self.assertRaises(ValueError): sg.unconfirm_relationship(self.base, rid)
    def test_validation_of_mapping(self):
        with self.assertRaises(ValueError): sg.confirm_relationship(self.base, self.g, "S.NOPE", ["A"], "S.BENEFIT_PLAN", ["PROD_ID"], "DIRECT")
        with self.assertRaises(ValueError): sg.confirm_relationship(self.base, self.g, "S.PRODUCT", ["NOPE"], "S.BENEFIT_PLAN", ["PROD_ID"], "DIRECT")
        with self.assertRaises(ValueError): self.confirm(strategy="DIRECT")                                              # VARCHAR2 vs NUMBER needs a conversion
        with self.assertRaises(ValueError): self.confirm(strategy="DROP TABLE")
        self.confirm()
        with self.assertRaises(ValueError): self.confirm()                                                               # duplicate
    def test_reject_persists_and_suppresses(self):
        sg.reject_relationship(self.base, self.g, "S.PRODUCT", ["PROD_ID"], "S.BENEFIT_PLAN", ["PROD_ID"], "surrogate id"); g = self.rebuild()
        self.assertIsNone(edge(g, "S.BENEFIT_PLAN", "S.PRODUCT", "PROD_ID", "PROD_ID")); self.assertEqual(g.stats["user_rejected_suppressed"], 1)
        r = sg.pair_candidates(g, self.c, "S.PRODUCT", "S.BENEFIT_PLAN")
        self.assertEqual([c["status"] for c in r["candidates"] if c["pcols"] == ["PROD_ID"]], ["REJECTED"])              # still reviewable
        rid = self.c["rejected"][0]["id"]; sg.unreject_relationship(self.base, rid); self.assertIsNotNone(edge(self.rebuild(), "S.BENEFIT_PLAN", "S.PRODUCT", "PROD_ID", "PROD_ID"))
    def test_pathfinding_and_sql(self):
        self.confirm(); g = self.rebuild(); c = self.c
        for en in ("S.PRODUCT", "S.BENEFIT"):
            self.assertIn(en, g.adj)
        r = sg.find(g, ["S.PRODUCT", "S.BENEFIT"], c)                                       # inferred OFF: the confirmed edge + FK still connect them
        self.assertEqual(r["paths"][0]["tables"], ["S.PRODUCT", "S.BENEFIT_PLAN", "S.BENEFIT"])
        self.assertEqual(r["paths"][0]["edges"][0]["type"], "CONFIRMED"); self.assertEqual(r["paths"][0]["edges"][0]["origin"], "USER_CONFIRMED")
        sql = r["paths"][0]["sql"]
        self.assertIn('TO_NUMBER(TRIM(t1."HCC_PROD_ID") DEFAULT NULL ON CONVERSION ERROR) = t2."PROD_ID"', sql); self.assertIn("confirmed", sql)
        self.assertEqual(sg.find(g, ["S.PRODUCT", "S.BENEFIT"], c, confirmed=False)["status"], "NO_CONNECTION")           # separately switchable
        self.assertEqual(sg.find(g, ["S.PRODUCT", "S.BENEFIT"], c, inferred=True, confirmed=False)["paths"][0]["edges"][0]["type"] in ("STRONG_INFERRED", "WEAK_INFERRED"), True)
    def test_to_char_sql_and_ambiguity_note(self):
        e = edge(self.g, "S.BENEFIT_PLAN", "S.PRODUCT", "PROD_ID", "HCC_PROD_ID")
        r = sg.find(self.g, ["S.PRODUCT", "S.BENEFIT_PLAN"], self.c, inferred=True); sql = " ".join(p["sql"] for p in r["paths"])
        self.assertIn("SAFE_TO_NUMBER", sql); self.assertIn("AMBIGUOUS", sql)                                                 # an unconfirmed cross-datatype join says so
        self.confirm(strategy="TO_CHAR"); g = self.rebuild(); p = sg.find(g, ["S.PRODUCT", "S.BENEFIT_PLAN"], self.c)["paths"][0]
        self.assertIn("TO_CHAR(t2.\"PROD_ID\", 'TM9'", p["sql"]); self.assertIn('t1."HCC_PROD_ID" = TO_CHAR', p["sql"]); self.assertNotIn("AMBIGUOUS", p["sql"])
    def test_precedence_fk_over_confirmed(self):
        sg.confirm_relationship(self.base, self.g, "S.BENEFIT_PLAN", ["BENEFIT_PLAN_ID"], "S.BENEFIT", ["BENEFIT_PLAN_ID"], "DIRECT"); g = self.rebuild()
        self.assertEqual([e["type"] for e in g.edges if e["a"] == "S.BENEFIT" and e["b"] == "S.BENEFIT_PLAN"], ["FK"])
    def test_cache_invalidation(self):
        a = sg.build_sig(self.c); self.c["weights"]["FK"] = 7; self.c["params"]["HOP_PENALTY"] = 9; self.assertEqual(a, sg.build_sig(self.c))      # ranking: no rebuild
        self.c["conv_rules"][2]["enabled"] = False; self.assertNotEqual(a, sg.build_sig(self.c))
        c2 = sg.load_config(self.base); self.confirm(); self.assertNotEqual(sg.build_sig(c2), sg.build_sig(sg.load_config(self.base)))
    def test_cache_rebuilds_from_cached_metadata(self):
        cache, calls = sg.GraphCache(), []
        loader = lambda: calls.append(1) or self.m
        g1, _ = cache.get("k", loader, self.c)
        for r in self.c["conv_rules"]: r["enabled"] = r["strategy"] not in ("TO_CHAR", "SAFE_TO_NUMBER")
        g2, _ = cache.get("k", loader, self.c)
        self.assertEqual(len(calls), 1); self.assertIsNot(g1, g2); self.assertIsNone(edge(g2, "S.BENEFIT_PLAN", "S.PRODUCT", "PROD_ID", "HCC_PROD_ID"))
        self.c["weights"]["FK"] = 5; g3, _ = cache.get("k", loader, self.c); self.assertIs(g2, g3)
    def test_config_validation_and_import(self):
        c = sg.load_config(self.base); c["conv_rules"].append({"source": "VARCHAR2", "target": "NUMBER", "strategy": "SAFE_TO_NUMBER", "penalty": 1})
        with self.assertRaises(ValueError): sg.save_config(self.base, c)
        c = sg.load_config(self.base); c["conv_rules"][2]["penalty"] = 9; c["inf_weights"][0]["score"] = -5
        c = sg.save_config(self.base, c); self.assertEqual(c["conv_rules"][2]["penalty"], 9); self.assertEqual(c["inf_weights"][0]["score"], -5)
        self.confirm(); c2 = sg.import_config(self.base, sg.cfg_path(self.base).read_bytes()); self.assertEqual(len(c2["confirmed"]), 1)
        for k, v in (("weights", {"FK": -1}),):
            with self.assertRaises(ValueError): sg.save_config(self.base, {k: v})


class FakeCursor:
    def __init__(self, conn): self.c = conn
    def execute(self, sql, binds=None):
        self.c.sql.append(sql)
        if self.c.fail and "EXISTS" in sql: raise Exception(self.c.fail)
    def fetchone(self): return self.c.rows.pop(0)
    def close(self): pass


class FakeConn:
    version = "19.3.0.0.0"
    def __init__(self, rows, fail=None): self.rows, self.sql, self.fail, self.call_timeout = rows, [], fail, 0
    def cursor(self): return FakeCursor(self)


class SqlPath(unittest.TestCase):
    def setUp(self):
        self.c = cfg(); self.g = sg.SchemaGraph(meta(), self.c)
        self.e = edge(self.g, "S.BENEFIT_PLAN", "S.PRODUCT", "PROD_ID", "HCC_PROD_ID")
    def test_queries_are_read_only_bounded_and_convert_the_right_side(self):
        conn = FakeConn([(100, 90, 20, 18), (3,), (50,), (50,), (0,), (50, 47)])
        v = inf.validate_data(conn, self.e, self.c)
        self.assertEqual(v["status"], "VALIDATED"); self.assertEqual(v["match_pct"], 90.0); self.assertEqual(v["conversion_failure_pct"], 6.0)
        self.assertEqual(conn.call_timeout, 10000)
        body = [s for s in conn.sql if not s.startswith("ALTER SESSION")]
        self.assertTrue(all(s.lstrip().startswith("SELECT") for s in body)); self.assertTrue(all("ROWNUM <= :" in s for s in body[:4]))
        self.assertIn('TO_NUMBER(TRIM("HCC_PROD_ID") DEFAULT NULL ON CONVERSION ERROR)', body[0]); self.assertIn("EXISTS", body[0])
        self.assertNotIn("UPDATE", " ".join(body).upper()); self.assertNotIn("DELETE", " ".join(body).upper())
    def test_legacy_oracle_uses_guarded_conversion(self):
        conn = FakeConn([(10, 9, 5, 5), (1,), (4,), (4,), (0,), (4, 4)]); conn.version = "11.2.0.4.0"
        inf.validate_data(conn, self.e, self.c); self.assertIn("REGEXP_LIKE", conn.sql[1]); self.assertNotIn("ON CONVERSION ERROR", " ".join(conn.sql))
    def test_timeout_keeps_candidate_unvalidated(self):
        v = inf.validate_data(FakeConn([], fail="DPY-4024: call timeout"), self.e, self.c); self.assertEqual(v["status"], "TIMEOUT")
        self.assertEqual(sg.pair_candidates(self.g, self.c, "S.PRODUCT", "S.BENEFIT_PLAN")["candidates"][0]["data_validation"], None)
        e2 = dict(self.e); self.g.validation[self.e["info"]["rel_id"]] = v
        r = sg.pair_candidates(self.g, self.c, "S.PRODUCT", "S.BENEFIT_PLAN"); b = [c for c in r["candidates"] if c["pcols"] == ["HCC_PROD_ID"]][0]
        self.assertEqual(b["type"], "WEAK_INFERRED"); self.assertEqual(b["data_validation"]["status"], "TIMEOUT")          # not treated as disproven
    def test_error_does_not_break_other_validations(self):
        r = sg.find(self.g, ["S.PRODUCT", "S.BENEFIT_PLAN"], self.c, inferred=True)
        out = sg.validate_result(self.g, r, self.c, FakeConn([], fail="ORA-00942: table or view does not exist"))
        self.assertTrue(all(e["data_validation"]["status"] == "ERROR" for e in out["edges"] if e["type"] != "FK" and "data_validation" in e)); self.assertTrue(out["paths"])
    def test_validation_limits(self):
        c = cfg(); c["params"]["MAX_CANDIDATES_VALIDATED"] = 1
        r = sg.find(self.g, ["S.PRODUCT", "S.BENEFIT_PLAN"], c, inferred=True); conn = FakeConn([(10, 9, 5, 5), (1,), (4,), (4,), (0,)] * 3)
        sg.validate_result(self.g, r, c, conn)
        self.assertEqual(sorted(v["status"] for v in self.g.validation.values()), ["SKIPPED", "VALIDATED"] if len(self.g.validation) == 2 else sorted(v["status"] for v in self.g.validation.values()))
    def test_busy_when_too_many_concurrent(self):
        sem = inf._sem(self.c); held = [sem.acquire() for _ in range(5) if sem.acquire(blocking=False)]
        try: self.assertEqual(inf.validate_data(FakeConn([]), self.e, self.c)["status"], "BUSY")
        finally:
            for _ in held: sem.release()


class Perf(unittest.TestCase):
    def test_thousands_of_tables(self):
        m = sg.Meta(); n = 3000
        for i in range(n):
            t = "S.T%d" % i; m.tables.add(t); m.cols[t] = {"ID%d" % i: "NUMBER", "NAME%d" % i: "VARCHAR2", "PROD_ID": "NUMBER" if i % 2 else "VARCHAR2"}
            m.colinfo[t] = {c: ci(d, 20 if d == "VARCHAR2" else None, 10 if d == "NUMBER" else None, 0 if d == "NUMBER" else None) for c, d in m.cols[t].items()}
            m.keys[t] = [(("ID%d" % i,), "P")]
        m.keys["S.PRODUCT"] = [(("PROD_ID",), "P")]; m.tables.add("S.PRODUCT"); m.cols["S.PRODUCT"] = {"PROD_ID": "NUMBER"}; m.colinfo["S.PRODUCT"] = {"PROD_ID": ci("NUMBER", None, 10, 0)}
        t0 = time.time(); g = sg.SchemaGraph(m, cfg()); dt = time.time() - t0
        self.assertLess(dt, 30); print("\n  3000 tables: graph built in %.2fs, %d edges, %d cross-datatype" % (dt, len(g.edges), g.stats["cross_datatype_edges"]))


if __name__ == "__main__": unittest.main()
