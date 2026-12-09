import sys, tempfile, pathlib, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import schema_inference as inf
import schema_graph as sg

R = inf.DEFAULT_RULES

def ci(t, ln=None, pr=None, sc=None): return {"type": t, "length": ln, "precision": pr, "scale": sc, "nullable": True}

def meta():
    m = sg.Meta(); m.tables = {"S." + t for t in ("PRODUCT", "BENEFIT_PLAN", "BENEFIT", "MEMBER", "ENROLL", "NOISE")}
    m.cols = {"S.PRODUCT": {"HCC_PROD_ID": "NUMBER", "CREATED_BY": "VARCHAR2"}, "S.BENEFIT_PLAN": {"BENEFIT_PLAN_ID": "NUMBER", "PROD_ID": "NUMBER", "CREATED_BY": "VARCHAR2"},
              "S.BENEFIT": {"BENEFIT_ID": "NUMBER", "BNFT_PLN_ID": "NUMBER"}, "S.MEMBER": {"MBR_ID": "NUMBER", "NAME": "VARCHAR2"},
              "S.ENROLL": {"MEMBER_ID": "NUMBER", "PLAN_DT": "DATE", "A": "NUMBER", "B": "NUMBER"}, "S.NOISE": {"PROD_ID": "VARCHAR2", "MEMBER_ID": "DATE"}}
    m.colinfo = {t: {c: ci(d, 20 if d == "VARCHAR2" else None, 10 if d == "NUMBER" else None, 0 if d == "NUMBER" else None) for c, d in cs.items()} for t, cs in m.cols.items()}
    m.keys = {"S.PRODUCT": [(("HCC_PROD_ID",), "P")], "S.BENEFIT_PLAN": [(("BENEFIT_PLAN_ID",), "P")], "S.BENEFIT": [(("BENEFIT_ID",), "P")], "S.MEMBER": [(("MBR_ID",), "P")]}
    m.pks = {t: {c for kc, k in ks if k == "P" for c in kc} for t, ks in m.keys.items()}
    return m

def cfg():
    c = sg._copy_defaults(); c["meta"] = {"version": 1}; return c

class Normalize(unittest.TestCase):
    def test_examples(self):
        for a, b in (("HCC_PROD_ID", "PRODUCT_ID"), ("PROD_ID", "PRODUCT_ID"), ("MBR_ID", "MEMBER_ID"), ("CUST_ID", "CUSTOMER_ID"), ("PROV_ID", "PROVIDER_ID")):
            self.assertEqual(inf.normalize_column(a, R), b)
    def test_whole_tokens_only(self):
        self.assertEqual(inf.normalize_column("PRODUCTION_ID", R), "PRODUCTION_ID")
        self.assertEqual(inf.normalize_column("PRODUCT_ID", R), "PRODUCT_ID")
        self.assertEqual(inf.normalize_column("HCC_", R), "HCC")            # a prefix is never removed down to nothing
    def test_rule_validation(self):
        _, e = inf.validate_rules([{"type": "ABBREVIATION", "pattern": "A", "replacement": "B"}, {"type": "ABBREVIATION", "pattern": "B", "replacement": "A"}])
        self.assertTrue(any("circular" in x for x in e))
        _, e = inf.validate_rules([{"type": "ABBREVIATION", "pattern": "A", "replacement": "B"}, {"type": "TOKEN_REPLACEMENT", "pattern": "A", "replacement": "C"}])
        self.assertTrue(any("conflicting" in x for x in e))
        _, e = inf.validate_rules([{"type": "BAD", "pattern": "A", "replacement": "B"}]); self.assertTrue(e)
        out, e = inf.validate_rules(R); self.assertEqual(e, [])
    def test_disabled_rule(self):
        r = [dict(x) for x in R]; r[1]["enabled"] = False
        self.assertEqual(inf.normalize_column("PROD_ID", r), "PROD_ID")

class Keys(unittest.TestCase):
    def test_composite_not_unique_alone(self):
        m = sg.Meta(); m.keys = {"S.T": [(("A", "B"), "P")]}
        self.assertIsNone(inf.is_key(m, "S.T", ["A"])); self.assertEqual(inf.is_key(m, "S.T", ["B", "A"]), "P")

class Types(unittest.TestCase):
    def test_compat(self):
        cr = inf.DEFAULT_CONV
        self.assertEqual(inf.classify_types(ci("NUMBER", None, 10, 0), ci("NUMBER", None, 10, 0), cr)["cls"], "EXACT")
        self.assertEqual(inf.classify_types(ci("NUMBER", None, 10, 0), ci("NUMBER", None, 12, 0), cr)["cls"], "COMPATIBLE")
        self.assertEqual(inf.classify_types(ci("VARCHAR2", 20), ci("VARCHAR2", 30), cr)["cls"], "COMPATIBLE")
        self.assertEqual(inf.classify_types(ci("VARCHAR2", 20), ci("NUMBER"), cr)["cls"], "CONVERTIBLE")
        self.assertEqual(inf.classify_types(ci("NUMBER"), ci("VARCHAR2", 20), cr)["cls"], "CONVERTIBLE")
        self.assertEqual(inf.classify_types(ci("DATE"), ci("NUMBER"), cr)["cls"], "INCOMPATIBLE")
        self.assertEqual(inf.classify_types(ci("CLOB"), ci("CLOB"), cr)["cls"], "INCOMPATIBLE")

class Scoring(unittest.TestCase):
    def setUp(self): self.m, self.c = meta(), cfg()
    def cand(self, p, pc, ch, cc): return {"parent": p, "child": ch, "pcols": pc, "ccols": cc, "ambiguous": False}
    def test_product_benefit_plan(self):
        r = inf.score_candidate(self.cand("S.PRODUCT", ["HCC_PROD_ID"], "S.BENEFIT_PLAN", ["PROD_ID"]), self.m, self.c, R)
        self.assertEqual({e["type"] for e in r["evidence"]}, {"NORMALIZED_NAME_MATCH", "PARENT_PRIMARY_KEY", "DATATYPE_EXACT", "TABLE_NAME_CONTEXT"})
        self.assertEqual(r["score"], 70); self.assertEqual(r["type"], "STRONG_INFERRED")
    def test_incompatible_rejected(self):
        self.assertIsNone(inf.score_candidate(self.cand("S.MEMBER", ["MBR_ID"], "S.NOISE", ["MEMBER_ID"]), self.m, self.c, R))        # NUMBER vs DATE
    def test_thresholds_configurable(self):
        self.c["params"]["STRONG_INFERENCE_THRESHOLD"] = 90; self.c["params"]["WEAK_INFERENCE_THRESHOLD"] = 80
        r = inf.score_candidate(self.cand("S.PRODUCT", ["HCC_PROD_ID"], "S.BENEFIT_PLAN", ["PROD_ID"]), self.m, self.c, R)
        self.assertEqual(r["type"], "REJECTED")
    def test_disabled_evidence(self):
        for e in self.c["inf_weights"]:
            if e["type"] == "PARENT_PRIMARY_KEY": e["enabled"] = False
        r = inf.score_candidate(self.cand("S.PRODUCT", ["HCC_PROD_ID"], "S.BENEFIT_PLAN", ["PROD_ID"]), self.m, self.c, R)
        self.assertEqual(r["score"], 45)

class Graph(unittest.TestCase):
    def setUp(self): self.m, self.c = meta(), cfg(); self.g = sg.SchemaGraph(self.m, self.c)
    def test_generation_and_cardinality(self):
        es = {(e["a"], e["b"]): e for e in self.g.edges}
        e = es[("S.BENEFIT_PLAN", "S.PRODUCT")]
        self.assertEqual(e["type"], "STRONG_INFERRED"); self.assertEqual(e["info"]["cardinality"], "ONE_TO_MANY"); self.assertEqual(e["info"]["cardinality_basis"], "INFERRED_METADATA")
        self.assertIn(("S.ENROLL", "S.MEMBER"), es)                                  # MEMBER_ID <-> MBR_ID
        self.assertNotIn(("S.NOISE", "S.MEMBER"), es)                                # NUMBER vs DATE: incompatible
        self.assertFalse(any("CREATED_BY" in e["acols"] for e in self.g.edges))      # generic column excluded
    def test_path_through_inferred_only_when_enabled(self):
        self.m.fks = [("fk1", "S.BENEFIT", "S.BENEFIT_PLAN", ["BNFT_PLN_ID"], ["BENEFIT_PLAN_ID"])]
        g = sg.SchemaGraph(self.m, self.c)
        self.assertEqual(sg.find(g, ["S.PRODUCT", "S.BENEFIT"], self.c)["status"], "NO_CONNECTION")
        r = sg.find(g, ["S.PRODUCT", "S.BENEFIT"], self.c, inferred=True)
        self.assertEqual(r["paths"][0]["tables"], ["S.PRODUCT", "S.BENEFIT_PLAN", "S.BENEFIT"])
        self.assertIn("HCC_PROD_ID", r["paths"][0]["sql"]); self.assertIn("inferred relationship", r["paths"][0]["sql"])
        self.assertEqual(r["paths"][0]["edges"][0]["join"].count("="), 1)
    def test_fk_not_duplicated(self):
        self.m.fks = [("fk1", "S.BENEFIT_PLAN", "S.PRODUCT", ["PROD_ID"], ["HCC_PROD_ID"])]
        g = sg.SchemaGraph(self.m, self.c)
        self.assertEqual([e["type"] for e in g.edges if e["a"] == "S.BENEFIT_PLAN" and e["b"] == "S.PRODUCT"], ["FK"])
    def test_ranking_change_does_not_rebuild(self):
        a = sg.build_sig(self.c); self.c["weights"]["FK"] = 9; self.c["params"]["HOP_PENALTY"] = 3
        self.assertEqual(a, sg.build_sig(self.c))
        self.c["naming"][1]["enabled"] = False; self.assertNotEqual(a, sg.build_sig(self.c))
    def test_composite_key(self):
        m = meta(); m.tables |= {"S.PARENT", "S.CHILD"}
        m.cols["S.PARENT"] = {"A_ID": "NUMBER", "B_ID": "NUMBER"}; m.cols["S.CHILD"] = {"A_ID": "NUMBER", "B_ID": "NUMBER", "X": "NUMBER"}
        m.colinfo["S.PARENT"] = {c: ci("NUMBER", None, 10, 0) for c in m.cols["S.PARENT"]}; m.colinfo["S.CHILD"] = {c: ci("NUMBER", None, 10, 0) for c in m.cols["S.CHILD"]}
        m.keys["S.PARENT"] = [(("A_ID", "B_ID"), "P")]
        g = sg.SchemaGraph(m, self.c)
        e = [e for e in g.edges if e["a"] == "S.CHILD" and e["b"] == "S.PARENT"]
        self.assertEqual(len(e), 1); self.assertEqual(e[0]["bcols"], ["A_ID", "B_ID"])
    def test_validation_folds_into_score(self):
        e = {"score": 45, "evidence": []}
        inf.apply_validation(e, {"status": "VALIDATED", "high_match": True, "match_pct": 99.0, "child_rows": 10, "sampled": True, "observed_cardinality": "ONE_TO_MANY"}, self.c)
        self.assertEqual(e["final_score"], 65); self.assertEqual(e["final_type"], "STRONG_INFERRED")
    def test_config_roundtrip_with_rules(self):
        with tempfile.TemporaryDirectory() as d:
            c = sg.load_config(d); self.assertEqual(len(c["naming"]), len(inf.DEFAULT_RULES))
            c["naming"].append({"type": "ABBREVIATION", "pattern": "EMP", "replacement": "EMPLOYEE", "priority": 30, "enabled": True})
            c["inf_weights"][0]["score"] = 33
            c = sg.save_config(d, c); self.assertEqual(len(c["naming"]), len(inf.DEFAULT_RULES) + 1); self.assertEqual(c["inf_weights"][0]["score"], 33)
            c["naming"].append({"type": "ABBREVIATION", "pattern": "PRODUCT", "replacement": "PROD", "priority": 40})
            with self.assertRaises(ValueError): sg.save_config(d, c)
            c2 = sg.import_config(d, sg.cfg_path(d).read_bytes()); self.assertEqual(len(c2["naming"]), len(inf.DEFAULT_RULES) + 1)

if __name__ == "__main__": unittest.main()

class Subscription(unittest.TestCase):
    def test_bare_id_key_and_common_names(self):
        m = meta(); m.tables |= {"S.SUBSCRIPTION", "S.MEMBERSHIP"}
        m.cols["S.SUBSCRIPTION"] = {"HCC_ID": "NUMBER"}; m.cols["S.MEMBERSHIP"] = {"SUBSCRP_ID": "NUMBER"}
        for t in ("S.SUBSCRIPTION", "S.MEMBERSHIP"): m.colinfo[t] = {c: ci("NUMBER", None, 10, 0) for c in m.cols[t]}
        m.keys["S.SUBSCRIPTION"] = [(("HCC_ID",), "P")]
        c = cfg(); g = sg.SchemaGraph(m, c)
        e = [e for e in g.edges if e["a"] == "S.MEMBERSHIP" and e["b"] == "S.SUBSCRIPTION"]
        self.assertEqual(len(e), 1); self.assertEqual(e[0]["type"], "STRONG_INFERRED")
        # PROD_ID in many tables must not hide PRODUCT <-> BENEFIT_PLAN
        m2 = meta()
        for i in range(60):
            t = "S.T%d" % i; m2.tables.add(t); m2.cols[t] = {"PROD_ID": "NUMBER"}; m2.colinfo[t] = {"PROD_ID": ci("NUMBER", None, 10, 0)}
        g2 = sg.SchemaGraph(m2, c)
        self.assertTrue(any(e["a"] == "S.BENEFIT_PLAN" and e["b"] == "S.PRODUCT" for e in g2.edges))
