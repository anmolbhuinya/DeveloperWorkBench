"""Path validation for the Schema Relationship Viewer: checks a discovered relationship path / network against the real Oracle rows.

Deterministic (no AI): every number comes from a read-only SELECT built here from the graph's own edge mappings and conversion strategies.
  * Level 1 - edge validation: child rows with / without a parent (EXISTS, never a raw JOIN count), distinct keys, parent uniqueness, conversions.
  * Level 2 - complete path / network validation: one JOIN over the exact selected edges; distinct source / target rows are counted on the tables'
    primary keys (never on an arbitrary column); join amplification = join rows / distinct matched source rows.
Sampling is applied to the INPUT rows (`WHERE ROWNUM <= :n` on the source table), never to the aggregate. Results are labelled sampled or complete.
Zero matches never remove a graph edge - the result is evidence, not a verdict. Oracle access goes through a connection factory; the tests use a fake.
"""
import re, json, time, math, sqlite3, hashlib, threading, datetime as _dt, uuid
from pathlib import Path
from collections import deque
import schema_inference as inf

# ------------------------------------------------------------------ configuration (PathValidationSettings / PathValidationWeights sheets)
SETTINGS = [   # name, default, kind, description
    ("VALIDATION_ENABLED", True, "bool", "Allow path validation against Oracle data"),
    ("AUTO_VALIDATE", False, "bool", "Validate paths automatically after discovery (default FALSE: the user clicks Validate Path)"),
    ("VALIDATION_MODE", "SAMPLED", "mode", "SAMPLED = bounded input sample, FULL = every row (can be slow)"),
    ("MAX_SAMPLE_ROWS", 10000, "int:100:10000000", "Source / child rows examined in SAMPLED mode (first N rows of the table)"),
    ("MAX_QUERY_SECONDS", 30, "int:1:3600", "Client call timeout for each validation query"),
    ("MAX_CONCURRENT_VALIDATIONS", 2, "int:1:8", "Paths validated at the same time by Validate All Paths"),
    ("MAX_PATHS_TO_VALIDATE", 5, "int:1:50", "Paths validated by one Validate All Paths click"),
    ("CACHE_VALIDATION_RESULTS", True, "bool", "Reuse a stored result instead of querying Oracle again"),
    ("CACHE_EXPIRY_HOURS", 24, "int:1:8760", "A stored result older than this is shown as stale"),
    ("MAX_VALIDATION_SECONDS", 300, "int:5:7200", "Total time allowed for one path (all its queries)"),
    ("STRONG_EVIDENCE_MIN_COVERAGE", 90, "pct", "Source coverage % for STRONG_EVIDENCE"),
    ("MODERATE_EVIDENCE_MIN_COVERAGE", 60, "pct", "Source coverage % for MODERATE_EVIDENCE"),
    ("LIMITED_EVIDENCE_MIN_COVERAGE", 0.000001, "pct", "Source coverage % for LIMITED_EVIDENCE (any match)"),
    ("HIGH_AMPLIFICATION_FACTOR", 100, "num", "Join amplification at which the amplification penalty is full"),
]
WEIGHTS = [    # metric, weight, enabled, description
    ("SOURCE_COVERAGE", 30, True, "Share of eligible source rows that reach the end of the path"),
    ("TARGET_COVERAGE", 20, True, "Share of eligible target rows reached (FULL mode only)"),
    ("EDGE_MATCH_COVERAGE", 30, True, "Average child-row match coverage of the individual edges"),
    ("CONVERSION_FAILURE_PENALTY", 10, True, "Subtracted in proportion to values that failed datatype conversion"),
    ("JOIN_AMPLIFICATION_PENALTY", 5, True, "Subtracted in proportion to join row multiplication"),
    ("PARENT_UNIQUENESS", 5, True, "Share of edges whose parent key is unique"),
]
POSITIVE = ("SOURCE_COVERAGE", "TARGET_COVERAGE", "EDGE_MATCH_COVERAGE", "PARENT_UNIQUENESS")
STATES = ("NOT_VALIDATED", "VALIDATING", "VALIDATED", "NO_MATCHING_RECORDS", "PARTIALLY_VALIDATED", "INCONCLUSIVE", "FAILED", "TIMED_OUT")
EVIDENCE = ("STRONG_EVIDENCE", "MODERATE_EVIDENCE", "LIMITED_EVIDENCE", "NO_MATCHING_RECORDS", "INCONCLUSIVE")


def default_settings(): return {k: d for k, d, _t, _x in SETTINGS}
def default_weights(): return [{"metric": m, "weight": w, "enabled": e, "description": d} for m, w, e, d in WEIGHTS]


def _b(v): return v if isinstance(v, bool) else str(v).strip().upper() in ("TRUE", "1", "YES", "Y")


def clean_settings(s):
    """Validate every value; unknown names are refused. -> dict"""
    out = default_settings(); kinds = {k: t for k, _d, t, _x in SETTINGS}
    for k, v in (s or {}).items():
        k = str(k).strip().upper()
        if k not in kinds: raise ValueError("unknown path validation setting: %s" % k)
        t = kinds[k]
        try:
            if t == "bool": out[k] = _b(v)
            elif t == "mode":
                v = str(v).strip().upper()
                if v not in ("FULL", "SAMPLED"): raise ValueError
                out[k] = v
            elif t.startswith("int"):
                _, lo, hi = t.split(":"); f = float(v)
                if f != int(f) or not int(lo) <= f <= int(hi): raise ValueError
                out[k] = int(f)
            elif t == "pct":
                f = float(v)
                if not 0 <= f <= 100: raise ValueError
                out[k] = f
            else:
                f = float(v)
                if not 1 <= f <= 1e9: raise ValueError
                out[k] = f
        except (ValueError, TypeError):
            raise ValueError("%s has an invalid value: %r" % (k, str(v)[:30]))
    if not out["LIMITED_EVIDENCE_MIN_COVERAGE"] <= out["MODERATE_EVIDENCE_MIN_COVERAGE"] <= out["STRONG_EVIDENCE_MIN_COVERAGE"]:
        raise ValueError("evidence thresholds must satisfy LIMITED <= MODERATE <= STRONG")
    return out


def clean_weights(rows):
    names = {m for m, _w, _e, _d in WEIGHTS}; got = {}
    for r in rows or []:
        m = str(r.get("metric", "")).strip().upper()
        if m not in names: raise ValueError("unknown validation metric: %s" % m)
        try: w = float(r.get("weight", 0))
        except (ValueError, TypeError): raise ValueError("weight of %s must be a number" % m)
        if not 0 <= w <= 1000: raise ValueError("weight of %s out of range (0-1000)" % m)
        got[m] = {"metric": m, "weight": int(w) if w == int(w) else w, "enabled": _b(r.get("enabled", True)), "description": str(r.get("description", ""))[:200]}
    return [got.get(m) or {"metric": m, "weight": w, "enabled": e, "description": d} for m, w, e, d in WEIGHTS]


# ------------------------------------------------------------------ identifiers / SQL pieces (metadata-derived names only)
_IDENT = re.compile(r"^[A-Za-z][A-Za-z0-9_$#]{0,127}$")


def q(n):
    n = (n or "").strip()
    if not _IDENT.match(n): raise ValueError("invalid identifier: %r" % n[:40])
    return '"%s"' % n.upper()


def qt(t): o, n = t.split(".", 1); return "%s.%s" % (q(o), q(n))


class Unsupported(Exception):
    """The selected edges cannot be turned into one unambiguous JOIN."""


def conv_of(e, i, side):
    c = ((e.get("info") or {}).get("conv") or [])
    c = c[i] if i < len(c) else None
    return c if c and c.get("side") == side else None


def edge_expr(e, i, side, col, ver):
    """One side of one column pair of edge e (a = child, b = parent) with exactly the stored conversion (SQL_OBSERVED: the template seen in the SQL)."""
    ot = (e.get("info") or {}).get("obs_tpl")
    if ot: return ot[side][i].replace("{}", col)
    c = conv_of(e, i, side)
    return inf.render_conv(c["strategy"], col, ver) if c else col


# ------------------------------------------------------------------ identity / fingerprints
def edge_spec(e):
    info = e.get("info") or {}
    return {"child": e["a"], "parent": e["b"], "ccols": list(e["acols"]), "pcols": list(e["bcols"]), "type": e["type"],
            "conv": [(c["strategy"], c["side"]) if c else None for c in (info.get("conv") or [])], "obs": info.get("obs_tpl")}


def path_fingerprint(edges, schema=""):
    """Stable id of the exact mappings (tables, columns, conversions, edge sources): changing any of them gives a new id, so old results cannot be reused."""
    specs = sorted(json.dumps(edge_spec(e), sort_keys=True) for e in edges)
    return hashlib.sha1((schema.upper() + "|" + "|".join(specs)).encode()).hexdigest()[:16].upper()


def meta_signature(meta, tables):
    """Hash of the column datatypes and keys of the involved tables - changes when the schema metadata relevant to the path changes."""
    d = {t: {"cols": sorted((c, str(v)) for c, v in (meta.cols.get(t) or {}).items()), "keys": sorted((list(k), ty) for k, ty in (meta.keys.get(t) or []))} for t in sorted(tables)}
    return hashlib.sha1(json.dumps(d, sort_keys=True).encode()).hexdigest()[:16]


def row_identity(meta, t):
    """Columns that identify one row of t: the primary key, else the smallest unique key with NOT NULL columns; None = no reliable identity."""
    ks = [(k, ty) for k, ty in (meta.keys.get(t) or [])]
    for want in ("P", "U"):
        for k, ty in sorted((x for x in ks if x[1] == want), key=lambda x: len(x[0])):
            if want == "P" or all(not (meta.colinfo.get(t, {}).get(c) or {}).get("nullable", True) for c in k): return list(k)
    return None


# ------------------------------------------------------------------ join plan (path or network)
class Plan:
    def __init__(self): self.root = None; self.order = []; self.alias = {}; self.tree = []; self.extra = []; self.terminals = []; self.notes = []; self.inconclusive = []; self.cyclic = False


def build_plan(edges, tables=None):
    """Spanning join structure over the EXACT selected edges, rooted at the first table. Extra edges of a cycle are kept as additional WHERE constraints;
    parallel edges between one table pair (alternative mappings, not constraints), disconnected edges and unsupported mappings -> reasons for INCONCLUSIVE."""
    if not edges: raise Unsupported("the path has no relationship edges")
    pl = Plan(); pl.root = tables[0] if tables else edges[0]["a"]
    nodes = {n for e in edges for n in (e["a"], e["b"])}
    if pl.root not in nodes: raise Unsupported("the first table is not part of the selected edges")
    for e in edges:
        if not e["acols"] or len(e["acols"]) != len(e["bcols"]): raise Unsupported("edge %s has incomplete column mappings" % e.get("id"))
        if e["a"] == e["b"]: raise Unsupported("self-referencing relationships are not supported in a path")
    pair = {}
    for e in edges: pair.setdefault(frozenset((e["a"], e["b"])), []).append(e)
    for k, v in pair.items():
        if len(v) > 1: pl.inconclusive.append("ambiguous join structure: %d different mappings between %s and %s are alternatives, not a single join" % (len(v), *sorted(t.split(".")[-1] for t in k)))
    seen, pend, order = {pl.root}, list(edges), [pl.root]
    while pend:
        prog = False
        for e in list(pend):
            a, b = e["a"], e["b"]
            if a in seen and b in seen:
                pl.extra.append(e)
                if frozenset((a, b)) not in {frozenset((x["a"], x["b"])) for x in pl.tree}: pl.cyclic = True
                pend.remove(e); prog = True; continue
            if a in seen or b in seen:
                new = b if a in seen else a; seen.add(new); order.append(new); pl.tree.append(e); pend.remove(e); prog = True
        if not prog: break
    if pend: raise Unsupported("the selected edges are not one connected structure; joining them would create a Cartesian product")
    if pl.cyclic: pl.notes.append("The selected network contains a cycle; the extra relationship(s) are applied as additional join constraints.")
    pl.order = order; pl.alias = {t: "T%d" % (i + 1) for i, t in enumerate(order)}
    deg = {t: 0 for t in order}
    for e in pl.tree: deg[e["a"]] += 1; deg[e["b"]] += 1
    pl.terminals = [pl.root] + [t for t in order[1:] if deg[t] == 1]
    for e in edges:
        if (e.get("info") or {}).get("conversion_ambiguous"): pl.inconclusive.append("conversion semantics are ambiguous for %s -> %s (the other conversion direction is also possible) - confirm the relationship with an explicit strategy, then validate again" % (e["b"].split(".")[-1], e["a"].split(".")[-1]))
    return pl


def _nn(alias, e_cols): return " AND ".join("%s.%s IS NOT NULL" % (alias, q(c)) for c in e_cols)


def on_cond(e, al, ver):
    """pe = ce, all column pairs, with the stored conversions (a = child alias side, b = parent alias side)."""
    parts = []
    for i, (x, y) in enumerate(zip(e["acols"], e["bcols"])):
        parts.append("%s = %s" % (edge_expr(e, i, "parent", "%s.%s" % (al[e["b"]], q(y)), ver), edge_expr(e, i, "child", "%s.%s" % (al[e["a"]], q(x)), ver)))
    return " AND ".join(parts)


def join_clause(pl, ver, sampled, n_bind=":n"):
    """FROM ... JOIN ... [WHERE extra edges]. In sampled mode only the SOURCE (root) is restricted, in its input rows (ROWNUM)."""
    t0 = pl.root
    src = "(SELECT * FROM %s WHERE ROWNUM <= %s)" % (qt(t0), n_bind) if sampled else qt(t0)
    parts, done = ["FROM %s %s" % (src, pl.alias[t0])], {t0}
    for e in pl.tree:
        new = e["b"] if e["a"] in done else e["a"]
        parts.append("JOIN %s %s ON %s" % (qt(new), pl.alias[new], on_cond(e, pl.alias, ver))); done.add(new)
    sql = "\n".join(parts)
    if pl.extra: sql += "\nWHERE " + " AND ".join("(%s)" % on_cond(e, pl.alias, ver) for e in pl.extra)
    return sql


# ------------------------------------------------------------------ executor (read-only, cancellable, bounded)
class Cancelled(Exception): pass
class TimedOut(Exception): pass


class Runner:
    """Runs the validation SELECTs on one connection: read-only transaction, per-call timeout, total deadline, cancellation."""
    def __init__(self, conn, settings, cancel=None):
        self.conn, self.s, self.cancel = conn, settings, cancel or threading.Event()
        self.deadline = time.time() + settings["MAX_VALIDATION_SECONDS"]; self.sql = []; self.queries = 0; self.cur = None
        self.ver = inf.oracle_version(conn)
        cur = conn.cursor()
        for stmt in ("SET TRANSACTION READ ONLY", "ALTER SESSION SET NLS_NUMERIC_CHARACTERS = '.,'"):   # server-side read-only guarantee; session-only NLS
            try: cur.execute(stmt)
            except Exception: pass
        cur.close()

    def run(self, sql, binds=None):
        if self.cancel.is_set(): raise Cancelled()
        left = self.deadline - time.time()
        if left <= 0: raise TimedOut("total validation time (%ss) used up" % self.s["MAX_VALIDATION_SECONDS"])
        s = sql.lstrip()
        if not s.upper().startswith(("SELECT", "WITH")): raise ValueError("only SELECT statements may run")        # defence in depth: never anything but a query
        try: self.conn.call_timeout = int(max(1, min(self.s["MAX_QUERY_SECONDS"], left)) * 1000)
        except Exception: pass
        self.cur = self.conn.cursor(); self.sql.append(sql); self.queries += 1
        try:
            self.cur.execute(sql, binds or {})
            return self.cur.fetchone()
        except Exception as e:
            if self.cancel.is_set(): raise Cancelled()
            m = str(e)
            if "DPY-4024" in m or "ORA-01013" in m or "timeout" in m.lower(): raise TimedOut("a query exceeded %ss" % self.s["MAX_QUERY_SECONDS"])
            raise
        finally:
            try: self.cur.close()
            except Exception: pass
            self.cur = None

    def abort(self):
        try: self.conn.cancel()
        except Exception: pass


def _pct(a, b): return round(100.0 * a / b, 2) if b else None


# ------------------------------------------------------------------ level 1: edge validation
def validate_edge(run, meta, e, sampled, n):
    """Child rows of edge e (a = child, b = parent): coverage by EXISTS, distinct keys, parent uniqueness, conversions, cardinality."""
    ver, child, parent, cc, pc = run.ver, e["a"], e["b"], e["acols"], e["bcols"]
    k = range(len(cc)); bind = {"n": n} if sampled else {}
    out = {"edge_id": e.get("id"), "child": child, "parent": parent, "ccols": list(cc), "pcols": list(pc), "type": e["type"], "sampled": sampled, "sample_rows": n if sampled else None,
           "conversion": [("%s(%s)" % (c["strategy"], c["side"])) if c else "DIRECT" for c in [conv_of(e, i, "child") or conv_of(e, i, "parent") for i in k]]}
    base = "SELECT %s FROM %s%s" % (", ".join("%s AS C%d" % (q(cc[i]), i) for i in k), qt(child), " WHERE ROWNUM <= :n" if sampled else "")
    nn = "SELECT * FROM (%s) WHERE %s" % (base, " AND ".join("C%d IS NOT NULL" % i for i in k))
    cond = " AND ".join("%s = %s" % (edge_expr(e, i, "parent", "p.%s" % q(pc[i]), ver), edge_expr(e, i, "child", "c.C%d" % i, ver)) for i in k)
    ex = "EXISTS (SELECT 1 FROM %s p WHERE %s)" % (qt(parent), cond); cols = ", ".join("C%d" % i for i in k)
    r = run.run("SELECT COUNT(*), SUM(CASE WHEN %s THEN 1 ELSE 0 END) FROM (%s)" % (" AND ".join("C%d IS NOT NULL" % i for i in k), base), bind)
    rows, nonnull = r[0], int(r[1] or 0); out.update(rows_examined=rows, null_child_rows=rows - nonnull, non_null_child_rows=nonnull)
    if not nonnull:
        out.update(matching_child_rows=0, unmatched_child_rows=0, match_coverage=None, distinct_child_values=0, distinct_matching_values=0, join_rows=0, max_children_per_key=0, note="no child rows with a non-null join value in the rows examined")
    else:
        out["matching_child_rows"] = int(run.run("SELECT COUNT(*) FROM (%s) c WHERE %s" % (nn, ex), bind)[0])
        out["unmatched_child_rows"] = nonnull - out["matching_child_rows"]; out["match_coverage"] = _pct(out["matching_child_rows"], nonnull)
        out["distinct_child_values"] = int(run.run("SELECT COUNT(*) FROM (SELECT DISTINCT %s FROM (%s))" % (cols, nn), bind)[0])
        out["distinct_matching_values"] = int(run.run("SELECT COUNT(*) FROM (SELECT DISTINCT %s FROM (%s) c WHERE %s)" % (cols, nn, ex), bind)[0])
        out["join_rows"] = int(run.run("SELECT COUNT(*) FROM (%s) c JOIN %s p ON %s" % (nn, qt(parent), cond), bind)[0])        # raw join rows, ONLY to expose duplicate parent matches
        out["max_children_per_key"] = int(run.run("SELECT NVL(MAX(x), 0) FROM (SELECT COUNT(*) x FROM (%s) GROUP BY %s)" % (nn, cols), bind)[0] or 0)
    # conversions: how many values of a converted column could not be converted
    chk = fail = 0; diag = {}
    for i in k:
        c = conv_of(e, i, "child") or conv_of(e, i, "parent")
        if not c: continue
        side = c["side"]; raw = q(cc[i]) if side == "child" else q(pc[i]); tbl = child if side == "child" else parent
        sub = "SELECT %s AS V FROM %s%s" % (raw, qt(tbl), " WHERE ROWNUM <= :n" if sampled else "")
        a, b = run.run("SELECT COUNT(V), COUNT(%s) FROM (%s)" % (inf.render_conv(c["strategy"], "V", ver), sub), bind); chk += int(a); fail += int(a) - int(b)
        if c["strategy"] == "SAFE_TO_NUMBER":            # character values compared as numbers: the cases whose meaning silently changes
            d = run.run("SELECT COUNT(CASE WHEN REGEXP_LIKE(V, '^\\s*[+-]?0[0-9]') THEN 1 END), COUNT(CASE WHEN V <> TRIM(V) THEN 1 END), COUNT(CASE WHEN TRIM(V) LIKE '-%%' THEN 1 END), "
                        "COUNT(CASE WHEN INSTR(V, '.') > 0 THEN 1 END) FROM (%s)" % sub, bind)
            diag = {"leading_zero_values": int(d[0]), "whitespace_values": int(d[1]), "negative_values": int(d[2]), "decimal_values": int(d[3])}
    out.update(conversion_checked=chk, conversion_failed=fail, conversion_failure_pct=_pct(fail, chk), conversion_diagnostics=diag)
    declared = inf.is_key(meta, parent, pc)
    dup = out.get("join_rows", 0) > out.get("matching_child_rows", 0)
    out["parent_unique_declared"] = bool(declared)
    out["parent_unique_observed"] = None if not nonnull else (not dup)               # observed on the parents the child rows matched
    out["parent_unique"] = bool(declared) or out["parent_unique_observed"] is True
    mc = out.get("max_children_per_key", 0)
    out["observed_cardinality"] = "UNKNOWN" if not nonnull else ("ONE_TO_ONE" if out["parent_unique"] and mc <= 1 else "ONE_TO_MANY" if out["parent_unique"] else "MANY_TO_MANY" if mc > 1 else "MANY_TO_ONE")
    out["declared_cardinality"] = (e.get("info") or {}).get("cardinality", "UNKNOWN"); out["cardinality_basis"] = (e.get("info") or {}).get("cardinality_basis", "UNKNOWN")
    return out


# ------------------------------------------------------------------ level 2: complete path / network
def validate_plan(run, meta, pl, sampled, n):
    ver, bind = run.ver, ({"n": n} if sampled else {})
    frm = join_clause(pl, ver, sampled)
    res = {"sampled": sampled, "sample_rows": n if sampled else None, "terminals": [], "join_sql": "SELECT COUNT(*)\n" + frm, "tables": pl.order}
    res["join_rows"] = int(run.run("SELECT COUNT(*)\n" + frm, bind)[0])
    src_cols = sorted({c for e in pl.tree + pl.extra for c in (e["acols"] if e["a"] == pl.root else e["bcols"] if e["b"] == pl.root else [])})
    for t in pl.terminals:
        al, ident = pl.alias[t], row_identity(meta, t)
        cols = sorted({c for e in pl.tree + pl.extra for c in (e["acols"] if e["a"] == t else e["bcols"] if e["b"] == t else [])})
        d = {"table": t, "role": "SOURCE" if t == pl.root else "TARGET", "identity": ident, "join_columns": cols}
        if ident is None: d.update(distinct_matched=None, note="no primary key or NOT NULL unique key: distinct rows cannot be counted reliably")
        else: d["distinct_matched"] = int(run.run("SELECT COUNT(*) FROM (SELECT DISTINCT %s %s)" % (", ".join("%s.%s" % (al, q(c)) for c in ident), frm), bind)[0])
        nnc = " AND ".join("%s IS NOT NULL" % q(c) for c in cols) or "1 = 1"
        if t == pl.root:                                       # eligible = examined source rows with a non-null join value (the sample when sampled)
            d["eligible"] = int(run.run("SELECT COUNT(*) FROM (SELECT * FROM %s%s) WHERE %s" % (qt(t), " WHERE ROWNUM <= :n" if sampled else "", nnc), bind)[0]); d["eligible_basis"] = "SAMPLE" if sampled else "TABLE"
        elif not sampled:
            d["eligible"] = int(run.run("SELECT COUNT(*) FROM %s WHERE %s" % (qt(t), nnc))[0]); d["eligible_basis"] = "TABLE"
        else:
            d["eligible"] = None; d["note"] = (d.get("note", "") + " Target coverage needs FULL mode: the sample bounds the source rows only.").strip()
        d["coverage"] = _pct(d["distinct_matched"], d["eligible"]) if d.get("distinct_matched") is not None and d.get("eligible") is not None else None
        res["terminals"].append(d)
    s = next(x for x in res["terminals"] if x["role"] == "SOURCE")
    res["distinct_matched_source"], res["eligible_source"], res["source_coverage"] = s.get("distinct_matched"), s.get("eligible"), s.get("coverage")
    res["amplification"] = round(res["join_rows"] / s["distinct_matched"], 4) if s.get("distinct_matched") else None
    tg = [x for x in res["terminals"] if x["role"] == "TARGET"]
    res["target_coverage"] = tg[-1].get("coverage") if len(tg) == 1 else None
    res["tables_with_matches"] = sum(1 for x in res["terminals"] if x.get("distinct_matched"))
    return res


# ------------------------------------------------------------------ evaluation: state, evidence, score (pure; recomputed when settings / weights change)
def evaluate(result, settings, weights):
    """-> {state, evidence, score, score_parts, reasons}. Execution status (result['execution']) is kept apart from the evidence strength."""
    ex = result.get("execution", "COMPLETED"); reasons = list(result.get("inconclusive") or []); edges, path = result.get("edges") or [], result.get("path")
    if ex == "CANCELLED": return {"state": "NOT_VALIDATED", "evidence": "INCONCLUSIVE", "score": None, "score_parts": {}, "reasons": ["cancelled"]}
    if ex in ("FAILED", "TIMED_OUT"):
        part = bool(edges)
        return {"state": "PARTIALLY_VALIDATED" if part else ex, "evidence": "INCONCLUSIVE", "score": None, "score_parts": {}, "reasons": reasons + [result.get("error", ex)]}
    cov = path.get("source_coverage") if path else None; jr = path.get("join_rows") if path else None
    elig = path.get("eligible_source") if path else None
    if reasons: ev = "INCONCLUSIVE"
    elif path is None: ev = "INCONCLUSIVE"; reasons.append("complete path validation was not possible")
    elif not elig: ev = "INCONCLUSIVE"; reasons.append("no eligible source rows (empty table or all join values NULL)")
    elif not jr: ev = "NO_MATCHING_RECORDS"
    elif cov is None: ev = "INCONCLUSIVE"; reasons.append("source coverage unavailable (no reliable row identity)")
    elif cov >= settings["STRONG_EVIDENCE_MIN_COVERAGE"]: ev = "STRONG_EVIDENCE"
    elif cov >= settings["MODERATE_EVIDENCE_MIN_COVERAGE"]: ev = "MODERATE_EVIDENCE"
    elif cov >= settings["LIMITED_EVIDENCE_MIN_COVERAGE"]: ev = "LIMITED_EVIDENCE"
    else: ev = "NO_MATCHING_RECORDS"
    state = {"INCONCLUSIVE": "INCONCLUSIVE", "NO_MATCHING_RECORDS": "NO_MATCHING_RECORDS"}.get(ev, "VALIDATED")
    sc, parts = score(result, settings, weights)
    return {"state": state, "evidence": ev, "score": sc, "score_parts": parts, "reasons": reasons}


def score(result, settings, weights):
    """Validation score 0-100 from the stored metrics and the configured weights. Metrics that are unavailable leave the denominator (no silent zero).
    It is a weighted evidence indicator, not a probability, and never touches the discovery score."""
    w = {r["metric"]: r["weight"] for r in weights if r.get("enabled")}; path, edges = result.get("path") or {}, result.get("edges") or []
    avail = lambda xs: [x for x in xs if x is not None]
    val = {"SOURCE_COVERAGE": path.get("source_coverage"), "TARGET_COVERAGE": path.get("target_coverage"),
           "EDGE_MATCH_COVERAGE": (sum(avail([x.get("match_coverage") for x in edges])) / len(avail([x.get("match_coverage") for x in edges]))) if avail([x.get("match_coverage") for x in edges]) else None,
           "PARENT_UNIQUENESS": (100.0 * sum(1 for x in edges if x.get("parent_unique")) / len(edges)) if edges else None}
    pos, parts, den = 0.0, {}, 0.0
    for m in POSITIVE:
        if m in w and val[m] is not None: pos += w[m] * val[m] / 100.0; den += w[m]; parts[m] = round(w[m] * val[m] / 100.0, 3)
    pen = 0.0
    if "CONVERSION_FAILURE_PENALTY" in w:
        ch = sum(x.get("conversion_checked", 0) for x in edges); fl = sum(x.get("conversion_failed", 0) for x in edges)
        if ch: pen += w["CONVERSION_FAILURE_PENALTY"] * fl / ch; parts["CONVERSION_FAILURE_PENALTY"] = -round(w["CONVERSION_FAILURE_PENALTY"] * fl / ch, 3)
    if "JOIN_AMPLIFICATION_PENALTY" in w and path.get("amplification"):
        f = min(1.0, math.log10(max(path["amplification"], 1.0)) / max(math.log10(settings["HIGH_AMPLIFICATION_FACTOR"]), 1e-9))
        pen += w["JOIN_AMPLIFICATION_PENALTY"] * f; parts["JOIN_AMPLIFICATION_PENALTY"] = -round(w["JOIN_AMPLIFICATION_PENALTY"] * f, 3)
    if den <= 0: return None, parts
    return round(max(0.0, min(100.0, 100.0 * (pos - pen) / den)), 1), parts


def validate_path(conn_factory, graph, edges, tables, settings, weights, cancel=None, schema=""):
    """Run both validation levels for the exact `edges`. Never raises for a data problem: the outcome (COMPLETED / FAILED / TIMED_OUT / CANCELLED) is in the result."""
    t0 = time.time(); sampled = settings["VALIDATION_MODE"] == "SAMPLED"; n = settings["MAX_SAMPLE_ROWS"]
    res = {"path_id": path_fingerprint(edges, schema), "tables": list(tables), "edge_ids": [e.get("id") for e in edges], "mode": settings["VALIDATION_MODE"], "sample_rows": n if sampled else None,
           "sampling_method": "FIRST_N_ROWS_OF_SOURCE (WHERE ROWNUM <= N on the source table; deterministic, so alternative paths from one source are comparable)" if sampled else "NONE (all rows)",
           "execution": "COMPLETED", "edges": [], "path": None, "inconclusive": [], "validated_at": _dt.datetime.now().isoformat(timespec="seconds"),
           "meta_sig": meta_signature(graph.meta, {t for e in edges for t in (e["a"], e["b"])}), "settings_sig": settings_signature(settings), "schema": schema}
    runner = None
    try:
        try: pl = build_plan(edges, tables)
        except Unsupported as u: res.update(execution="COMPLETED", inconclusive=[str(u)]); return _finish(res, settings, weights, t0)
        res["inconclusive"] = list(pl.inconclusive); res["notes"] = list(pl.notes); res["cyclic"] = pl.cyclic
        conn = conn_factory()
        try:
            runner = Runner(conn, settings, cancel); done = threading.Event()
            def watch():                                                   # cancellation also breaks the statement that is running now, so Oracle stops working on it
                while not done.is_set():
                    if runner.cancel.wait(0.2): runner.abort(); return
            threading.Thread(target=watch, daemon=True).start()
            for e in edges: res["edges"].append(validate_edge(runner, graph.meta, e, sampled, n))
            res["path"] = validate_plan(runner, graph.meta, pl, sampled, n)
            res["queries"] = runner.queries
        finally:
            try: done.set()
            except NameError: pass
            try: conn.close()
            except Exception: pass
    except Cancelled: res["execution"] = "CANCELLED"
    except TimedOut as e: res.update(execution="TIMED_OUT", error=str(e))
    except Exception as e:
        m = str(e); m = re.sub(r"(?i)(password|pwd)\s*[=:]\s*\S+", r"\1=***", m)[:300]
        res.update(execution="FAILED", error=("Insufficient privileges: " + m) if ("ORA-00942" in m or "ORA-01031" in m) else m)
    return _finish(res, settings, weights, t0)


def _finish(res, settings, weights, t0):
    res["duration_seconds"] = round(time.time() - t0, 3); res.update(evaluate(res, settings, weights)); return res


def settings_signature(s):
    return hashlib.sha1(json.dumps({k: s[k] for k in ("VALIDATION_MODE", "MAX_SAMPLE_ROWS")}, sort_keys=True).encode()).hexdigest()[:12]


# ------------------------------------------------------------------ persistence (aggregated statistics only - no row values)
class Store:
    def __init__(self, path):
        self.path = str(path); Path(self.path).parent.mkdir(parents=True, exist_ok=True); self.lock = threading.RLock()
        with self._c() as c:
            c.execute("CREATE TABLE IF NOT EXISTS validation (path_id TEXT PRIMARY KEY, schema TEXT, mode TEXT, settings_sig TEXT, meta_sig TEXT, validated_at TEXT, state TEXT, evidence TEXT, score REAL, edge_ids TEXT, result TEXT)")

    def _c(self):
        c = sqlite3.connect(self.path, timeout=15); c.execute("PRAGMA journal_mode=WAL"); return _Ctx(c)

    def put(self, r):
        with self.lock, self._c() as c:
            c.execute("INSERT OR REPLACE INTO validation VALUES (?,?,?,?,?,?,?,?,?,?,?)", (r["path_id"], r.get("schema", ""), r["mode"], r["settings_sig"], r["meta_sig"], r["validated_at"], r["state"], r["evidence"], r.get("score"), json.dumps(r["edge_ids"]), json.dumps(r)))

    def get(self, pid):
        with self.lock, self._c() as c:
            row = c.execute("SELECT result FROM validation WHERE path_id=?", (pid,)).fetchone()
        return json.loads(row[0]) if row else None

    def clear(self):
        with self.lock, self._c() as c: c.execute("DELETE FROM validation")


class _Ctx:
    def __init__(self, c): self.c = c
    def __enter__(self): return self.c
    def __exit__(self, *a):
        try: self.c.commit() if a[0] is None else self.c.rollback()
        finally: self.c.close()


def staleness(r, settings, cur_meta_sig, now=None):
    """Reasons a stored result must not be presented as current evidence (empty = current)."""
    out = []
    try:
        age = ((now or _dt.datetime.now()) - _dt.datetime.fromisoformat(r["validated_at"])).total_seconds() / 3600
        if age > settings["CACHE_EXPIRY_HOURS"]: out.append("older than %s hour(s)" % settings["CACHE_EXPIRY_HOURS"])
    except Exception: out.append("validation time unknown")
    if r.get("settings_sig") != settings_signature(settings): out.append("validation mode / sample size changed")
    if cur_meta_sig is not None and r.get("meta_sig") != cur_meta_sig: out.append("schema metadata changed")
    return out


def present(r, settings, weights, cur_meta_sig):
    """A stored result as the UI shows it: scores / evidence recomputed from the stored metrics with the CURRENT weights and thresholds (no Oracle query)."""
    r = dict(r); r.update(evaluate(r, settings, weights)); r["stale"] = staleness(r, settings, cur_meta_sig); return r


# ------------------------------------------------------------------ background validation jobs (bounded concurrency, progress, cancellation)
class Jobs:
    def __init__(self): self.lock = threading.RLock(); self.jobs = {}; self.inflight = {}; self.running = 0; self.gate = threading.Condition(self.lock); self.limit = 2

    def start(self, items, worker, concurrency, name="validate"):
        """items: [(path_id, args)], worker(path_id, args, cancel) -> result dict. Paths already being validated are not started twice."""
        with self.lock:
            self.limit = max(1, concurrency)                                              # one limit across all jobs: never more than this many paths query Oracle at once
            job = {"id": uuid.uuid4().hex[:12], "status": "RUNNING", "started": time.time(), "cancel": threading.Event(), "items": {}, "order": [], "skipped": []}
            q_ = deque()
            for pid, args in items:
                if pid in self.inflight: job["skipped"].append({"path_id": pid, "reason": "already being validated", "job": self.inflight[pid]}); continue
                self.inflight[pid] = job["id"]; job["items"][pid] = {"path_id": pid, "state": "VALIDATING", "queued": True}; job["order"].append(pid); q_.append((pid, args))
            self.jobs[job["id"]] = job
            for old in sorted(self.jobs, key=lambda i: self.jobs[i]["started"])[:-20]: self.jobs.pop(old, None)
            if not q_: job["status"] = "DONE"; return job["id"]
        def run():
            while True:
                with self.lock:
                    while self.running >= self.limit and q_ and not job["cancel"].is_set(): self.gate.wait(0.5)
                    if job["cancel"].is_set() or not q_: return
                    pid, args = q_.popleft(); job["items"][pid]["queued"] = False; self.running += 1
                try: r = worker(pid, args, job["cancel"])
                except Exception as e: r = {"path_id": pid, "state": "FAILED", "execution": "FAILED", "evidence": "INCONCLUSIVE", "error": str(e)[:300]}
                with self.lock: job["items"][pid] = r; self.inflight.pop(pid, None); self.running -= 1; self.gate.notify_all()
        def supervise(ts):
            for t in ts: t.join()
            with self.lock:
                for pid in list(job["items"]):                                              # paths never started because of the cancellation
                    if job["items"][pid].get("queued"): job["items"][pid] = {"path_id": pid, "state": "NOT_VALIDATED", "execution": "CANCELLED", "evidence": "INCONCLUSIVE"}; self.inflight.pop(pid, None)
                job["status"] = "CANCELLED" if job["cancel"].is_set() else "DONE"; job["finished"] = time.time()
        ts = [threading.Thread(target=run, name="path-validation", daemon=True) for _ in range(max(1, min(concurrency, len(q_))))]
        for t in ts: t.start()
        threading.Thread(target=supervise, args=(ts,), daemon=True).start()
        return job["id"]

    def get(self, jid):
        with self.lock:
            j = self.jobs.get(jid)
            if not j: return None
            its = [j["items"][p] for p in j["order"]]; done = [i for i in its if not i.get("queued") and i.get("state") != "VALIDATING"]
            by = {}
            for i in done: by[i["state"]] = by.get(i["state"], 0) + 1
            return {"job": jid, "status": j["status"], "total": len(its), "done": len(done), "results": its, "skipped": j["skipped"], "summary": by,
                    "seconds": round((j.get("finished") or time.time()) - j["started"], 1)}

    def cancel(self, jid):
        with self.lock:
            j = self.jobs.get(jid)
            if j: j["cancel"].set()
            return bool(j)
