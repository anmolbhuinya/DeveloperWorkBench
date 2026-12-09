"""P6Spy SQL relationship discovery: parser, incremental ingestion, SQLGlot extraction, SQLite evidence, graph synchronization, API.
No Oracle needed: the metadata is a fake Meta (monkeypatched loader). Run:  python tests/test_p6spy_relations.py"""
import os, sys, json, time, shutil, tempfile, threading, unittest
from pathlib import Path
os.environ["DWB_NO_P6SPY_STARTUP"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import p6spy_relations as p6
import schema_graph as sg

REGRESSION = "SELECT * FROM PRODUCT p JOIN BENEFIT_PLAN bp ON p.HCC_PROD_ID = TO_CHAR(bp.PROD_ID)"


def line(sql, prep=None, ts="2026-12-09 20:00:00.123", ms=3, cat="statement", conn=1):
    return "%s@@%d@@%s@@%d@@%s@@%s\n" % (ts, ms, cat, conn, sql, prep if prep is not None else sql)


def meta():
    m = sg.Meta()
    S = "S"
    t = {"PRODUCT": {"PROD_ID": "NUMBER", "HCC_PROD_ID": "VARCHAR2", "NAME": "VARCHAR2", "VER_ID": "NUMBER"},
         "BENEFIT_PLAN": {"BENEFIT_PLAN_ID": "NUMBER", "PROD_ID": "NUMBER", "VER_ID": "NUMBER"},
         "BENEFIT": {"BENEFIT_ID": "NUMBER", "BENEFIT_PLAN_ID": "NUMBER"},
         "TABLE_A": {"ID": "NUMBER", "VERSION": "NUMBER"}, "TABLE_B": {"ID": "NUMBER", "VERSION": "NUMBER"}}
    for n, cs in t.items():
        m.tables.add("%s.%s" % (S, n)); m.cols["%s.%s" % (S, n)] = dict(cs)
        m.colinfo["%s.%s" % (S, n)] = {c: {"type": d, "length": 10, "precision": None, "scale": None, "nullable": True} for c, d in cs.items()}
    m.pks = {"S.PRODUCT": {"PROD_ID"}, "S.BENEFIT_PLAN": {"BENEFIT_PLAN_ID"}, "S.BENEFIT": {"BENEFIT_ID"}, "S.TABLE_A": {"ID", "VERSION"}}
    m.keys = {"S.PRODUCT": [(("PROD_ID",), "P")], "S.BENEFIT_PLAN": [(("BENEFIT_PLAN_ID",), "P")], "S.BENEFIT": [(("BENEFIT_ID",), "P")], "S.TABLE_A": [(("ID", "VERSION"), "P")]}
    m.fks = [("FK_BEN_PLAN", "S.BENEFIT", "S.BENEFIT_PLAN", ["BENEFIT_PLAN_ID"], ["BENEFIT_PLAN_ID"])]
    return m


class Base(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp()); self.logs = self.d / "logs"; self.logs.mkdir()
        self.store = p6.Store(self.d / "ev.sqlite"); self.log = self.logs / "spy.log"
        p6._SCOPES.clear()
    def tearDown(self):
        for s in list(p6._SCOPES.values()): p6.stop_monitor(s)
        shutil.rmtree(self.d, ignore_errors=True)
    def write(self, *lines, mode="a"):
        with open(self.log, mode + "b") as f:
            for l in lines: f.write(l.encode("utf-8"))
    def scan(self, **kw): return p6.ingest(self.store, [self.log], **kw)
    def rels(self): return self.store.relationships()


class Parser(Base):
    def test_record_fields_and_effective_sql(self):
        r = p6.parse_record(line("SELECT * FROM A WHERE x = 5 AND y = 'z'", "SELECT * FROM A WHERE x = ? AND y = ?").rstrip("\n"))
        self.assertEqual((r["ts"], r["ms"], r["cat"], r["conn"]), ("2026-12-09 20:00:00.123", 3, "statement", "1")); self.assertIn("x = 5", r["sql"])      # effective SQL is the primary input
    def test_at_at_inside_sql(self):
        r = p6.parse_record(line("SELECT * FROM A WHERE x = 'a@@b'", "SELECT * FROM A WHERE x = ?").rstrip("\n")); self.assertEqual(r["sql"], "SELECT * FROM A WHERE x = 'a@@b'")
    def test_malformed_records(self):
        for bad in ("garbage", "2026-12-09 20:00:00.1@@x@@statement@@1@@SELECT 1@@SELECT 1", "not-a-time@@1@@statement@@1@@SELECT 1@@SELECT 1", "2026-12-09 20:00:00.123@@1@@statement@@1@@@@"):
            with self.assertRaises(ValueError): p6.parse_record(bad)
    def test_ambiguous_split_is_a_failure(self):
        with self.assertRaises(ValueError): p6.parse_record("2026-12-09 20:00:00.123@@1@@statement@@1@@SELECT 'a@@b@@c' FROM X@@Q@@R")
    def test_normalization_and_fingerprint(self):
        a = p6.fingerprint("select *  from t where a = 5 and b in (1,2,3)"); b = p6.fingerprint("SELECT * FROM T WHERE A = 99 AND B IN (7, 8)")
        self.assertEqual(a, b); self.assertNotEqual(a, p6.fingerprint("SELECT * FROM T WHERE A = 5"))


class Extraction(Base):
    def one(self, sql):
        r, d = p6.extract(sql); self.assertEqual(len(r), 1, (r, d)); return r[0]
    def test_explicit_join_regression(self):
        r = self.one(REGRESSION)
        self.assertEqual((r["ltab"], r["lcols"], r["ltpl"], r["rtab"], r["rcols"], r["rtpl"]), ("BENEFIT_PLAN", ["PROD_ID"], ["TO_CHAR({})"], "PRODUCT", ["HCC_PROD_ID"], ["{}"]))
    def test_implicit_join_ignores_filters(self):
        r = self.one("SELECT * FROM PRODUCT p, BENEFIT_PLAN bp WHERE p.HCC_PROD_ID = TO_CHAR(bp.PROD_ID) AND p.NAME = 'x' AND bp.VER_ID = 3")
        self.assertEqual(r["lcols"], ["PROD_ID"]); self.assertEqual(r["join_types"], ["IMPLICIT"])
    def test_composite(self):
        r = self.one("SELECT * FROM S.TABLE_A a JOIN S.TABLE_B b ON a.ID = b.ID AND a.VERSION = b.VERSION"); self.assertEqual((r["ltab"], r["lcols"], r["rcols"]), ("S.TABLE_A", ["ID", "VERSION"], ["ID", "VERSION"]))
    def test_function_based_to_number(self):
        r = self.one("SELECT * FROM PRODUCT p JOIN BENEFIT_PLAN bp ON TO_NUMBER(p.HCC_PROD_ID DEFAULT NULL ON CONVERSION ERROR) = bp.PROD_ID")
        self.assertEqual(r["rtpl"], ["TO_NUMBER({} DEFAULT NULL ON CONVERSION ERROR)"]); self.assertEqual(r["ltpl"], ["{}"])
    def test_different_conversions_are_different_relationships(self):
        a = self.one(REGRESSION); b = self.one("SELECT * FROM PRODUCT p JOIN BENEFIT_PLAN bp ON TO_NUMBER(p.HCC_PROD_ID) = bp.PROD_ID"); self.assertNotEqual(p6.rel_key(a), p6.rel_key(b))
    def test_alias_resolution_and_subqueries(self):
        r, d = p6.extract("SELECT * FROM PRODUCT p WHERE EXISTS (SELECT 1 FROM BENEFIT_PLAN bp WHERE bp.PROD_ID = p.PROD_ID) AND p.NAME IN (SELECT n FROM X x WHERE x.k = p.k)")
        self.assertEqual({(x["ltab"], x["rtab"]) for x in r}, {("BENEFIT_PLAN", "PRODUCT"), ("PRODUCT", "X")}); self.assertEqual({x["join_types"][0] for x in r}, {"CORRELATED"})
    def test_cte_and_unqualified_are_diagnostics_not_relationships(self):
        r, d = p6.extract("WITH c AS (SELECT * FROM T1) SELECT * FROM c JOIN T2 ON c.id = T2.id"); self.assertEqual(r, []); self.assertTrue(d)
        r, d = p6.extract("SELECT * FROM A a JOIN B b ON id = b.id"); self.assertEqual(r, []); self.assertTrue(d)
    def test_or_and_self_join_skipped(self):
        self.assertEqual(p6.extract("SELECT * FROM A a JOIN B b ON a.id = b.id OR a.x = b.x")[0], [])
        self.assertEqual(p6.extract("SELECT * FROM A a JOIN A a2 ON a.id = a2.pid")[0], [])
    def test_oracle_outer_join_and_binds(self):
        self.assertEqual(self.one("SELECT * FROM A a, B b WHERE a.id = b.id(+)")["join_types"], ["OUTER"])
        self.assertEqual(self.one("SELECT * FROM A a JOIN B b ON a.id = b.id WHERE a.q = :1")["ltab"], "A")
    def test_unparseable_raises(self):
        with self.assertRaises(p6.ParseError): p6.extract("SELECT FROM JOIN WHERE ((")


class Ingestion(Base):
    def test_existing_log_processed_and_evidence_persisted(self):
        self.write(line(REGRESSION)); r = self.scan()
        self.assertEqual((r["statements"], r["new_patterns"], r["relationships_new"], r["parse_failures"]), (1, 1, 1, 0))
        row = self.rels()[0]; self.assertEqual((row["ltab"], row["rtab"], row["exec_count"], row["patterns"]), ("BENEFIT_PLAN", "PRODUCT", 1, 1))
    def test_incremental_reads_only_new_content(self):
        self.write(line(REGRESSION)); self.scan(); self.assertEqual(self.scan()["statements"], 0)
        self.write(line(REGRESSION), line("SELECT * FROM A a JOIN B b ON a.id = b.id")); r = self.scan(); self.assertEqual(r["statements"], 2)
        self.assertEqual(r["relationships_updated"], 1); self.assertEqual(r["relationships_new"], 1)
        self.assertEqual(sorted(x["exec_count"] for x in self.rels()), [1, 2])
    def test_checkpoint_persisted_and_resumes_after_restart(self):
        self.write(line(REGRESSION)); self.scan(); size = self.log.stat().st_size
        cp = p6.Store(self.d / "ev.sqlite").totals()["checkpoints"][0]; self.assertEqual((cp["offset"], cp["source"]), (size, "spy.log"))
        self.assertEqual(p6.ingest(p6.Store(self.d / "ev.sqlite"), [self.log])["statements"], 0)
    def test_incomplete_final_record_waits(self):
        full = line(REGRESSION); self.write(line(REGRESSION), full[:40])
        self.assertEqual(self.scan()["statements"], 1); self.write(full[40:]); self.assertEqual(self.scan()["statements"], 1); self.assertEqual(self.rels()[0]["exec_count"], 2)
    def test_interrupted_scan_does_not_duplicate(self):
        self.write(*[line(REGRESSION) for _ in range(30)])
        old = p6.BATCH_RECORDS; p6.BATCH_RECORDS = 10
        try:
            cancel = threading.Event(); n = {"i": 0}
            def parse(sql):
                n["i"] += 1
                if n["i"] == 1: return p6.extract(sql)
                return p6.extract(sql)
            class C:
                def __init__(s): s.calls = 0
                def is_set(s):
                    s.calls += 1; return s.calls > 12                          # cancel part-way through the second batch
            r = p6.ingest(self.store, [self.log], cancel=C())
            self.assertTrue(r["cancelled"]); done = self.rels()[0]["exec_count"]; self.assertTrue(0 < done < 30)
            p6.ingest(self.store, [self.log]); self.assertEqual(self.rels()[0]["exec_count"], 30)               # resume: nothing lost, nothing doubled
        finally: p6.BATCH_RECORDS = old
    def test_sqlite_failure_does_not_advance_checkpoint(self):
        self.write(line(REGRESSION)); real = self.store.tx
        class Boom(Exception): pass
        def bad(): raise p6.sqlite3.OperationalError("disk full")
        self.store.tx = bad
        r = self.scan(); self.store.tx = real
        self.assertTrue(any("disk full" in w for w in r["warnings"])); self.assertEqual(self.store.totals().get("offset", 0), 0)
        self.assertEqual(self.scan()["relationships_new"], 1)
    def test_truncation_and_replacement(self):
        self.write(line(REGRESSION), line(REGRESSION)); self.scan()
        self.write(line("SELECT * FROM A a JOIN B b ON a.id = b.id"), mode="w")                       # shorter file: truncated
        r = self.scan(); self.assertTrue(any("truncated" in w for w in r["warnings"])); self.assertEqual(r["statements"], 1)
        self.write(line("SELECT * FROM Z z JOIN Y y ON z.id = y.id") * 3, mode="w")                   # different content, larger: replaced
        r = self.scan(); self.assertTrue(any("replaced" in w or "truncated" in w for w in r["warnings"])); self.assertEqual(r["statements"], 3)
    def test_rotation_by_rename_is_not_reprocessed(self):
        self.write(line(REGRESSION)); self.scan(); self.log.rename(self.logs / "spy.log.1")
        self.assertEqual(p6.ingest(self.store, [self.logs / "spy.log.1"])["statements"], 0)
    def test_missing_log_file(self):
        d, files, warn = p6.log_sources({"pattern": "spy.log"}, self.logs); self.assertEqual(files, []); self.assertIn("No log file", warn)
        self.assertEqual(p6.ingest(self.store, [self.log])["statements"], 0)
    def test_malformed_records_do_not_stop_ingestion(self):
        self.write("garbage line\n", line(REGRESSION), "2026-12-09 20:00:00.1@@x\n", line("SELECT FROM JOIN WHERE (( a = 1"))
        r = self.scan(); self.assertEqual(r["relationships_new"], 1); self.assertEqual(r["parse_failures"], 3)
    def test_repeated_execution_aggregates(self):
        self.write(*[line(REGRESSION.replace("p.HCC", "p.HCC"), ms=i) for i in range(1, 51)]); self.scan()
        row = self.rels()[0]; self.assertEqual((row["exec_count"], row["patterns"]), (50, 1)); self.assertEqual(self.store.totals()["patterns"], 1)
    def test_parameter_values_are_not_stored(self):
        self.write(line("SELECT * FROM A a JOIN B b ON a.id = b.id WHERE a.ssn = '123-45-6789' AND a.n = 987654", "SELECT * FROM A a JOIN B b ON a.id = b.id WHERE a.ssn = ? AND a.n = ?")); self.scan()
        c = self.store.connect(); dump = " ".join(str(tuple(r)) for t in ("sql_fingerprint", "relationship", "parse_failure") for r in c.execute("SELECT * FROM " + t)); c.close()
        self.assertNotIn("123-45", dump); self.assertNotIn("987654", dump)
    def test_non_statement_categories_skipped(self):
        self.write(line(REGRESSION, cat="commit"), line(REGRESSION, cat="resultset")); r = self.scan(); self.assertEqual((r["statements"], r["skipped"]), (0, 2))
    def test_log_directory_validation(self):
        with self.assertRaises(ValueError): p6.clean_settings({"pattern": "../x"})
        with self.assertRaises(ValueError): p6.clean_settings({"interval": 1})
        with self.assertRaises(ValueError): p6.log_sources({"log_dir": str(self.d.parent), "pattern": "spy.log"}, self.logs, [self.d])
    def test_clear_resets_everything_and_holds_auto(self):
        self.write(line(REGRESSION)); sc = p6.scope_for(self.d / "ev.sqlite"); p6.run_scan(sc, [self.log], "manual")
        p6.clear_evidence(sc, True)
        t = sc.store.totals(); self.assertEqual((t["relationships"], t["patterns"], t["offset"]), (0, 0, 0)); self.assertEqual(sc.store.get("hold_auto"), "1")
        self.assertTrue(self.log.exists())                                                              # the log itself is never touched
        p6.run_scan(sc, [self.log], "manual"); self.assertEqual(sc.store.get("hold_auto"), "0"); self.assertEqual(sc.store.totals()["relationships"], 1)
    def test_concurrent_scans_prevented(self):
        sc = p6.scope_for(self.d / "ev.sqlite"); self.write(line(REGRESSION)); gate = threading.Event(); orig = p6.ingest
        p6.ingest = lambda *a, **k: (gate.wait(5), orig(*a, **k))[1]
        try:
            t = p6.start_scan(sc, [self.log], "manual"); time.sleep(0.3)
            with self.assertRaises(p6.Busy): p6.run_scan(sc, [self.log], "manual")
            gate.set(); t.join(10)
        finally: p6.ingest = orig


class Validation(Base):
    def specs(self, *sqls, m=None):
        self.write(*[line(s) for s in sqls]); self.scan(); m = m or meta(); g = sg.SchemaGraph(m, sg.load_config(self.d))
        return p6.build_specs(m, "S", self.rels(), g.mapping_index())
    def test_validated_and_direction_from_keys(self):
        s, c = self.specs("SELECT * FROM BENEFIT b JOIN BENEFIT_PLAN bp ON b.BENEFIT_PLAN_ID = bp.BENEFIT_PLAN_ID", "SELECT * FROM PRODUCT p JOIN BENEFIT_PLAN bp ON p.PROD_ID = bp.PROD_ID")
        by = {(x["child"], x["parent"]) for x in s}; self.assertIn(("S.BENEFIT_PLAN", "S.PRODUCT"), by); self.assertEqual(c["validated"], 2)
        self.assertTrue(any(x["attach_to"] is not None for x in s))                                    # the FK mapping gets the evidence attached instead of a duplicate edge
    def test_unresolved_table_and_column(self):
        s, c = self.specs("SELECT * FROM NOPE n JOIN PRODUCT p ON n.id = p.PROD_ID", "SELECT * FROM PRODUCT p JOIN BENEFIT_PLAN bp ON p.NOPE_COL = bp.PROD_ID")
        self.assertEqual((s, c["unresolved_table"], c["unresolved_column"]), ([], 1, 1)); self.assertEqual(len(self.rels()), 2)         # kept in SQLite for later


class Graph(Base):
    """The mandatory regression through the graph, ranking, pathfinding and persistence."""
    def graph(self):
        g = sg.SchemaGraph(meta(), sg.load_config(self.d)); self.sc = p6.scope_for(self.d / "ev.sqlite"); return g
    def test_regression_end_to_end(self):
        self.write(line(REGRESSION)); self.scan(); g = self.graph(); cfg = sg.load_config(self.d)
        st = sg.sync_observed(g, self.sc, "S")
        self.assertEqual(st["observed_edges"], 1); e = [x for x in g.edges if x["type"] == "SQL_OBSERVED"][0]
        self.assertEqual((e["a"], e["b"], e["acols"], e["bcols"]), ("S.BENEFIT_PLAN", "S.PRODUCT", ["PROD_ID"], ["HCC_PROD_ID"]))
        r = sg.find(g, ["S.PRODUCT", "S.BENEFIT_PLAN"], cfg, inferred=False)
        self.assertEqual(r["status"], "OK"); p = r["paths"][0]; self.assertEqual(p["edges"][0]["type"], "SQL_OBSERVED")
        self.assertIn("TO_CHAR(", p["sql"]); self.assertIn('"HCC_PROD_ID"', p["sql"])                         # conversion preserved in the generated JOIN
        self.assertEqual(p["score"]["edge_weights"], cfg["weights"]["SQL_OBSERVED"])                           # Excel weight applied
        ed = p["edges"][0]; self.assertEqual(ed["kind"], "observed"); self.assertEqual((ed["observed"]["source"], ed["observed"]["exec_count"], ed["observed"]["patterns"]), ("P6SPY", 1, 1))
    def test_weight_is_configurable_without_rebuild(self):
        self.write(line(REGRESSION)); self.scan(); g = self.graph(); sg.sync_observed(g, self.sc, "S"); cfg = sg.load_config(self.d); cfg["weights"]["SQL_OBSERVED"] = 7
        cfg = sg.save_config(self.d, cfg); self.assertEqual(sg.build_sig(cfg), sg.build_sig(sg.load_config(self.d)))
        r = sg.find(g, ["S.PRODUCT", "S.BENEFIT_PLAN"], cfg); self.assertEqual(r["paths"][0]["score"]["edge_weights"], 7)
        self.assertEqual(sg.DEFAULTS["weights"]["SQL_OBSERVED"], 1.75)
    def test_include_toggle_excludes_from_pathfinding_but_keeps_evidence(self):
        self.write(line(REGRESSION)); self.scan(); g = self.graph(); sg.sync_observed(g, self.sc, "S"); cfg = sg.load_config(self.d); cfg["p6spy"]["include"] = False
        self.assertEqual(sg.find(g, ["S.PRODUCT", "S.BENEFIT_PLAN"], cfg)["status"], "NO_CONNECTION"); self.assertEqual(len(self.rels()), 1)
        self.assertEqual(sg.neighbours(g, "S.PRODUCT", cfg)["shown"], 0)
    def test_sync_is_incremental_and_atomic(self):
        self.write(line(REGRESSION)); self.scan(); g = self.graph(); sg.sync_observed(g, self.sc, "S"); adj_before, other = g.adj, g.adj["S.BENEFIT"]
        self.write(line(REGRESSION)); self.scan(); sg.sync_observed(g, self.sc, "S")
        self.assertIsNot(g.adj, adj_before); self.assertIs(g.adj["S.BENEFIT"], other)                      # untouched tables keep their adjacency list
        self.assertEqual([x for x in g.edges if x["type"] == "SQL_OBSERVED"][0]["info"]["observed"]["exec_count"], 2)
        self.assertEqual(g.stats["fk_edges"], 1)
    def test_fk_edge_gets_evidence_without_duplicate(self):
        self.write(line("SELECT * FROM BENEFIT b JOIN BENEFIT_PLAN bp ON b.BENEFIT_PLAN_ID = bp.BENEFIT_PLAN_ID")); self.scan(); g = self.graph(); st = sg.sync_observed(g, self.sc, "S")
        self.assertEqual((st["observed_edges"], st["observed_attached"]), (0, 1)); fk = [e for e in g.edges if e["type"] == "FK"][0]; self.assertEqual(fk["info"]["observed"]["source"], "P6SPY")
    def test_clear_removes_only_p6spy_evidence(self):
        self.write(line("SELECT * FROM BENEFIT b JOIN BENEFIT_PLAN bp ON b.BENEFIT_PLAN_ID = bp.BENEFIT_PLAN_ID"), line(REGRESSION)); self.scan(); g = self.graph(); sg.sync_observed(g, self.sc, "S")
        p6.clear_evidence(self.sc, False); sg.sync_observed(g, self.sc, "S")
        self.assertEqual(len([e for e in g.edges if e["type"] == "SQL_OBSERVED"]), 0); fk = [e for e in g.edges if e["type"] == "FK"]
        self.assertEqual(len(fk), 1); self.assertNotIn("observed", fk[0]["info"])
    def test_relationship_survives_log_deletion_and_restart(self):
        self.write(line(REGRESSION)); self.scan(); self.log.unlink()
        g = self.graph(); p6._SCOPES.clear(); sc = p6.scope_for(self.d / "ev.sqlite")                           # "restart": fresh scope + fresh graph, no log file
        self.assertEqual(sg.sync_observed(g, sc, "S")["observed_edges"], 1)
        self.assertEqual(sg.find(g, ["S.PRODUCT", "S.BENEFIT_PLAN"], sg.load_config(self.d))["status"], "OK")
    def test_multi_table_path_through_observed_edge(self):
        self.write(line(REGRESSION)); self.scan(); g = self.graph(); sg.sync_observed(g, self.sc, "S")
        r = sg.find(g, ["S.PRODUCT", "S.BENEFIT"], sg.load_config(self.d)); self.assertEqual(r["status"], "OK"); self.assertEqual(r["paths"][0]["tables"], ["S.PRODUCT", "S.BENEFIT_PLAN", "S.BENEFIT"])
    def test_excel_p6spy_settings_default_and_persist(self):
        cfg = sg.load_config(self.d); self.assertEqual(cfg["p6spy"], {"auto": False, "log_dir": "", "pattern": "spy.log", "interval": 60, "include": True})
        cfg["p6spy"] = {"auto": True, "log_dir": "", "pattern": "spy.log*", "interval": 30, "include": False}; sg.save_config(self.d, cfg)
        self.assertEqual(sg.load_config(self.d)["p6spy"], cfg["p6spy"])
        import openpyxl; wb = openpyxl.load_workbook(str(sg.cfg_path(self.d))); self.assertIn("P6SpyIngestion", wb.sheetnames)               # its own sheet
        old = {k: v for k, v in sg.load_config(self.d).items() if k != "p6spy"}                                  # a save that omits the section keeps it
        self.assertTrue(sg.save_config(self.d, {"weights": old["weights"]})["p6spy"]["auto"])


class Api(Base):
    def setUp(self):
        super().setUp()
        from flask import Flask
        self.orig = sg.load_oracle_metadata; sg.load_oracle_metadata = lambda conn, schema: meta()
        sg.CACHE = sg.GraphCache()
        class Conn:
            def close(s): pass
        self.app = Flask(__name__)
        sg.register(self.app, lambda: Conn(), str(self.d), str(self.d / "apps"), p6_logs=lambda dn: self.logs, p6_pull=None, p6_roots=[self.d])
        self.c = self.app.test_client(); self.q = "?schema=S&app=payor"
    def tearDown(self):
        sg.load_oracle_metadata = self.orig; super().tearDown()
    def j(self, method, path, **kw): return getattr(self.c, method)("/api/schema/" + path + self.q, **kw).get_json()
    def wait(self, timeout=15):
        t0 = time.time()
        while time.time() - t0 < timeout:
            s = self.j("get", "p6spy/status")
            if s["ingestion"]["status"] != "RUNNING": return s
            time.sleep(0.1)
        self.fail("scan did not finish")
    def test_defaults_no_scan_and_scan_now_works_with_monitoring_off(self):
        self.write(line(REGRESSION)); s = self.j("get", "p6spy/status")
        self.assertFalse(s["settings"]["auto"]); self.assertFalse(s["monitoring"]["running"]); self.assertEqual(s["totals"]["relationships"], 0); self.assertEqual(s["monitoring"]["text"], "Disabled")
        self.assertTrue(self.j("post", "p6spy/scan")["started"]); s = self.wait()
        self.assertEqual((s["ingestion"]["status"], s["totals"]["relationships"]), ("IDLE", 1)); self.assertEqual(s["ingestion"]["result"]["relationships_new"], 1)
        self.assertEqual(s["ingestion"]["result"]["sync"]["observed_edges"], 1)                                # graph synchronized automatically after Scan Now
    def test_find_uses_observed_edge_and_survives_log_deletion_and_restart(self):
        self.write(line(REGRESSION)); self.j("post", "p6spy/scan"); self.wait()
        f = self.j("post", "relationships/find", json={"schema": "S", "tables": ["S.PRODUCT", "S.BENEFIT_PLAN"]}); self.assertEqual(f["paths"][0]["edges"][0]["type"], "SQL_OBSERVED")
        self.log.unlink(); sg.CACHE = sg.GraphCache(); p6._SCOPES.clear()                                       # log deleted + restart (graph rebuilt from metadata + SQLite)
        f = self.j("post", "relationships/find", json={"schema": "S", "tables": ["S.PRODUCT", "S.BENEFIT_PLAN"]}); self.assertEqual(f["paths"][0]["edges"][0]["type"], "SQL_OBSERVED")
        self.assertEqual(self.j("get", "p6spy/status")["ingestion"]["status"], "IDLE")
        r = self.j("post", "graph/refresh"); self.assertTrue(r["ok"]); self.assertEqual(r["stats"]["observed_edges"], 1)                 # schema graph refresh reloads persisted evidence
    def test_clear_needs_confirmation_then_clears_graph_and_keeps_fk(self):
        self.write(line(REGRESSION), line("SELECT * FROM BENEFIT b JOIN BENEFIT_PLAN bp ON b.BENEFIT_PLAN_ID = bp.BENEFIT_PLAN_ID")); self.j("post", "p6spy/scan"); self.wait()
        r = self.c.post("/api/schema/p6spy/clear" + self.q, json={}); self.assertFalse(r.get_json()["ok"]); self.assertEqual(r.status_code, 400)
        self.assertEqual(self.j("get", "p6spy/status")["totals"]["relationships"], 2)
        s = self.j("post", "p6spy/clear", json={"confirm": True}); self.assertEqual((s["totals"]["relationships"], s["totals"]["offset"]), (0, 0))
        st = self.j("get", "graph/stats"); self.assertEqual((st["stats"]["observed_edges"], st["stats"]["fk_edges"]), (0, 1))
        f = self.j("post", "relationships/find", json={"schema": "S", "tables": ["S.BENEFIT", "S.BENEFIT_PLAN"]}); self.assertEqual(f["paths"][0]["edges"][0]["type"], "FK")
        self.assertTrue(self.log.exists())
    def test_enable_disable_monitoring_persists_and_scans_only_when_enabled(self):
        self.write(line(REGRESSION)); self.j("get", "p6spy/status")
        time.sleep(0.5); self.assertEqual(self.j("get", "p6spy/status")["totals"]["relationships"], 0)             # OFF: nothing scans on its own
        r = self.j("put", "p6spy/config", json={"auto": True, "interval": 5, "pattern": "spy.log", "include": True}); self.assertTrue(r["settings"]["auto"])
        self.assertTrue(self.j("get", "ranking/config")["config"]["p6spy"]["auto"])                              # persisted in the Excel workbook
        t0 = time.time()
        while time.time() - t0 < 15 and self.j("get", "p6spy/status")["totals"]["relationships"] == 0: time.sleep(0.3)
        s = self.j("get", "p6spy/status"); self.assertEqual(s["totals"]["relationships"], 1); self.assertTrue(s["monitoring"]["running"])
        self.j("put", "p6spy/config", json={"auto": False, "interval": 5, "pattern": "spy.log", "include": True}); time.sleep(0.5)
        self.write(line("SELECT * FROM A a JOIN B b ON a.id = b.id")); time.sleep(6); self.assertEqual(self.j("get", "p6spy/status")["totals"]["relationships"], 1)   # disabled: no more scanning
        self.assertFalse(self.j("get", "p6spy/status")["monitoring"]["running"])
    def test_no_duplicate_monitor_workers(self):
        sc = p6.scope_for(self.d / "apps" / "x" / "DataBase" / "Oracle" / "S" / "p6spy_evidence.sqlite")
        self.assertTrue(p6.ensure_monitor(sc, lambda: {"auto": True, "interval": 5}, lambda: ([], None), None)); self.assertFalse(p6.ensure_monitor(sc, lambda: {"auto": True, "interval": 5}, lambda: ([], None), None))
        self.assertEqual(len([t for t in threading.enumerate() if t.name == "p6spy-monitor"]), 1); p6.stop_monitor(sc)
    def test_clear_with_auto_on_holds_the_monitor(self):
        self.write(line(REGRESSION)); self.j("post", "p6spy/scan"); self.wait()
        self.j("put", "p6spy/config", json={"auto": True, "interval": 5, "pattern": "spy.log", "include": True})
        s = self.j("post", "p6spy/clear", json={"confirm": True}); self.assertTrue(s["monitoring"]["hold"]); time.sleep(7)
        self.assertEqual(self.j("get", "p6spy/status")["totals"]["relationships"], 0)                            # not re-imported behind the user's back
        self.j("post", "p6spy/scan"); self.wait(); self.assertEqual(self.j("get", "p6spy/status")["totals"]["relationships"], 1)
    def test_startup_restores_saved_monitoring(self):
        os.environ.pop("DWB_NO_P6SPY_STARTUP"); self.addCleanup(os.environ.__setitem__, "DWB_NO_P6SPY_STARTUP", "1")
        cp = self.d / "apps" / "Payor" / "DataBase" / "Oracle" / "S" / sg.CONFIG_NAME; cp.parent.mkdir(parents=True); cfg = sg._copy_defaults(); cfg["p6spy"]["auto"] = True; sg._write_cfg(cp, cfg, 1)
        from flask import Flask
        sg.register(Flask("x"), lambda: None, str(self.d), str(self.d / "apps"), p6_logs=lambda dn: self.logs, p6_roots=[self.d])
        t0 = time.time(); sc = p6.scope_for(cp.parent / "p6spy_evidence.sqlite")
        while time.time() - t0 < 10 and not p6.monitor_running(sc): time.sleep(0.2)
        self.assertTrue(p6.monitor_running(sc))
    def test_ranking_ui_has_p6spy_section_and_no_rebuild_button(self):
        ui = (Path(__file__).resolve().parent.parent / "ui" / "src" / "pages" / "SchemaFinder.jsx").read_text(encoding="utf-8")
        for needle in ("P6Spy Ingestion Status", "Scan Now", "Clear SQL Evidence", "Automatic Monitoring"): self.assertIn(needle, ui)
        self.assertNotIn("Rebuild SQL", ui)
        self.assertNotIn("rebuild", [r.rule for r in self.app.url_map.iter_rules() if "p6spy" in r.rule])


class Perf(Base):
    def test_large_log_throughput(self):
        n = 100000
        with open(self.log, "wb") as f:
            for i in range(n):
                t = i % 400; f.write(line("SELECT * FROM T%d a JOIN T%d b ON a.ID = b.ID_%d WHERE a.K = %d" % (t, t + 1, t, i), ts="2026-12-09 20:%02d:%02d.000" % (i // 60 % 60, i % 60)).encode())
        t0 = time.time(); r = self.scan(); dt = time.time() - t0
        print("\n  %d records (%.1f MB): %.1fs, %d unique patterns, %d relationships" % (n, self.log.stat().st_size / 1e6, dt, r["new_patterns"], r["relationships_new"]))
        self.assertEqual((r["statements"], r["new_patterns"], r["relationships_new"]), (n, 400, 400)); self.assertLess(dt, 60)
        t0 = time.time(); self.assertEqual(self.scan()["statements"], 0); self.assertLess(time.time() - t0, 1)


if __name__ == "__main__":
    unittest.main(verbosity=1)
