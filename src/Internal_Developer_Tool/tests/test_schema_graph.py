import sys, tempfile, pathlib, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import schema_graph as sg

def meta():
    m = sg.Meta(); m.tables = {"S." + t for t in "A B C D E X".split()}
    m.fks = [("f1", "S.A", "S.B", ["B_ID"], ["ID"]), ("f2", "S.B", "S.C", ["C_ID"], ["ID"]), ("f3", "S.A", "S.C", ["C_ID"], ["ID"]), ("f4", "S.D", "S.C", ["C_ID"], ["ID"])]
    m.cols = {"S.E": {"ZIP_CD": "VARCHAR2"}, "S.X": {"ZIP_CD": "VARCHAR2", "CREATED_BY": "X"}, "S.A": {"CREATED_BY": "X"}}
    m.pks = {"S.E": {"ZIP_CD"}}
    return m

class T(unittest.TestCase):
    def setUp(self): self.cfg = sg._copy_defaults(); self.cfg["meta"] = {"version": 1}; self.g = sg.SchemaGraph(meta(), self.cfg)
    def test_two_tables_ranked(self):
        r = sg.find(self.g, ["S.A", "S.C"], self.cfg)
        self.assertEqual(r["status"], "OK"); self.assertEqual(r["paths"][0]["score"]["hops"], 1); self.assertEqual(len(r["paths"]), 2)
        self.assertIn("JOIN", r["paths"][0]["sql"])
    def test_multi_steiner(self):
        r = sg.find(self.g, ["S.A", "S.C", "S.D"], self.cfg)
        self.assertTrue(r["approximate"]); self.assertEqual(len(r["edges"]), 2)
    def test_no_connection_and_inference(self):
        self.assertEqual(sg.find(self.g, ["S.A", "S.X"], self.cfg)["status"], "NO_CONNECTION")
        r = sg.find(self.g, ["S.E", "S.X"], self.cfg, inferred=True)
        self.assertEqual(r["paths"][0]["edges"][0]["type"], "STRONG_INFERRED")
        self.assertEqual(self.g.stats["inferred_edges"], 1)       # CREATED_BY excluded
    def test_disconnected_partial(self):
        r = sg.find(self.g, ["S.A", "S.C", "S.X"], self.cfg)
        self.assertEqual(len(r["groups"]), 2); self.assertTrue(r["paths"])
    def test_validation_and_search(self):
        with self.assertRaises(ValueError): sg.find(self.g, ["S.A"], self.cfg)
        with self.assertRaises(ValueError): sg.ident("A;DROP")
        self.assertEqual(sg.search(self.g, "c")[0], "S.C")
    def test_config_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            c = sg.load_config(d); self.assertEqual(c["meta"]["version"], 1)
            c["params"]["HOP_PENALTY"] = 2.5; c = sg.save_config(d, c)
            self.assertEqual(c["meta"]["version"], 2); self.assertEqual(c["params"]["HOP_PENALTY"], 2.5)
            c2 = sg.import_config(d, sg.cfg_path(d).read_bytes()); self.assertEqual(c2["meta"]["version"], 3)
            with self.assertRaises(ValueError): sg.import_config(d, b"junk")
            with self.assertRaises(ValueError): sg.save_config(d, {"weights": {"FK": -1}})
if __name__ == "__main__": unittest.main()
