"""Schema relationship graph: table-to-table paths over Oracle foreign keys (and optional column-name inference).

Metadata only (ALL_TABLES / ALL_CONSTRAINTS / ALL_CONS_COLUMNS / ALL_TAB_COLUMNS) - no table rows are read, nothing is
persisted in the database. The graph is a small pure-Python structure (no networkx needed); Oracle access is isolated in
`load_oracle_metadata`, so another database only needs its own loader that returns the same `Meta`.
"""
import os, re, time, heapq, threading, shutil, datetime as _dt
from pathlib import Path

CONFIG_NAME = "relationship_ranking_config.xlsx"
SHEETS = ["RelationshipWeights", "RankingParameters", "ColumnExclusions", "TableExclusions", "ConfigurationMetadata"]
DEFAULTS = {
    "weights": {"FK": 1.0, "STRONG_INFERRED": 3.0, "WEAK_INFERRED": 6.0},
    "params": {"HOP_PENALTY": 0.5, "INFERRED_EDGE_PENALTY": 2.0, "MAX_PATHS": 5, "MAX_DEPTH": 10,
               "TIMEOUT_SECONDS": 10, "MAX_TABLES_PER_INFERRED_COLUMN": 40, "MAX_SELECTED_TABLES": 12, "MAX_NEIGHBOURS": 30},
    "col_excl": ["CREATED_BY", "CREATED_DATE", "CREATED_ON", "CREATED_TS", "UPDATED_BY", "UPDATED_DATE", "UPDATED_ON", "UPDATED_TS",
                 "MODIFIED_BY", "MODIFIED_DATE", "LAST_UPDATED", "LAST_UPDATE_DATE", "UPDATE_TS", "CREATE_TS", "VERSION", "STATUS",
                 "STATUS_CODE", "ACTIVE_IND", "ACTIVE_FLAG", "DESCRIPTION", "NAME", "COMMENTS", "NOTES", "CODE", "TYPE", "ROW_VERSION"],
    "tab_excl": [],
}
_IDENT = re.compile(r"^[A-Za-z][A-Za-z0-9_$#]{0,127}$")


def ident(s):
    s = (s or "").strip()
    if not _IDENT.match(s): raise ValueError("invalid identifier: %r" % s[:40])
    return s.upper()


def qident(s): return '"%s"' % ident(s)


# ---------------------------------------------------------------- ranking configuration (xlsx)
_cfg_lock = threading.RLock()


def cfg_path(base): return Path(base) / CONFIG_NAME


def _write_cfg(path, cfg, version, who="DWB"):
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active; ws.title = SHEETS[0]
    ws.append(["RelationshipType", "Weight"])
    for k, v in cfg["weights"].items(): ws.append([k, v])
    ws = wb.create_sheet(SHEETS[1]); ws.append(["Parameter", "Value"])
    for k, v in cfg["params"].items(): ws.append([k, v])
    ws = wb.create_sheet(SHEETS[2]); ws.append(["ColumnName"])
    for c in cfg["col_excl"]: ws.append([c])
    ws = wb.create_sheet(SHEETS[3]); ws.append(["TableName"])
    for c in cfg["tab_excl"]: ws.append([c])
    ws = wb.create_sheet(SHEETS[4]); ws.append(["Key", "Value"])
    ws.append(["Version", version]); ws.append(["LastModified", _dt.datetime.now().isoformat(timespec="seconds")]); ws.append(["ModifiedBy", who])
    tmp = str(path) + ".tmp"
    wb.save(tmp)
    os.replace(tmp, str(path))                                   # atomic


def _read_cfg(path):
    from openpyxl import load_workbook
    wb = load_workbook(str(path), read_only=True, data_only=True)
    try:
        miss = [s for s in SHEETS if s not in wb.sheetnames]
        if miss: raise ValueError("missing sheet(s): " + ", ".join(miss))
        rows = lambda n: [r for r in wb[n].iter_rows(min_row=2, values_only=True) if r and r[0] is not None and str(r[0]).strip()]
        cfg = {"weights": {}, "params": {}, "col_excl": [], "tab_excl": []}
        for k, v in rows("RelationshipWeights"):
            cfg["weights"][str(k).strip().upper()] = float(v)
        for k, v in rows("RankingParameters"):
            cfg["params"][str(k).strip().upper()] = float(v) if "." in str(v) or k in ("HOP_PENALTY", "INFERRED_EDGE_PENALTY") else int(float(v))
        cfg["col_excl"] = [str(r[0]).strip().upper() for r in rows("ColumnExclusions")]
        cfg["tab_excl"] = [str(r[0]).strip().upper() for r in rows("TableExclusions")]
        meta = {str(k): v for k, v, *_ in rows("ConfigurationMetadata")}
        for k, v in DEFAULTS["weights"].items(): cfg["weights"].setdefault(k, v)
        for k, v in DEFAULTS["params"].items(): cfg["params"].setdefault(k, v)
        for k, v in cfg["weights"].items():
            if v < 0: raise ValueError("negative weight for " + k)
        for k, v in cfg["params"].items():
            if v < 0: raise ValueError("negative parameter " + k)
        cfg["meta"] = {"version": int(float(meta.get("Version", 1) or 1)), "modified": str(meta.get("LastModified", "")), "by": str(meta.get("ModifiedBy", ""))}
        return cfg
    finally:
        wb.close()


def _copy_defaults():
    return {"weights": dict(DEFAULTS["weights"]), "params": dict(DEFAULTS["params"]), "col_excl": list(DEFAULTS["col_excl"]), "tab_excl": list(DEFAULTS["tab_excl"])}


def load_config(base):
    p = cfg_path(base)
    with _cfg_lock:
        if not p.exists():
            _write_cfg(p, _copy_defaults(), 1)
        try:
            return _read_cfg(p)
        except Exception:
            d = _copy_defaults(); d["meta"] = {"version": 0, "modified": "", "by": "defaults (config file unreadable)"}
            return d


def save_config(base, cfg, who="DWB"):
    """Validate, back up the current file, bump the version, write atomically."""
    p = cfg_path(base)
    clean = {"weights": {}, "params": {}, "col_excl": [], "tab_excl": []}
    for k, v in (cfg.get("weights") or {}).items(): clean["weights"][str(k).strip().upper()] = _num(v, k)
    for k, v in (cfg.get("params") or {}).items(): clean["params"][str(k).strip().upper()] = _num(v, k)
    for k in DEFAULTS["weights"]: clean["weights"].setdefault(k, DEFAULTS["weights"][k])
    for k in DEFAULTS["params"]: clean["params"].setdefault(k, DEFAULTS["params"][k])
    for k in ("col_excl", "tab_excl"):
        clean[k] = sorted({str(x).strip().upper() for x in (cfg.get(k) or []) if str(x).strip()})
    import filelock
    with _cfg_lock, filelock.FileLock(str(p) + ".lock", timeout=10):
        ver = 1
        if p.exists():
            try: ver = _read_cfg(p)["meta"]["version"] + 1
            except Exception: ver = 1
            bdir = p.parent / "relationship_config_backups"; bdir.mkdir(exist_ok=True)
            shutil.copy2(str(p), str(bdir / ("%s.%s.bak" % (CONFIG_NAME, _dt.datetime.now().strftime("%Y%m%d_%H%M%S")))))
            for old in sorted(bdir.glob("*.bak"))[:-10]: old.unlink(missing_ok=True)
        _write_cfg(p, clean, ver, who)
    return load_config(base)


def _num(v, k):
    try: f = float(v)
    except Exception: raise ValueError("%s must be a number" % k)
    if f < 0 or f > 1e6: raise ValueError("%s out of range" % k)
    return int(f) if f == int(f) and "PENALTY" not in str(k).upper() else f


def import_config(base, data, who="DWB"):
    """Validate an uploaded .xlsx (size, zip signature, sheets, numbers) and install it as the new config."""
    if not data or len(data) > 2 * 1024 * 1024: raise ValueError("file is empty or larger than 2 MB")
    if data[:2] != b"PK": raise ValueError("not an .xlsx file")
    tmp = cfg_path(base).with_name("upload.tmp.xlsx")
    tmp.write_bytes(data)
    try:
        try: cfg = _read_cfg(tmp)
        except ValueError: raise
        except Exception as e: raise ValueError("invalid workbook: %s" % e)
    finally:
        tmp.unlink(missing_ok=True)
    return save_config(base, cfg, who)


# ---------------------------------------------------------------- metadata + graph
class Meta:
    """tables: set of 'OWNER.TABLE'; fks: [(name, child, parent, [child cols], [parent cols])];
    cols: {'OWNER.TABLE': {col: datatype}}; pks: {'OWNER.TABLE': {col}}"""
    def __init__(self): self.tables, self.fks, self.cols, self.pks = set(), [], {}, {}


def load_oracle_metadata(conn, schema):
    schema = ident(schema)
    m = Meta(); cur = conn.cursor()
    cur.execute("SELECT table_name FROM all_tables WHERE owner = :o AND table_name NOT LIKE 'BIN$%'", {"o": schema})
    m.tables = {"%s.%s" % (schema, r[0]) for r in cur.fetchall()}
    cur.execute("""SELECT c.constraint_name, c.table_name, rc.owner, rc.table_name, cc.column_name, rcc.column_name
        FROM all_constraints c
        JOIN all_cons_columns cc  ON cc.constraint_name = c.constraint_name AND cc.owner = c.owner
        JOIN all_constraints rc   ON rc.constraint_name = c.r_constraint_name AND rc.owner = c.r_owner
        JOIN all_cons_columns rcc ON rcc.constraint_name = rc.constraint_name AND rcc.owner = rc.owner AND rcc.position = cc.position
        WHERE c.owner = :o AND c.constraint_type = 'R' ORDER BY c.constraint_name, cc.position""", {"o": schema})
    cons = {}
    for cn, ct, ro, rt, c1, c2 in cur.fetchall():
        d = cons.setdefault(cn, ["%s.%s" % (schema, ct), "%s.%s" % (ro, rt), [], []]); d[2].append(c1); d[3].append(c2)
    m.fks = [(cn, d[0], d[1], d[2], d[3]) for cn, d in cons.items()]
    for a, b in ((f[1], f[2]) for f in m.fks): m.tables.add(a); m.tables.add(b)
    cur.execute("SELECT table_name, column_name, data_type FROM all_tab_columns WHERE owner = :o ORDER BY table_name, column_id", {"o": schema})
    for t, c, dt in cur.fetchall(): m.cols.setdefault("%s.%s" % (schema, t), {})[c] = dt
    cur.execute("""SELECT k.table_name, cc.column_name FROM all_constraints k JOIN all_cons_columns cc
                   ON cc.constraint_name = k.constraint_name AND cc.owner = k.owner WHERE k.owner = :o AND k.constraint_type = 'P'""", {"o": schema})
    for t, c in cur.fetchall(): m.pks.setdefault("%s.%s" % (schema, t), set()).add(c)
    cur.close()
    return m


class SchemaGraph:
    """edges: list of dicts {id, a, b, type, acols, bcols, name}; a = child (holds the FK / the non-key side), b = parent."""
    def __init__(self, meta, cfg, built=None):
        self.nodes = sorted(meta.tables)
        fkc = {(f[1], c) for f in meta.fks for c in f[3]}
        self.cols = {t: {c: dt + (" PK" if c in meta.pks.get(t, ()) else "") + (" FK" if (t, c) in fkc else "") for c, dt in cs.items()} for t, cs in meta.cols.items()}
        self.edges, self.adj = [], {n: [] for n in self.nodes}
        self.built = built or _dt.datetime.now().isoformat(timespec="seconds")
        excl_t = set(cfg["tab_excl"])
        ok = lambda n: n.split(".", 1)[1] not in excl_t
        pair_fk = set()
        for name, a, b, ac, bc in meta.fks:
            if a == b or not ok(a) or not ok(b): continue
            self._add(a, b, "FK", ac, bc, name); pair_fk.add(frozenset((a, b)))
        self.fk_count = len(self.edges)
        # inferred: same column name + same data type, not already linked by an FK; inverted index column -> tables
        excl_c, mx = set(cfg["col_excl"]), int(cfg["params"].get("MAX_TABLES_PER_INFERRED_COLUMN", 40))
        by_col = {}
        for t, cols in meta.cols.items():
            if t in meta.tables and ok(t):
                for c in cols: by_col.setdefault(c, []).append(t)
        for c, tabs in by_col.items():
            if c in excl_c or len(tabs) < 2 or len(tabs) > mx: continue
            tabs.sort()
            for i in range(len(tabs)):
                for j in range(i + 1, len(tabs)):
                    x, y = tabs[i], tabs[j]
                    if frozenset((x, y)) in pair_fk or meta.cols[x][c] != meta.cols[y][c]: continue
                    xk, yk = c in meta.pks.get(x, ()), c in meta.pks.get(y, ())
                    if xk == yk: kind, a, b = "WEAK_INFERRED", x, y            # key in both or neither: direction unknown
                    else:
                        kind = "STRONG_INFERRED"                                # the non-key side points at the key side
                        a, b = (y, x) if xk else (x, y)
                    self._add(a, b, kind, [c], [c], "inferred:" + c)
        self.stats = {"tables": len(self.nodes), "fk_edges": self.fk_count, "inferred_edges": len(self.edges) - self.fk_count,
                      "components": self._components(), "built": self.built}

    def _add(self, a, b, kind, ac, bc, name):
        e = {"id": len(self.edges), "a": a, "b": b, "type": kind, "acols": list(ac), "bcols": list(bc), "name": name}
        self.edges.append(e); self.adj.setdefault(a, []).append(e); self.adj.setdefault(b, []).append(e)

    def _components(self):
        seen, comp, n = {}, 0, 0
        self.comp = seen
        for s in self.nodes:
            if s in seen: continue
            n += 1; st = [s]; seen[s] = n
            while st:
                u = st.pop()
                for e in self.adj.get(u, ()):
                    v = e["b"] if e["a"] == u else e["a"]
                    if v not in seen: seen[v] = n; st.append(v)
        return n

    # ---- path search
    def cost(self, e, cfg, inferred):
        p, w = cfg["params"], cfg["weights"]
        return w.get(e["type"], 1.0) + p["HOP_PENALTY"] + (p["INFERRED_EDGE_PENALTY"] if e["type"] != "FK" else 0.0)

    def k_paths(self, src, dst, cfg, inferred, k, depth, deadline):
        """K cheapest simple paths (uniform-cost enumeration over positive costs). -> (paths, status)"""
        heap, out, n = [(0.0, 0, [src], [])], [], 1
        while heap:
            if time.time() > deadline: return out, "TIMEOUT"
            c, _, nodes, es = heapq.heappop(heap)
            u = nodes[-1]
            if u == dst:
                out.append((nodes, es))
                if len(out) >= k: return out, ("OK" if not heap else "LIMIT_REACHED")
                continue
            if len(es) >= depth: continue
            for e in self.adj.get(u, ()):
                if not inferred and e["type"] != "FK": continue
                v = e["b"] if e["a"] == u else e["a"]
                if v in nodes: continue
                n += 1
                heapq.heappush(heap, (c + self.cost(e, cfg, inferred), n, nodes + [v], es + [e]))
        return out, "OK"

    def score(self, es, cfg):
        p, w = cfg["params"], cfg["weights"]
        sw = sum(w.get(e["type"], 1.0) for e in es); hp = len(es) * p["HOP_PENALTY"]
        inf = sum(1 for e in es if e["type"] != "FK"); ip = inf * p["INFERRED_EDGE_PENALTY"]
        return {"total": round(sw + hp + ip, 4), "edge_weights": round(sw, 4), "hop_penalty": round(hp, 4), "inferred_penalty": round(ip, 4),
                "hops": len(es), "inferred_edges": inf}


def _edge_out(e, frm=None):
    return {"id": e["id"], "from": e["a"], "to": e["b"], "type": e["type"], "label": ", ".join(e["acols"]) + " → " + ", ".join(e["bcols"]),
            "kind": "inferred" if e["type"] != "FK" else "", "name": e["name"]}


def build_sql(order, es):
    """Oracle JOIN over tables in `order` (connected through edges `es`); text only, never executed."""
    if not order: return ""
    al = {t: "t%d" % (i + 1) for i, t in enumerate(order)}
    done, parts = {order[0]}, ["SELECT *\nFROM %s %s" % (_qn(order[0]), al[order[0]])]
    pend = list(es)
    while pend:
        prog = False
        for e in list(pend):
            a, b = e["a"], e["b"]
            if (a in done) == (b in done): 
                if a in done and b in done: pend.remove(e)
                continue
            new = b if a in done else a
            on = " AND ".join("%s.%s = %s.%s" % (al[e["a"]], qident(x), al[e["b"]], qident(y)) for x, y in zip(e["acols"], e["bcols"]))
            parts.append("%sJOIN %s %s ON %s%s" % ("" if e["type"] == "FK" else "-- inferred relationship\n", _qn(new), al[new], on, ""))
            done.add(new); pend.remove(e); prog = True
        if not prog: break
    return "\n".join(parts) + "\n"


def _qn(t): o, n = t.split(".", 1); return "%s.%s" % (qident(o), qident(n))


def find(graph, tables, cfg, inferred=False, max_paths=None, depth=None, timeout=None):
    p = cfg["params"]
    k = max(1, min(int(max_paths or p["MAX_PATHS"]), 50)); depth = max(1, min(int(depth or p["MAX_DEPTH"]), 30))
    timeout = max(1, min(float(timeout or p["TIMEOUT_SECONDS"]), 120)); deadline = time.time() + timeout
    terms = []
    for t in tables:
        t = t.upper()
        if t not in graph.adj: raise ValueError("table not found in graph: " + t)
        if t not in terms: terms.append(t)
    if len(terms) < 2: raise ValueError("select at least two tables")
    if len(terms) > int(p["MAX_SELECTED_TABLES"]): raise ValueError("too many tables (max %d)" % int(p["MAX_SELECTED_TABLES"]))
    res = {"selected": terms, "approximate": len(terms) > 2, "inferred": bool(inferred), "paths": [], "status": "OK", "groups": []}
    if len(terms) == 2:
        paths, st = graph.k_paths(terms[0], terms[1], cfg, inferred, k, depth, deadline)
        if not paths:
            res["status"] = st if st == "TIMEOUT" else "NO_CONNECTION"
            res["message"] = "No relationship found within %d hops%s." % (depth, "" if inferred else " using foreign keys only - try including inferred relationships")
            return res
        res["status"] = st
        ranked = sorted(((graph.score(es, cfg), nodes, es) for nodes, es in paths), key=lambda x: (x[0]["total"], x[0]["hops"], x[0]["inferred_edges"], [e["id"] for e in x[2]]))
        for i, (sc, nodes, es) in enumerate(ranked):
            res["paths"].append({"rank": i + 1, "score": sc, "tables": nodes, "edges": [_edge_out(e) for e in es], "sql": build_sql(nodes, es)})
    else:                                                       # Steiner-tree approximation: MST over the shortest paths between terminals
        comps = {}
        for t in terms: comps.setdefault(graph.comp.get(t), []).append(t)
        res["groups"] = list(comps.values())
        status, pieces = "OK", []
        for grp in comps.values():
            if len(grp) < 2: continue
            sp = {}
            for i in range(len(grp)):
                for j in range(i + 1, len(grp)):
                    paths, st = graph.k_paths(grp[i], grp[j], cfg, inferred, 1, depth, deadline)
                    if st == "TIMEOUT": status = "TIMEOUT"
                    if paths: sp[(i, j)] = (sum(graph.cost(e, cfg, inferred) for e in paths[0][1]), paths[0])
            inT, tree_edges = {0}, {}
            while len(inT) < len(grp):
                best = None
                for (i, j), (c, pth) in sp.items():
                    if (i in inT) != (j in inT) and (best is None or c < best[0]): best = (c, pth, i, j)
                if not best: break
                inT.add(best[2]); inT.add(best[3])
                for e in best[1][1]: tree_edges[e["id"]] = e
            if len(inT) < len(grp): status = status if status == "TIMEOUT" else "PARTIAL"
            if tree_edges: pieces.append(list(tree_edges.values()))
        if not pieces:
            res["status"] = "TIMEOUT" if status == "TIMEOUT" else "NO_CONNECTION"; res["message"] = "No relationship found between the selected tables."; return res
        res["status"] = status
        if len(comps) > 1 or status == "PARTIAL": res["message"] = "The selected tables are not all connected; showing the connected groups."
        for es in pieces:
            ns = []
            for e in es:
                for t in (e["a"], e["b"]):
                    if t not in ns: ns.append(t)
            sc = graph.score(es, cfg)
            res["paths"].append({"rank": len(res["paths"]) + 1, "score": sc, "tables": ns, "edges": [_edge_out(e) for e in es], "sql": build_sql(ns, es), "approximate": True})
    seen_e, ns = {}, []
    for pth in res["paths"]:
        for e in pth["edges"]: seen_e[e["id"]] = e
        for t in pth["tables"]:
            if t not in ns: ns.append(t)
    res["edges"] = list(seen_e.values())
    res["nodes"], res["root"] = _view_nodes(graph, ns, res["edges"], terms[0], set(terms))
    return res


def _view_nodes(graph, ns, edges, root, selected):
    """Nodes for the table viewer: columns of each table, level = steps from the root (parents negative, children positive)."""
    lvl, st = {root: 0}, [root]
    while st:
        u = st.pop(0)
        for e in edges:
            for a, b, d in ((e["from"], e["to"], -1), (e["to"], e["from"], 1)):
                if a == u and b not in lvl: lvl[b] = lvl[u] + d; st.append(b)
    out = []
    for t in ns:
        cs = graph.cols.get(t, {})
        out.append({"id": t, "schema": t.split(".")[0], "table": t.split(".", 1)[1], "level": lvl.get(t, 0), "row": dict(cs), "cols": list(cs), "selected": t in selected})
    return out, root


def neighbours(graph, table, cfg, inferred=False, depth=1, limit=None):
    """Tables within `depth` relationships of `table`, the cheapest (by the ranking config) first, capped at `limit`."""
    table = table.upper()
    if table not in graph.adj: raise ValueError("table not found in graph: " + table)
    depth = max(1, min(int(depth or 1), 20)); limit = max(1, min(int(limit or cfg["params"].get("MAX_NEIGHBOURS", 30)), 200))
    best, back, fr, hop = {table: 0.0}, {}, [table], {table: 0}
    for _ in range(depth):
        nxt = []
        for u in fr:
            for e in graph.adj.get(u, ()):
                if not inferred and e["type"] != "FK": continue
                v = e["b"] if e["a"] == u else e["a"]
                c = best[u] + graph.cost(e, cfg, inferred)
                if v not in best or c < best[v] - 1e-9:
                    if v not in best: nxt.append(v)
                    best[v] = c; back[v] = (u, e); hop[v] = hop[u] + 1
        fr = nxt
    keep = []                                                   # the limit applies to each step, so a deeper step is never crowded out by the nearer ones
    for h in range(1, depth + 1):
        keep += sorted((t for t in best if hop[t] == h), key=lambda t: (best[t], t))[:limit]
    ks, edges = set(keep) | {table}, {}
    for t in keep:
        while t != table:                                       # the chain back to the table keeps the diagram connected
            u, e = back[t]; edges[e["id"]] = e; ks.add(u); t = u
    ns = [table] + sorted(ks - {table}, key=lambda t: (best.get(t, 0), t))
    for e in graph.edges:                                       # relationships between the shown tables
        if e["a"] in ks and e["b"] in ks and (inferred or e["type"] == "FK"): edges[e["id"]] = e
    nodes, root = _view_nodes(graph, ns, [_edge_out(e) for e in edges.values()], table, {table})
    return {"nodes": nodes, "root": root, "edges": [_edge_out(e) for e in edges.values()], "total": len(best) - 1, "shown": len(keep), "steps": max([hop[t] for t in ks] + [0]), "status": "OK" if len(best) > 1 else "NO_CONNECTION"}


# ---------------------------------------------------------------- cache + search
class GraphCache:
    def __init__(self): self._lock, self._g, self._building = threading.RLock(), {}, {}

    def get(self, key, loader, cfg, refresh=False):
        """Lazy build; a refresh builds aside and swaps atomically, keeping the old graph if it fails."""
        with self._lock:
            g = self._g.get(key)
            if g and not refresh and g.cfg_ver == cfg["meta"]["version"]: return g, None
            lk = self._building.setdefault(key, threading.Lock())
        with lk:
            with self._lock:
                g = self._g.get(key)
                if g and not refresh and g.cfg_ver == cfg["meta"]["version"]: return g, None
            try:
                ng = SchemaGraph(loader(), cfg); ng.cfg_ver = cfg["meta"]["version"]
            except Exception as e:
                if g: return g, "Refresh failed, using previous graph: %s" % e
                raise
            with self._lock: self._g[key] = ng
            return ng, None

    def peek(self, key):
        with self._lock: return self._g.get(key)


def search(graph, q, limit=20):
    q = (q or "").strip().upper().replace("%", "")
    if not q: return []
    sc = []
    for n in graph.nodes:
        t = n.split(".", 1)[1]
        r = 0 if n == q or t == q else 1 if t.startswith(q) or n.startswith(q) else 2 if q in n else None
        if r is not None: sc.append((r, len(t), n))
    return [n for _, _, n in sorted(sc)[:limit]]


CACHE = GraphCache()


# ---------------------------------------------------------------- flask routes
def register(app, get_conn, base_dir):
    """get_conn() -> a new DB connection (local or remote, chosen from the request); base_dir holds the xlsx."""
    from flask import request, jsonify, send_file
    import io

    def key():
        return "%s|%s|%s" % (request.args.get("vm_ip", ""), request.args.get("conn", ""), ident(request.args.get("schema") or (request.get_json(silent=True) or {}).get("schema", "")))

    def graph(refresh=False):
        cfg = load_config(base_dir)
        schema = request.args.get("schema") or (request.get_json(silent=True) or {}).get("schema", "")
        def loader():
            c = get_conn()
            try: return load_oracle_metadata(c, schema)
            finally: c.close()
        return CACHE.get(key(), loader, cfg, refresh), cfg

    def err(e, code=200): return jsonify({"ok": False, "error": str(e)}), code

    @app.route("/api/schema/relationships/find", methods=["POST"])
    def api_schema_rel_find():
        try:
            b = request.get_json(silent=True) or {}
            (g, warn), cfg = graph()
            r = find(g, [str(t) for t in (b.get("tables") or [])], cfg, bool(b.get("include_inferred")), b.get("max_paths"), b.get("max_depth"), b.get("timeout"))
            r.update(ok=True, warning=warn, graph=g.stats)
            return jsonify(r)
        except ValueError as e: return err(e)
        except Exception as e: return err(e)

    @app.route("/api/schema/neighbours", methods=["GET"])
    def api_schema_neighbours():
        try:
            (g, warn), cfg = graph()
            r = neighbours(g, request.args.get("table", ""), cfg, request.args.get("inferred") == "1", request.args.get("depth"), request.args.get("limit"))
            r.update(ok=True, warning=warn, graph=g.stats); return jsonify(r)
        except Exception as e: return err(e)

    @app.route("/api/schema/graph/stats", methods=["GET"])
    def api_schema_graph_stats():
        try:
            (g, warn), _ = graph(); return jsonify({"ok": True, "stats": g.stats, "warning": warn})
        except Exception as e: return err(e)

    @app.route("/api/schema/graph/refresh", methods=["POST"])
    def api_schema_graph_refresh():
        try:
            (g, warn), _ = graph(True); return jsonify({"ok": warn is None, "stats": g.stats, "warning": warn, "error": warn})
        except Exception as e: return err(e)

    @app.route("/api/schema/tables/search", methods=["GET"])
    def api_schema_tables_search():
        try:
            (g, _w), _ = graph(); return jsonify({"ok": True, "tables": search(g, request.args.get("q", ""), min(int(request.args.get("limit") or 20), 50))})
        except Exception as e: return err(e)

    @app.route("/api/schema/ranking/config", methods=["GET", "PUT"])
    def api_schema_rank_cfg():
        try:
            if request.method == "PUT":
                return jsonify({"ok": True, "config": save_config(base_dir, request.get_json(silent=True) or {})})
            return jsonify({"ok": True, "config": load_config(base_dir), "defaults": DEFAULTS})
        except ValueError as e: return err(e)
        except Exception as e: return err(e)

    @app.route("/api/schema/ranking/export", methods=["GET"])
    def api_schema_rank_export():
        load_config(base_dir)
        return send_file(str(cfg_path(base_dir)), as_attachment=True, download_name=CONFIG_NAME)

    @app.route("/api/schema/ranking/import", methods=["POST"])
    def api_schema_rank_import():
        try:
            f = request.files.get("file")
            if not f: raise ValueError("no file uploaded")
            return jsonify({"ok": True, "config": import_config(base_dir, f.read(2 * 1024 * 1024 + 1))})
        except Exception as e: return err(e)
