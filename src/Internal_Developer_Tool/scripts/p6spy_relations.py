"""P6Spy SQL relationship discovery for the Schema Relationship Viewer.

P6Spy log (CustomLineFormat)  ->  incremental reader  ->  SQL fingerprints  ->  SQLGlot (Oracle) JOIN extraction
  ->  SQLite evidence (the source of truth, independent of the log files)  ->  validation against the Oracle metadata
  ->  SQL_OBSERVED edges merged into the schema graph (schema_graph.SchemaGraph.set_observed).

Deterministic only: no AI / LLM inference, the extracted SQL is never executed, parameter values are never stored.
"""
import re, os, json, time, hashlib, sqlite3, threading, fnmatch, datetime as _dt
from contextlib import contextmanager
from pathlib import Path

MAX_LINE = 1 << 20                  # a record longer than this is skipped (counted as a failure)
MAX_PARSE_LEN = 200000              # longer statements are not parsed
BATCH_RECORDS = 5000                # records per SQLite transaction (checkpoint advances with each one)
BATCH_BYTES = 16 << 20
FP_BYTES = 4096                     # head of the file used as its identity (survives a rename / `docker cp`, changes on replacement)
CATEGORIES = {"statement", "batch"}
DML = re.compile(r"^\s*(?:/\*.*?\*/\s*)*(SELECT|WITH|INSERT|UPDATE|DELETE|MERGE)\b", re.I | re.S)
ALLOWED_FUNCS = {"TO_CHAR", "TO_NUMBER", "TRIM", "LTRIM", "RTRIM", "UPPER", "LOWER", "CAST", "TO_DATE", "TRUNC", "NVL", "COALESCE", "SUBSTR", "SUBSTRING"}
_LITERAL_OK = re.compile(r"^[A-Za-z0-9 .,:/_\-]{0,40}$")
_TS = re.compile(r"^\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(?:\.\d+)?$")
_STR = re.compile(r"'(?:[^']|'')*'")
_NUM = re.compile(r"(?<![\w.$#\"])\d+(?:\.\d+)?(?![\w$#\"])")
DEFAULT_SETTINGS = {"auto": False, "log_dir": "", "pattern": "spy.log", "interval": 60, "include": True}


class Busy(Exception): pass


class ParseError(Exception): pass


# ---------------------------------------------------------------- settings
def clean_settings(s):
    """Validate the P6Spy section of the ranking configuration (stored in the Excel sheet P6SpyIngestion)."""
    s = dict(DEFAULT_SETTINGS, **(s or {}))
    out = {"auto": _truthy(s["auto"]), "include": _truthy(s["include"])}
    try: out["interval"] = int(float(s["interval"]))
    except Exception: raise ValueError("Scan interval must be a number of seconds")
    if not 5 <= out["interval"] <= 86400: raise ValueError("Scan interval must be between 5 and 86400 seconds")
    pat = str(s.get("pattern") or "").strip()
    if not pat or re.search(r"[\\/]|\.\.", pat) or len(pat) > 100: raise ValueError("Log pattern must be a file name or a wildcard such as spy.log* (no folders)")
    out["pattern"] = pat
    d = str(s.get("log_dir") or "").strip()
    if len(d) > 500 or "\x00" in d: raise ValueError("Invalid log directory")
    out["log_dir"] = d
    return out


def _truthy(v): return v if isinstance(v, bool) else str(v).strip().upper() in ("TRUE", "1", "YES", "Y", "ON")


def log_sources(settings, default_dir, allowed_roots=()):
    """-> (directory, [files], warning). A custom directory must lie under one of allowed_roots; only plain files matching the pattern are used."""
    s = clean_settings(settings)
    d = Path(s["log_dir"]) if s["log_dir"] else Path(default_dir)
    try: d = d.resolve()
    except OSError as e: return d, [], "Cannot resolve the log directory: %s" % e
    if s["log_dir"] and allowed_roots:
        roots = []
        for r in allowed_roots:
            try: roots.append(Path(r).resolve())
            except OSError: pass
        if not any(d == r or r in d.parents for r in roots): raise ValueError("The log directory must be inside the DWB projects folder")
    if not d.is_dir(): return d, [], "Log directory not found: %s" % d
    files = []
    for f in d.iterdir():
        try:
            if f.is_file() and not f.is_symlink() and fnmatch.fnmatch(f.name, s["pattern"]) and f.resolve().parent == d: files.append(f)
        except OSError: continue
    files.sort(key=lambda f: (f.stat().st_mtime, f.name))
    return d, files, (None if files else "No log file matching '%s' in %s" % (s["pattern"], d))


# ---------------------------------------------------------------- record parsing
def shape(s, nulls=False):
    """Structure of a statement with every literal / bind / IN list removed (used to pair the two SQL fields and as the fingerprint text)."""
    s = _NUM.sub("?", _STR.sub("?", s or ""))
    if nulls: s = re.sub(r"\bNULL\b", "?", s, flags=re.I)
    s = re.sub(r"\(\s*\?(?:\s*,\s*\?)+\s*\)", "(?)", s)
    s = re.sub(r"\s+", " ", s).strip()
    return "".join(p if i % 2 else p.upper() for i, p in enumerate(re.split(r'("[^"]*")', s)))


def fingerprint(sql): return hashlib.sha1(shape(sql).encode("utf-8", "replace")).hexdigest()


def parse_record(line):
    """One P6Spy line: time@@ms@@category@@connection@@effectiveSql@@sql. The two SQL fields may themselves contain '@@', so the split is
    chosen where both halves have the same structure. -> dict; ValueError when the record cannot be read unambiguously."""
    p = line.split("@@", 4)
    if len(p) < 5: raise ValueError("fewer than 5 fields")
    ts, ms, cat, conn, rest = p
    ts = ts.strip()
    if not _TS.match(ts): raise ValueError("bad timestamp")
    try: ms = int(float(ms.strip() or 0))
    except ValueError: raise ValueError("bad execution time")
    cat = cat.strip().lower()
    if not re.match(r"^[a-z]{3,20}$", cat): raise ValueError("bad category")
    idx = [m.start() for m in re.finditer("@@", rest)]
    eff, prep = rest, ""
    if idx:
        pick = next((i for i in idx if shape(rest[:i], True) == shape(rest[i + 2:], True)), None)
        if pick is None and len(idx) == 1: pick = idx[0]
        if pick is None: raise ValueError("ambiguous '@@' inside the SQL")
        eff, prep = rest[:pick], rest[pick + 2:]
    sql = eff.strip() or prep.strip()
    if not sql: raise ValueError("empty SQL")
    return {"ts": ts.replace("T", " "), "ms": ms, "cat": cat, "conn": conn.strip(), "sql": sql}


# ---------------------------------------------------------------- SQLGlot extraction
def _glot():
    try:
        import sqlglot
        from sqlglot import exp
        return sqlglot, exp
    except ImportError:
        raise RuntimeError("SQLGlot is not installed (pip install sqlglot)")


def _tkey(t):
    db = t.args.get("db")
    return ("%s.%s" % (db.name.upper(), t.name.upper())) if db is not None and db.name else t.name.upper()


def extract(sql):
    """JOIN relationships of one statement. -> (relationships, diagnostics). Raises ParseError when the statement cannot be parsed.
    A relationship: {ltab, lcols, rtab, rcols, ltpl, rtpl, join_types}; ltab < rtab (not the FK direction); *tpl = per column conversion template ('{}' = none)."""
    sqlglot, exp = _glot()
    if len(sql) > MAX_PARSE_LEN: raise ParseError("statement too long")
    try: tree = sqlglot.parse_one(sql, read="oracle")
    except Exception:
        try: tree = sqlglot.parse_one(re.sub(r"(?<![\w:]):\w+", "NULL", sql), read="oracle")             # Oracle named binds (:1, :name)
        except Exception as e: raise ParseError(str(e).splitlines()[0][:160])
    if tree is None: raise ParseError("empty statement")
    diags, found = [], {}
    ctes = {c.alias.upper() for c in tree.find_all(exp.CTE) if c.alias}

    def sources(nodes, env, own):
        for n, jt in nodes:
            if isinstance(n, exp.Table):
                al = (n.alias or n.name).upper()
                env[al] = None if (n.name.upper() in ctes and not n.args.get("db")) else _tkey(n)
            elif n is not None and getattr(n, "alias", None): env[n.alias.upper()] = None
            else: continue
            own[al if isinstance(n, exp.Table) else n.alias.upper()] = jt

    def side(e, env):
        cols = list(e.find_all(exp.Column))
        if len(cols) != 1: return None
        for n in e.walk():
            if isinstance(n, (exp.Select, exp.Subquery)): return None
            if isinstance(n, exp.Func) and n.sql_name().upper() not in ALLOWED_FUNCS: diags.append("unsupported function " + n.sql_name()); return None
            if isinstance(n, exp.Literal) and not (n.is_string and _LITERAL_OK.match(n.this or "")) and not n.is_int:
                diags.append("literal inside a join expression"); return None
        col = cols[0]
        al = col.table.upper() if col.table else ""
        if not al: diags.append("unqualified column " + col.name); return None
        if al not in env: diags.append("unknown alias " + al); return None
        if env[al] is None: diags.append("column of a derived table / CTE (%s)" % al); return None
        t = e.copy()
        if t is e or isinstance(t, exp.Column): tpl = "{}"
        else:
            list(t.find_all(exp.Column))[0].replace(exp.Var(this="__C__"))
            tpl = t.sql(dialect="oracle").replace("__C__", "{}")
        return {"tab": env[al], "col": col.name.upper(), "tpl": tpl, "alias": al, "outer_mark": bool(col.args.get("join_mark"))}

    def conj(e):
        if e is None: return
        if isinstance(e, exp.Paren): yield from conj(e.this); return
        if isinstance(e, exp.And): yield from conj(e.this); yield from conj(e.expression); return
        yield e

    def visit(sel, outer):
        env, own = dict(outer), {}
        frm = sel.args.get("from_") or sel.args.get("from")
        nodes = [(frm.this, "IMPLICIT")] if frm is not None else []
        joins = sel.args.get("joins") or []
        for j in joins:
            side_ = (j.side or "").upper(); kind = (j.kind or "").upper()
            nodes.append((j.this, (side_ + " " + kind).strip() or ("INNER" if j.args.get("on") is not None else "IMPLICIT")))
        sources(nodes, env, own)
        preds = []
        for j in joins:
            jt = (j.side or "").upper() or ("INNER" if j.args.get("on") is not None else "IMPLICIT")
            preds += [(p, jt) for p in conj(j.args.get("on"))]
        w = sel.args.get("where")
        if w is not None: preds += [(p, "IMPLICIT") for p in conj(w.this)]
        for p, jt in preds:
            if not isinstance(p, exp.EQ): continue
            a, b = side(p.this, env), side(p.expression, env)
            if not a or not b: continue
            if a["tab"] == b["tab"]: diags.append("self join / same table on both sides"); continue
            if a["tab"] > b["tab"]: a, b = b, a
            corr = (a["alias"] not in own) or (b["alias"] not in own)
            kind = "OUTER" if (a["outer_mark"] or b["outer_mark"]) else ("CORRELATED" if corr else jt)
            g = found.setdefault((a["tab"], b["tab"]), {"cols": set(), "jt": set()})
            g["cols"].add((a["col"], b["col"], a["tpl"], b["tpl"])); g["jt"].add(kind)
        for child in (n for n in sel.walk() if isinstance(n, exp.Select) and n is not sel and n.parent_select is sel):
            visit(child, env)

    roots = [n for n in tree.find_all(exp.Select) if n.parent_select is None]
    if isinstance(tree, (exp.Update, exp.Delete, exp.Merge)):
        env = {}
        tgt = tree.this if isinstance(tree.this, exp.Table) else None
        using = tree.args.get("using")
        nodes = [(tgt, "IMPLICIT")] + ([(using, "INNER")] if isinstance(using, exp.Table) else [])
        sources([x for x in nodes if x[0] is not None], env, {})
        if isinstance(tree, exp.Merge):
            for p in conj(tree.args.get("on")):
                if isinstance(p, exp.EQ):
                    a, b = side(p.this, env), side(p.expression, env)
                    if a and b and a["tab"] != b["tab"]:
                        if a["tab"] > b["tab"]: a, b = b, a
                        g = found.setdefault((a["tab"], b["tab"]), {"cols": set(), "jt": set()}); g["cols"].add((a["col"], b["col"], a["tpl"], b["tpl"])); g["jt"].add("MERGE")
        wh = tree.args.get("where")
        for p in conj(wh.this if wh is not None else None):
            if isinstance(p, exp.EQ):
                a, b = side(p.this, env), side(p.expression, env)
                if a and b and a["tab"] != b["tab"]:
                    if a["tab"] > b["tab"]: a, b = b, a
                    g = found.setdefault((a["tab"], b["tab"]), {"cols": set(), "jt": set()}); g["cols"].add((a["col"], b["col"], a["tpl"], b["tpl"])); g["jt"].add("IMPLICIT")
        for r in roots: visit(r, env)
    else:
        for r in roots: visit(r, {})
    rels = []
    for (lt, rt), g in sorted(found.items()):
        cols = sorted(g["cols"])
        rels.append({"ltab": lt, "rtab": rt, "lcols": [c[0] for c in cols], "rcols": [c[1] for c in cols], "ltpl": [c[2] for c in cols], "rtpl": [c[3] for c in cols], "join_types": sorted(g["jt"])})
    return rels, sorted(set(diags))


def rel_key(r): return hashlib.sha1(json.dumps([r["ltab"], r["lcols"], r["rtab"], r["rcols"], r["ltpl"], r["rtpl"]], separators=(",", ":")).encode()).hexdigest()


# ---------------------------------------------------------------- SQLite evidence store
SCHEMA = """
CREATE TABLE IF NOT EXISTS sql_fingerprint(fp TEXT PRIMARY KEY, norm_sql TEXT, first_seen TEXT, last_seen TEXT, exec_count INTEGER NOT NULL DEFAULT 0, total_ms REAL NOT NULL DEFAULT 0, parse_ok INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS relationship(rel_key TEXT PRIMARY KEY, ltab TEXT NOT NULL, lcols TEXT NOT NULL, rtab TEXT NOT NULL, rcols TEXT NOT NULL, ltpl TEXT NOT NULL, rtpl TEXT NOT NULL,
  join_types TEXT NOT NULL DEFAULT '[]', first_seen TEXT, last_seen TEXT, exec_count INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS rel_evidence(rel_key TEXT NOT NULL REFERENCES relationship(rel_key) ON DELETE CASCADE, fp TEXT NOT NULL REFERENCES sql_fingerprint(fp) ON DELETE CASCADE,
  exec_count INTEGER NOT NULL DEFAULT 0, first_seen TEXT, last_seen TEXT, PRIMARY KEY(rel_key, fp));
CREATE INDEX IF NOT EXISTS ix_evidence_fp ON rel_evidence(fp);
CREATE TABLE IF NOT EXISTS checkpoint(source TEXT PRIMARY KEY, path TEXT, fp_hash TEXT, fp_len INTEGER NOT NULL DEFAULT 0, offset INTEGER NOT NULL DEFAULT 0,
  last_scan TEXT, last_ok TEXT, status TEXT, last_error TEXT);
CREATE TABLE IF NOT EXISTS parse_failure(kind TEXT NOT NULL, reason TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0, last_seen TEXT, PRIMARY KEY(kind, reason));
CREATE TABLE IF NOT EXISTS totals(k TEXT PRIMARY KEY, v INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


class Store:
    def __init__(self, path):
        self.path = Path(path); self.path.parent.mkdir(parents=True, exist_ok=True)
        c = self.connect()
        try: c.executescript(SCHEMA)
        finally: c.close()

    def connect(self):
        c = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA foreign_keys=ON"); c.execute("PRAGMA synchronous=NORMAL")
        return c

    @contextmanager
    def tx(self):
        c = self.connect()
        try:
            c.execute("BEGIN IMMEDIATE")
            yield c
            c.execute("COMMIT")
        except BaseException:
            try: c.execute("ROLLBACK")
            except Exception: pass
            raise
        finally: c.close()

    def get(self, k, default=None):
        c = self.connect()
        try:
            r = c.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone(); return r[0] if r else default
        finally: c.close()

    def put(self, k, v):
        with self.tx() as c: c.execute("INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))

    def rev(self): return int(self.get("rev", 0) or 0)

    @staticmethod
    def bump(c): c.execute("INSERT INTO meta(k,v) VALUES('rev','1') ON CONFLICT(k) DO UPDATE SET v=CAST(v AS INTEGER)+1")

    def relationships(self):
        c = self.connect()
        try:
            return [dict(r) for r in c.execute("SELECT r.*, (SELECT COUNT(*) FROM rel_evidence e WHERE e.rel_key=r.rel_key) AS patterns FROM relationship r ORDER BY r.exec_count DESC, r.rel_key")]
        finally: c.close()

    def totals(self):
        c = self.connect()
        try:
            t = {r["k"]: r["v"] for r in c.execute("SELECT k,v FROM totals")}
            t["patterns"] = c.execute("SELECT COUNT(*) FROM sql_fingerprint").fetchone()[0]
            t["relationships"] = c.execute("SELECT COUNT(*) FROM relationship").fetchone()[0]
            t["failures"] = c.execute("SELECT COALESCE(SUM(n),0) FROM parse_failure WHERE kind IN ('record','parse')").fetchone()[0]
            t["diagnostics"] = c.execute("SELECT COALESCE(SUM(n),0) FROM parse_failure WHERE kind='diagnostic'").fetchone()[0]
            t["offset"] = c.execute("SELECT COALESCE(SUM(offset),0) FROM checkpoint").fetchone()[0]
            cps = [dict(r) for r in c.execute("SELECT * FROM checkpoint ORDER BY source")]
            t["checkpoints"] = cps
            t["last_ok"] = max([x["last_ok"] for x in cps if x["last_ok"]] or [None]) if cps else None
            t["failure_samples"] = [dict(r) for r in c.execute("SELECT kind,reason,n,last_seen FROM parse_failure ORDER BY n DESC LIMIT 10")]
            return t
        finally: c.close()

    def clear(self, hold_auto=False):
        """Delete every piece of SQL evidence, the fingerprints, statistics and checkpoints (one transaction)."""
        with self.tx() as c:
            for t in ("rel_evidence", "relationship", "sql_fingerprint", "parse_failure", "totals", "checkpoint"): c.execute("DELETE FROM " + t)
            c.execute("INSERT INTO meta(k,v) VALUES('hold_auto',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", ("1" if hold_auto else "0",))
            self.bump(c)


# ---------------------------------------------------------------- incremental ingestion
def _head_hash(path, n):
    if n <= 0: return ""
    with open(path, "rb") as f: return hashlib.sha1(f.read(n)).hexdigest()


def _now(): return _dt.datetime.now().isoformat(timespec="seconds")


def ingest(store, files, progress=None, cancel=None, parse=extract):
    """Process the unprocessed, complete records of the given log files. Each batch commits the evidence and the checkpoint in ONE transaction,
    so an interrupted scan never leaves a checkpoint ahead of the evidence and a retry never duplicates anything. -> result dict"""
    t0 = time.time(); progress = progress if progress is not None else {}
    res = {"files": [], "bytes": 0, "statements": 0, "skipped": 0, "new_patterns": 0, "relationships_new": 0, "relationships_updated": 0, "parse_failures": 0, "diagnostics": 0,
           "warnings": [], "cancelled": False}
    known = {}                                                                  # fp -> [rel_key] (parsed before, this process)
    new_keys, upd_keys = set(), set()
    for path in files:
        if cancel is not None and cancel.is_set(): res["cancelled"] = True; break
        path = Path(path); src = path.name
        try: size = path.stat().st_size
        except OSError as e: res["warnings"].append("%s: %s" % (src, e)); continue
        c = store.connect()
        try:
            cp = c.execute("SELECT * FROM checkpoint WHERE source=?", (src,)).fetchone()
            cp = dict(cp) if cp else None
            if cp is None:                                                      # a renamed (rotated) file keeps its content: find it by its head hash
                for o in c.execute("SELECT * FROM checkpoint WHERE fp_len>0 AND fp_len<=? AND source<>?", (size, src)).fetchall():
                    if o["offset"] <= size and _head_hash(path, o["fp_len"]) == o["fp_hash"]:
                        cp = dict(o); cp["source"] = src
                        with store.tx() as c2:
                            c2.execute("DELETE FROM checkpoint WHERE source=?", (o["source"],))
                        break
        finally: c.close()
        offset = cp["offset"] if cp else 0
        if cp and offset > size: res["warnings"].append("%s was truncated - read again from the start" % src); offset = 0
        elif cp and cp["fp_len"] and _head_hash(path, cp["fp_len"]) != cp["fp_hash"]: res["warnings"].append("%s was replaced - read again from the start" % src); offset = 0
        fres = {"file": src, "size": size, "start": offset, "end": offset}
        acc, norm, rels_of, nfail = {}, {}, {}, []
        recs = nbytes = 0
        status, err = "OK", None

        def flush(end_offset, final=False):
            nonlocal acc, norm, rels_of, nfail, recs, nbytes
            if not acc and not nfail and res_batch["bytes"] == 0 and res_batch["skipped"] == 0 and end_offset == fres["end"]: return
            # 1. parse each unseen pattern once (CPU work outside of the write transaction)
            c = store.connect()
            try:
                for fp in acc:
                    if fp in known: continue
                    row = c.execute("SELECT parse_ok FROM sql_fingerprint WHERE fp=?", (fp,)).fetchone()
                    if row is not None: known[fp] = [r[0] for r in c.execute("SELECT rel_key FROM rel_evidence WHERE fp=?", (fp,))]; rels_of[fp] = None; continue
                    sql = acc[fp][4]
                    rels, ok = [], 1
                    if "=" in sql and DML.match(sql):
                        try:
                            rels, dg = parse(sql)
                            for d in dg: nfail.append(("diagnostic", d))
                        except ParseError as e: ok = 0; nfail.append(("parse", str(e)[:160]))
                    rels_of[fp] = (rels, ok)
            finally: c.close()
            # 2. one transaction: evidence + checkpoint
            now = _now()
            with store.tx() as c:
                for fp, (n, first, last, ms, _sql) in acc.items():
                    pr = rels_of.get(fp)
                    if pr is not None:
                        c.execute("INSERT INTO sql_fingerprint(fp,norm_sql,first_seen,last_seen,exec_count,total_ms,parse_ok) VALUES(?,?,?,?,?,?,?) ON CONFLICT(fp) DO NOTHING",
                                  (fp, norm[fp], first, last, 0, 0, pr[1]))
                        res["new_patterns"] += 1
                    c.execute("UPDATE sql_fingerprint SET exec_count=exec_count+?, total_ms=total_ms+?, first_seen=MIN(first_seen,?), last_seen=MAX(last_seen,?) WHERE fp=?", (n, ms, first, last, fp))
                    keys = known.get(fp, [])
                    if pr is not None:
                        keys = []
                        for r in pr[0]:
                            k = rel_key(r); keys.append(k)
                            c.execute("INSERT INTO relationship(rel_key,ltab,lcols,rtab,rcols,ltpl,rtpl,join_types,first_seen,last_seen,exec_count) VALUES(?,?,?,?,?,?,?,?,?,?,0) ON CONFLICT(rel_key) DO NOTHING",
                                      (k, r["ltab"], json.dumps(r["lcols"]), r["rtab"], json.dumps(r["rcols"]), json.dumps(r["ltpl"]), json.dumps(r["rtpl"]), json.dumps(r["join_types"]), first, last))
                            jt = json.loads(c.execute("SELECT join_types FROM relationship WHERE rel_key=?", (k,)).fetchone()[0])
                            c.execute("UPDATE relationship SET join_types=? WHERE rel_key=?", (json.dumps(sorted(set(jt) | set(r["join_types"]))), k))
                            c.execute("INSERT INTO rel_evidence(rel_key,fp,exec_count,first_seen,last_seen) VALUES(?,?,0,?,?) ON CONFLICT(rel_key,fp) DO NOTHING", (k, fp, first, last))
                        known[fp] = keys
                    for k in keys:
                        existed = c.execute("SELECT exec_count FROM relationship WHERE rel_key=?", (k,)).fetchone()[0] > 0 or k in upd_keys
                        (upd_keys if existed and k not in new_keys else new_keys).add(k)
                        c.execute("UPDATE relationship SET exec_count=exec_count+?, first_seen=MIN(first_seen,?), last_seen=MAX(last_seen,?) WHERE rel_key=?", (n, first, last, k))
                        c.execute("UPDATE rel_evidence SET exec_count=exec_count+?, first_seen=MIN(first_seen,?), last_seen=MAX(last_seen,?) WHERE rel_key=? AND fp=?", (n, first, last, k, fp))
                for kind, reason in nfail:
                    c.execute("INSERT INTO parse_failure(kind,reason,n,last_seen) VALUES(?,?,1,?) ON CONFLICT(kind,reason) DO UPDATE SET n=n+1, last_seen=excluded.last_seen", (kind, reason, now))
                for k, v in (("statements", res_batch["statements"]), ("bytes", res_batch["bytes"]), ("skipped", res_batch["skipped"])):
                    c.execute("INSERT INTO totals(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=v+excluded.v", (k, v))
                hl = min(end_offset, FP_BYTES)
                c.execute("INSERT INTO checkpoint(source,path,fp_hash,fp_len,offset,last_scan,last_ok,status,last_error) VALUES(?,?,?,?,?,?,?,?,NULL) "
                          "ON CONFLICT(source) DO UPDATE SET path=excluded.path, fp_hash=excluded.fp_hash, fp_len=excluded.fp_len, offset=excluded.offset, last_scan=excluded.last_scan, last_ok=excluded.last_ok, status=excluded.status, last_error=NULL",
                          (src, str(path), _head_hash(path, hl), hl, end_offset, now, now, "OK"))
                if acc: Store.bump(c)
            res["parse_failures"] += sum(1 for k, _ in nfail if k in ("record", "parse")); res["diagnostics"] += sum(1 for k, _ in nfail if k == "diagnostic")
            fres["end"] = end_offset
            acc, norm, rels_of, nfail = {}, {}, {}, []
            res_batch.update(statements=0, bytes=0, skipped=0)

        res_batch = {"statements": 0, "bytes": 0, "skipped": 0}
        try:
            with open(path, "rb") as f:
                f.seek(offset); pos = offset; last_commit_pos = offset
                while True:
                    if cancel is not None and cancel.is_set(): res["cancelled"] = True; break
                    start = pos
                    raw = f.readline(MAX_LINE)
                    if not raw: break
                    if not raw.endswith(b"\n"):
                        if len(raw) < MAX_LINE: break                                   # incomplete final record: left for the next scan
                        while True:                                                     # oversized record: skip it
                            more = f.readline(MAX_LINE)
                            if not more: raw = None; break
                            if more.endswith(b"\n"): break
                        if raw is None: break
                        pos = f.tell(); nfail.append(("record", "record longer than %d bytes" % MAX_LINE)); res_batch["bytes"] += pos - start; continue
                    pos += len(raw); res_batch["bytes"] += len(raw); recs += 1
                    line = raw.decode("utf-8", "replace").rstrip("\r\n")
                    if not line.strip(): continue
                    try: r = parse_record(line)
                    except ValueError as e: nfail.append(("record", str(e))); continue
                    if r["cat"] not in CATEGORIES: res_batch["skipped"] += 1; continue
                    fp = fingerprint(r["sql"])
                    a = acc.get(fp)
                    if a is None: acc[fp] = [1, r["ts"], r["ts"], r["ms"], r["sql"]]; norm[fp] = shape(r["sql"])[:4000]
                    else: a[0] += 1; a[1] = min(a[1], r["ts"]); a[2] = max(a[2], r["ts"]); a[3] += r["ms"]
                    res_batch["statements"] += 1; res["statements"] += 1
                    if res_batch["statements"] % 1000 == 0: progress.update(bytes_done=res["bytes"] + res_batch["bytes"], statements=res["statements"])
                    if recs >= BATCH_RECORDS or pos - last_commit_pos >= BATCH_BYTES:
                        res["bytes"] += res_batch["bytes"]; res["skipped"] += res_batch["skipped"]
                        flush(pos); recs = 0; last_commit_pos = pos
                        progress.update(bytes_done=res["bytes"], statements=res["statements"])
                if not res["cancelled"]:
                    res["bytes"] += res_batch["bytes"]; res["skipped"] += res_batch["skipped"]
                    flush(pos, final=True)
                else: res["bytes"] += 0
        except (OSError, sqlite3.Error) as e:
            status, err = "ERROR", "%s: %s" % (type(e).__name__, e)
            res["warnings"].append("%s: %s" % (src, err))
            try:
                with store.tx() as c: c.execute("INSERT INTO checkpoint(source,path,fp_hash,fp_len,offset,last_scan,status,last_error) VALUES(?,?,'',0,0,?,?,?) ON CONFLICT(source) DO UPDATE SET last_scan=excluded.last_scan, status=excluded.status, last_error=excluded.last_error",
                                         (src, str(path), _now(), status, err[:300]))
            except Exception: pass
        fres["status"] = status; res["files"].append(fres)
    res["relationships_new"], res["relationships_updated"] = len(new_keys), len(upd_keys)
    res["duration_ms"] = round((time.time() - t0) * 1000)
    return res


# ---------------------------------------------------------------- validation against the Oracle metadata
def _table(meta, schema, name):
    full = name if "." in name else "%s.%s" % (schema, name)
    return full if full in meta.tables else None


def build_specs(meta, schema, rows, fk_maps=None):
    """Resolve the stored relationships against the metadata. -> (specs usable as graph edges, counts). Table / column names are compared
    case-insensitively; nothing is guessed: an unknown table or column leaves the relationship unresolved (kept in SQLite, not in the graph)."""
    import schema_inference as inf
    fk_maps = fk_maps or {}
    counts = {"validated": 0, "unresolved_table": 0, "unresolved_column": 0, "attached_to_existing": 0}
    merged = {}
    colmap = {}
    for r in rows:
        lt, rt = _table(meta, schema, r["ltab"]), _table(meta, schema, r["rtab"])
        if not lt or not rt: counts["unresolved_table"] += 1; continue
        lc, rc = json.loads(r["lcols"]), json.loads(r["rcols"])
        ok = True
        for t, cs in ((lt, lc), (rt, rc)):
            cm = colmap.get(t) or colmap.setdefault(t, {c.upper(): c for c in meta.cols.get(t, {})})
            if not all(c in cm for c in cs): ok = False
        if not ok: counts["unresolved_column"] += 1; continue
        lc = [{c.upper(): c for c in meta.cols[lt]}[c] for c in lc]; rc = [{c.upper(): c for c in meta.cols[rt]}[c] for c in rc]
        ltpl, rtpl = json.loads(r["ltpl"]), json.loads(r["rtpl"])
        iskey = lambda t, cs: any(set(k) == set(cs) for k, _ in meta.keys.get(t, []))
        lk, rk = iskey(lt, lc), iskey(rt, rc)
        amb = False
        if rk and not lk: child, parent, cc, pc, ct, pt = lt, rt, lc, rc, ltpl, rtpl
        elif lk and not rk: child, parent, cc, pc, ct, pt = rt, lt, rc, lc, rtpl, ltpl
        else: amb = True; child, parent, cc, pc, ct, pt = lt, rt, lc, rc, ltpl, rtpl            # both / neither side is a key: direction unknown, kept deterministic
        k = (child, parent, tuple(cc), tuple(pc), tuple(ct), tuple(pt))
        m = merged.get(k)
        if m is None:
            merged[k] = m = {"child": child, "parent": parent, "ccols": cc, "pcols": pc, "ctpl": ct, "ptpl": pt, "keys": [], "exec": 0, "patterns": 0, "first": r["first_seen"],
                             "last": r["last_seen"], "join_types": set(), "ambiguous_direction": amb}
        m["keys"].append(r["rel_key"]); m["exec"] += r["exec_count"]; m["patterns"] += r["patterns"]
        m["first"] = min(x for x in (m["first"], r["first_seen"]) if x) if (m["first"] or r["first_seen"]) else None
        m["last"] = max(x for x in (m["last"], r["last_seen"]) if x) if (m["last"] or r["last_seen"]) else None
        m["join_types"].update(json.loads(r["join_types"]))
    specs = []
    for k, m in sorted(merged.items(), key=lambda kv: kv[1]["keys"][0]):
        counts["validated"] += 1
        plain = all(t == "{}" for t in m["ctpl"] + m["ptpl"])
        m["rel_id"] = "SQL:" + m["keys"][0][:16]
        m["join_types"] = sorted(m["join_types"])
        m["cardinality"], m["cardinality_basis"] = inf.cardinality(meta, m["parent"], m["pcols"], m["child"], m["ccols"])
        m["attach_to"] = fk_maps.get((m["child"], m["parent"], tuple(m["ccols"]), tuple(m["pcols"]))) if plain else None
        if m["attach_to"] is not None: counts["attached_to_existing"] += 1
        specs.append(m)
    return specs, counts


# ---------------------------------------------------------------- scopes: state, locks, background monitoring
class Scope:
    """One App + DB schema: its SQLite evidence store, scan state and (optional) monitoring thread."""
    def __init__(self, store_path):
        self.store = Store(store_path); self.path = Path(store_path)
        self.mutex = threading.Lock(); self.cancel = threading.Event(); self.stop = threading.Event(); self.worker = None
        self.state = {"status": "IDLE", "phase": "", "message": "", "started": None, "finished": None, "result": None, "progress": {}, "mode": None}
        self.sync = None


_SCOPES, _SCOPES_LOCK = {}, threading.Lock()


def scope_for(store_path):
    k = str(Path(store_path))
    with _SCOPES_LOCK:
        s = _SCOPES.get(k)
        if s is None: s = _SCOPES[k] = Scope(store_path)
        return s


def _filelock(path, timeout):
    import filelock
    return filelock.FileLock(str(path), timeout=timeout)


def run_scan(scope, files, mode, after=None, warn=None):
    """Synchronous scan of `files` (used by the background thread and the tests). Raises Busy when another scan (this or another process) is running."""
    if not scope.mutex.acquire(blocking=False): raise Busy("A scan is already running")
    xl = None
    try:
        xl = _filelock(str(scope.path) + ".scan.lock", 0)
        try: xl.acquire()
        except Exception: raise Busy("A scan is already running (another process)")
        st = scope.state
        st.update(status="RUNNING", phase="Reading P6Spy log", message="", started=_now(), finished=None, progress={"bytes_done": 0, "statements": 0}, mode=mode)
        if callable(files):
            try: files, w = files()
            except Exception as e: files, w = [], "Preparing the scan failed: %s" % e
            warn = warn or w
        if mode == "manual": scope.store.put("hold_auto", "0")
        scope.cancel.clear()
        try:
            res = ingest(scope.store, files, st["progress"], scope.cancel)
            if warn: res["warnings"].insert(0, warn)
            if after is not None:
                st["phase"] = "Synchronizing the schema graph"
                try: res["sync"] = after()
                except Exception as e: res["warnings"].append("Graph synchronization failed (evidence is saved and loads with the next graph build): %s" % e)
            st.update(status="CANCELLED" if res["cancelled"] else ("ERROR" if any(f.get("status") == "ERROR" for f in res["files"]) else "IDLE"), phase="", result=res, finished=_now(),
                      message="; ".join(res["warnings"][:3]))
            return res
        except Exception as e:
            st.update(status="ERROR", phase="", message="%s: %s" % (type(e).__name__, e), finished=_now())
            raise
    finally:
        if xl is not None:
            try: xl.release()
            except Exception: pass
        scope.mutex.release()


def start_scan(scope, files, mode, after=None, warn=None):
    if scope.mutex.locked(): raise Busy("A scan is already running")
    scope.state.update(status="RUNNING", phase="Starting", message="", started=_now(), finished=None, mode=mode)           # visible to the very next status poll
    def go():
        try: run_scan(scope, files, mode, after, warn)
        except Busy as e: scope.state.update(status="IDLE", phase="", message=str(e))
        except Exception: pass
    t = threading.Thread(target=go, name="p6spy-scan", daemon=True); t.start()
    return t


def clear_evidence(scope, auto_enabled, after=None, wait=60):
    """Stop / wait for an active scan, then delete the evidence in one transaction. With automatic monitoring on, the monitor is put on hold
    (until the next manual Scan Now) so the still-existing log is not re-imported immediately."""
    scope.cancel.set()
    if not scope.mutex.acquire(timeout=wait): scope.cancel.clear(); raise Busy("A scan is still running - try again in a moment")
    xl = None
    try:
        xl = _filelock(str(scope.path) + ".scan.lock", wait)
        xl.acquire()
        scope.store.clear(hold_auto=auto_enabled)
        scope.state.update(status="IDLE", phase="", result=None, progress={}, message="SQL evidence cleared")
        out = after() if after is not None else None
        return out
    finally:
        scope.cancel.clear()
        if xl is not None:
            try: xl.release()
            except Exception: pass
        scope.mutex.release()


def ensure_monitor(scope, get_settings, files_fn, after_fn):
    """Start the monitoring thread of this scope once (a no-op when it is already running). Only one process per machine runs the scans (file lock)."""
    if scope.worker is not None and scope.worker.is_alive(): return False
    scope.stop.clear()
    def loop():
        lk = _filelock(str(scope.path) + ".monitor.lock", 0)
        try:
            while not scope.stop.is_set():
                try: s = get_settings()
                except Exception: s = None
                if not s or not s.get("auto"): break
                if not lk.is_locked:
                    try: lk.acquire()
                    except Exception: lk = _filelock(str(scope.path) + ".monitor.lock", 0)
                if lk.is_locked and scope.store.get("hold_auto", "0") != "1":
                    try:
                        files, warn = files_fn()
                        if files: run_scan(scope, files, "auto", after_fn, warn)
                    except Busy: pass
                    except Exception: pass
                scope.stop.wait(max(5, int(s.get("interval", 60))))
        finally:
            try:
                if lk.is_locked: lk.release()
            except Exception: pass
    scope.worker = threading.Thread(target=loop, name="p6spy-monitor", daemon=True); scope.worker.start()
    return True


def stop_monitor(scope):
    scope.stop.set()
    if scope.mutex.locked() and scope.state.get("mode") == "auto": scope.cancel.set()
    w = scope.worker
    if w is not None and w.is_alive() and w is not threading.current_thread(): w.join(timeout=3)
    scope.worker = None


def monitor_running(scope): return scope.worker is not None and scope.worker.is_alive() and not scope.stop.is_set()
