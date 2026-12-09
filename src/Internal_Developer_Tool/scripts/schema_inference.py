"""Deterministic relationship inference between Oracle tables that have no (or differently named) foreign keys.

No AI / LLM: every decision comes from configurable, explainable rules. Stages (each a plain function, testable alone):
  1 normalize_column      2 key analysis (key_sets / is_key)     3 type_compat
  4 generate_candidates + score_candidate (inverted index, evidence breakdown)
  5 validate_data (optional, bounded, read-only)               6 cardinality
Stage 7 (adding the edges to the graph) lives in schema_graph.SchemaGraph.
The inputs are duck-typed: `meta` has tables, cols {t:{col:datatype}}, colinfo {t:{col:{...}}}, keys {t:[(cols tuple, 'P'|'U')]}.
"""
import re

RULE_TYPES = ("PREFIX", "ABBREVIATION", "TOKEN_REPLACEMENT")
DEFAULT_RULES = [
    {"id": 1, "type": "PREFIX", "pattern": "HCC_", "replacement": "", "priority": 10, "enabled": True, "description": "Technical prefix"},
    {"id": 2, "type": "ABBREVIATION", "pattern": "PROD", "replacement": "PRODUCT", "priority": 20, "enabled": True, "description": "Product abbreviation"},
    {"id": 3, "type": "ABBREVIATION", "pattern": "MBR", "replacement": "MEMBER", "priority": 20, "enabled": True, "description": "Member abbreviation"},
    {"id": 4, "type": "ABBREVIATION", "pattern": "CUST", "replacement": "CUSTOMER", "priority": 20, "enabled": True, "description": "Customer abbreviation"},
    {"id": 5, "type": "ABBREVIATION", "pattern": "PROV", "replacement": "PROVIDER", "priority": 20, "enabled": True, "description": "Provider abbreviation"},
    {"id": 6, "type": "ABBREVIATION", "pattern": "BNFT", "replacement": "BENEFIT", "priority": 20, "enabled": True, "description": "Benefit abbreviation"},
    {"id": 7, "type": "ABBREVIATION", "pattern": "PLN", "replacement": "PLAN", "priority": 20, "enabled": True, "description": "Plan abbreviation"},
    {"id": 8, "type": "ABBREVIATION", "pattern": "SUBSCRP", "replacement": "SUBSCRIPTION", "priority": 20, "enabled": True, "description": "Subscription abbreviation"},
]
DEFAULT_EVIDENCE = [
    {"type": "EXACT_NAME_MATCH", "score": 20, "enabled": True, "description": "Exact column name"},
    {"type": "NORMALIZED_NAME_MATCH", "score": 25, "enabled": True, "description": "Normalized name match"},
    {"type": "PARENT_PRIMARY_KEY", "score": 25, "enabled": True, "description": "Parent column is PK"},
    {"type": "PARENT_UNIQUE_KEY", "score": 20, "enabled": True, "description": "Parent column is unique"},
    {"type": "DATATYPE_COMPATIBLE", "score": 10, "enabled": True, "description": "Compatible datatype (half for potentially compatible)"},
    {"type": "TABLE_NAME_CONTEXT", "score": 10, "enabled": True, "description": "Table naming evidence"},
    {"type": "HIGH_DATA_MATCH", "score": 20, "enabled": True, "description": "High referential coverage"},
]
DEFAULT_PARAMS = {"STRONG_INFERENCE_THRESHOLD": 60, "WEAK_INFERENCE_THRESHOLD": 40, "MINIMUM_DATA_MATCH_PERCENTAGE": 80,
                  "ALLOW_POTENTIAL_TYPES": 1, "REJECT_INCOMPATIBLE_TYPES": 1,
                  "DATA_SAMPLE_ROWS": 10000, "DATA_QUERY_TIMEOUT_SECONDS": 10, "MAX_CANDIDATES_VALIDATED": 20}
KEY_SUFFIX = {"ID", "KEY", "CD", "CODE", "NO", "NUM", "NBR", "NUMBER"}
_PAT = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_IDENT = re.compile(r"^[A-Za-z][A-Za-z0-9_$#]{0,127}$")


# ------------------------------------------------------------------ stage 1: normalization
def validate_rules(rules):
    """-> (clean rules, errors). Rejects bad types / patterns, conflicting duplicates and circular mappings."""
    errs, out, ids = [], [], set()
    if len(rules or []) > 500: return [], ["too many rules (max 500)"]
    for n, r in enumerate(rules or [], 1):
        t = str(r.get("type", "")).strip().upper(); pat = str(r.get("pattern", "")).strip().upper(); rep = str(r.get("replacement", "") or "").strip().upper()
        if t not in RULE_TYPES: errs.append("rule %d: type must be one of %s" % (n, ", ".join(RULE_TYPES))); continue
        if not _PAT.match(pat): errs.append("rule %d: pattern must be 1-64 letters, digits or underscore" % n); continue
        if t == "PREFIX": rep = ""
        elif not _PAT.match(rep): errs.append("rule %d: replacement is required for %s" % (n, t)); continue
        elif rep == pat: errs.append("rule %d: replacement equals pattern" % n); continue
        try: prio = int(float(r.get("priority", 100)))
        except Exception: errs.append("rule %d: priority must be a number" % n); continue
        try: rid = int(r.get("id")) if r.get("id") not in (None, "") else None
        except Exception: rid = None
        if rid is None or rid in ids: rid = max(ids | {0}) + 1
        ids.add(rid)
        en = r.get("enabled", True); en = en if isinstance(en, bool) else str(en).strip().upper() in ("TRUE", "1", "YES", "Y")
        out.append({"id": rid, "type": t, "pattern": pat, "replacement": rep, "priority": prio, "enabled": en, "description": str(r.get("description", "") or "")[:200]})
    tok = {}
    for r in (x for x in out if x["enabled"] and x["type"] != "PREFIX"):
        if r["pattern"] in tok and tok[r["pattern"]] != r["replacement"]:
            errs.append("conflicting rules for %s: %s vs %s" % (r["pattern"], tok[r["pattern"]], r["replacement"]))
        tok[r["pattern"]] = r["replacement"]
    for p, rep in tok.items():                                   # A -> B -> ... -> A, or a replacement that still contains its own pattern
        seen, cur = {p}, rep
        while cur in tok:
            if cur in seen: errs.append("circular abbreviation mapping involving %s" % p); break
            seen.add(cur); cur = tok[cur]
        if re.search(r"(^|_)%s(_|$)" % re.escape(p), rep): errs.append("replacement of %s contains %s itself" % (p, p))
    pre = [x["pattern"] for x in out if x["enabled"] and x["type"] == "PREFIX"]
    if len(pre) != len(set(pre)): errs.append("duplicate PREFIX rules")
    return out, sorted(set(errs))


def _ordered(rules, types):
    return sorted((r for r in rules if r.get("enabled") and r["type"] in types), key=lambda r: (r["priority"], r["id"]))


def normalize_column(name, rules):
    """HCC_PROD_ID -> PRODUCT_ID. Only configured prefixes are removed; abbreviations replace whole tokens only (PROD never inside PRODUCTION)."""
    c = str(name or "").strip().upper()
    for r in _ordered(rules, ("PREFIX",)):
        if c.startswith(r["pattern"]) and len(c) > len(r["pattern"]): c = c[len(r["pattern"]):]
    toks = [t for t in c.split("_") if t]
    for r in _ordered(rules, ("ABBREVIATION", "TOKEN_REPLACEMENT")):
        p, rp = r["pattern"].split("_"), r["replacement"].split("_")
        i, out = 0, []
        while i < len(toks):
            if toks[i:i + len(p)] == p: out.extend(rp); i += len(p)
            else: out.append(toks[i]); i += 1
        toks = out
    return "_".join(toks)


def norm_col(meta, t, c, rules):
    """normalize_column, plus: a key that is called only ID / KEY / CODE (SUBSCRIPTION.HCC_ID) stands for '<TABLE>_ID' - the entity is the table itself."""
    n = normalize_column(c, rules)
    if n and all(x in KEY_SUFFIX for x in n.split("_")) and is_key(meta, t, [c]):
        return normalize_column(t.split(".", 1)[1], rules) + "_" + n
    return n


# ------------------------------------------------------------------ stage 2: key analysis
def key_sets(meta, t):
    return [(tuple(c), k) for c, k in (getattr(meta, "keys", {}) or {}).get(t, [])]


def is_key(meta, t, cols):
    """Exact (ordered-set) match against a PK/UK of the table: a column of a composite key is NOT unique on its own. -> 'P' | 'U' | None"""
    want, best = frozenset(cols), None
    for kc, k in key_sets(meta, t):
        if frozenset(kc) == want:
            if k == "P": return "P"
            best = "U"
    return best


# ------------------------------------------------------------------ stage 3: datatype compatibility
def _fam(t):
    t = (t or "").upper()
    if t in ("NUMBER", "FLOAT", "INTEGER", "NUMERIC", "DECIMAL", "BINARY_FLOAT", "BINARY_DOUBLE", "SMALLINT"): return "NUM"
    if t in ("VARCHAR2", "VARCHAR", "CHAR", "NVARCHAR2", "NCHAR"): return "CHAR"
    if t == "DATE" or t.startswith("TIMESTAMP"): return "TIME"
    if t in ("CLOB", "BLOB", "NCLOB", "LONG", "LONG RAW", "BFILE", "XMLTYPE"): return "LOB"
    return t


def type_compat(a, b):
    """a, b: {'type', 'length', 'precision', 'scale'} -> COMPATIBLE | POTENTIAL | INCOMPATIBLE (no implicit conversions are assumed)."""
    fa, fb = _fam(a.get("type")), _fam(b.get("type"))
    if fa != fb or fa == "LOB": return "INCOMPATIBLE"
    if fa == "NUM":
        sa, sb = a.get("scale") or 0, b.get("scale") or 0
        if sa == 0 and sb == 0: return "COMPATIBLE"                 # whole numbers: precision need not be identical
        return "COMPATIBLE" if sa == sb else "POTENTIAL"
    if fa == "CHAR": return "COMPATIBLE" if a.get("length") == b.get("length") else "POTENTIAL"
    if fa == "TIME": return "COMPATIBLE" if (a.get("type") or "").upper() == (b.get("type") or "").upper() else "POTENTIAL"
    return "COMPATIBLE"


def colinfo(meta, t, c):
    ci = ((getattr(meta, "colinfo", {}) or {}).get(t) or {}).get(c)
    if ci: return ci
    dt = (meta.cols.get(t) or {}).get(c, "")
    return {"type": dt, "length": None, "precision": None, "scale": None, "nullable": True}


# ------------------------------------------------------------------ stage 4: candidates + scoring
def _stem(norm):
    toks = norm.split("_")
    while len(toks) > 1 and toks[-1] in KEY_SUFFIX: toks.pop()
    return toks


def _contains(seq, sub):
    n = len(sub)
    return n > 0 and any(seq[i:i + n] == sub for i in range(len(seq) - n + 1))


def table_context(parent, norm_cols, rules):
    """Does the parent table's (normalized) name carry the entity named by the key column? PRODUCT <- PRODUCT_ID"""
    tn = normalize_column(parent.split(".", 1)[1], rules).split("_")
    for nc in norm_cols:
        st = _stem(nc)
        if len(st) and (_contains(tn, st) or st == tn): return True
    return False


def generate_candidates(meta, cfg, rules):
    """Inverted index normalized-name -> (table, column); only columns that share a normalized name are ever compared."""
    excl_c, excl_t = set(cfg["col_excl"]), set(cfg["tab_excl"])
    mx = int(cfg["params"].get("MAX_TABLES_PER_INFERRED_COLUMN", 40))
    norm, index, tabs_of = {}, {}, {}
    for t in sorted(meta.tables):
        if t.split(".", 1)[1] in excl_t: continue
        for c in (meta.cols.get(t) or {}):
            n = norm_col(meta, t, c, rules)
            if c in excl_c or normalize_column(c, rules) in excl_c or not n: continue
            norm[(t, c)] = n
            index.setdefault(n, []).append((t, c)); tabs_of.setdefault(n, {}).setdefault(t, []).append(c)
    out, seen = [], set()

    def add(parent, child, pc, cc, ambiguous=False):
        k = (parent, child, tuple(pc), tuple(cc))
        if k not in seen: seen.add(k); out.append({"parent": parent, "child": child, "pcols": list(pc), "ccols": list(cc), "ambiguous": ambiguous})

    for n, items in index.items():                                        # single-column candidates
        if len({t for t, _ in items}) < 2: continue
        many = len({t for t, _ in items}) > mx                           # a very common name (PRODUCT_ID in dozens of tables): only pair the key with the tables that carry it
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                (x, xc), (y, yc) = items[i], items[j]
                if x == y: continue
                xk, yk = is_key(meta, x, [xc]), is_key(meta, y, [yc])
                if many and not (xk or yk): continue
                if xk and not yk: add(x, y, [xc], [yc])
                elif yk and not xk: add(y, x, [yc], [xc])
                else:                                                      # both or neither is a key: the table named by the column is the parent
                    cx, cy = table_context(x, [n], rules), table_context(y, [n], rules)
                    if cx and not cy: add(x, y, [xc], [yc])
                    elif cy and not cx: add(y, x, [yc], [xc])
                    else: add(x, y, [xc], [yc], True)
    for p in sorted(meta.tables):                                          # composite keys: ordered multi-column mapping
        if p.split(".", 1)[1] in excl_t: continue
        for kc, _k in key_sets(meta, p):
            if len(kc) < 2: continue
            ns = [norm.get((p, c)) or norm_col(meta, p, c, rules) for c in kc]
            if len(set(ns)) != len(ns): continue
            cands = None
            for n in ns:
                s = {t for t, cl in tabs_of.get(n, {}).items() if len(cl) == 1 and t != p}
                cands = s if cands is None else cands & s
            for ch in sorted(cands or ()):
                add(p, ch, kc, [tabs_of[n][ch][0] for n in ns])
    return out, norm


def _w(cfg, typ):
    for e in cfg.get("inf_weights", DEFAULT_EVIDENCE):
        if e["type"] == typ: return float(e["score"]) if e.get("enabled", True) else None
    return None


def classify(score, cfg):
    p = cfg["params"]
    return "STRONG_INFERRED" if score >= p.get("STRONG_INFERENCE_THRESHOLD", 60) else "WEAK_INFERRED" if score >= p.get("WEAK_INFERENCE_THRESHOLD", 40) else "REJECTED"


def score_candidate(c, meta, cfg, rules):
    """-> candidate dict with evidence breakdown, score and classification; None when datatypes are rejected."""
    ev, p = [], cfg["params"]
    def add(typ, note, factor=1.0):
        w = _w(cfg, typ)
        if w is not None: ev.append({"type": typ, "score": round(w * factor, 2), "note": note})
    nps = [norm_col(meta, c["parent"], x, rules) for x in c["pcols"]]; ncs = [norm_col(meta, c["child"], x, rules) for x in c["ccols"]]
    if [x.upper() for x in c["pcols"]] == [x.upper() for x in c["ccols"]]: add("EXACT_NAME_MATCH", "Column names are identical")
    if nps == ncs: add("NORMALIZED_NAME_MATCH", "Normalized names match: %s" % ", ".join(nps))
    k = is_key(meta, c["parent"], c["pcols"])
    if k == "P": add("PARENT_PRIMARY_KEY", "%s is the primary key of %s" % (", ".join(c["pcols"]), c["parent"]))
    elif k == "U": add("PARENT_UNIQUE_KEY", "%s is a unique key of %s" % (", ".join(c["pcols"]), c["parent"]))
    comp = [type_compat(colinfo(meta, c["parent"], a), colinfo(meta, c["child"], b)) for a, b in zip(c["pcols"], c["ccols"])]
    if "INCOMPATIBLE" in comp and p.get("REJECT_INCOMPATIBLE_TYPES", 1): return None
    if "POTENTIAL" in comp:
        if not p.get("ALLOW_POTENTIAL_TYPES", 1): return None
        add("DATATYPE_COMPATIBLE", "Datatypes potentially compatible (differ in length/scale/type)", 0.5)
    elif "INCOMPATIBLE" not in comp: add("DATATYPE_COMPATIBLE", "Datatypes compatible")
    if table_context(c["parent"], nps, rules): add("TABLE_NAME_CONTEXT", "Parent table name matches the key name")
    total = round(sum(e["score"] for e in ev), 2)
    c.update(evidence=ev, score=total, type=classify(total, cfg), norm_parent=nps, norm_child=ncs, parent_key=k)
    return c


def cardinality(meta, parent, pcols, child, ccols, declared=False):
    """-> (value, basis). value = relationship seen from the parent (the key side): ONE_TO_MANY = one parent row, many child rows."""
    pu, cu = bool(is_key(meta, parent, pcols)), bool(is_key(meta, child, ccols))
    if declared: pu = True                                                  # a foreign key always points at a PK / UK
    v = "ONE_TO_ONE" if pu and cu else "ONE_TO_MANY" if pu else "MANY_TO_ONE" if cu else "UNKNOWN"
    return v, ("DECLARED" if declared else "INFERRED_METADATA" if v != "UNKNOWN" else "UNKNOWN")


def bridge_tables(meta, fk_edges):
    """Tables whose primary/unique key consists of the columns of two or more different outgoing relationships."""
    outg = {}
    for e in fk_edges: outg.setdefault(e["a"], []).append(e)
    res = set()
    for t, es in outg.items():
        if len({e["b"] for e in es}) < 2: continue
        cols = {c for e in es for c in e["acols"]}
        if any(set(kc) <= cols and len(kc) >= 2 for kc, _ in key_sets(meta, t)): res.add(t)
    return res


# ------------------------------------------------------------------ stage 5: optional data validation (bounded, read-only)
def _q(s):
    if not _IDENT.match(s or ""): raise ValueError("invalid identifier")
    return '"%s"' % s.upper()


def _qt(t): o, n = t.split(".", 1); return "%s.%s" % (_q(o), _q(n))


def validate_data(conn, edge, cfg):
    """Bounded SELECT-only profile of one inferred relationship (child = edge['a'], parent = edge['b']); identifiers come from metadata only."""
    p = cfg["params"]; n = max(100, min(int(p.get("DATA_SAMPLE_ROWS", 10000)), 1000000))
    child, parent, cc, pc = edge["a"], edge["b"], edge["acols"], edge["bcols"]
    res = {"status": "ERROR", "sample_limit": n}
    cur = conn.cursor()
    try:
        try: conn.call_timeout = int(max(1, p.get("DATA_QUERY_TIMEOUT_SECONDS", 10)) * 1000)
        except Exception: pass
        cols = ", ".join(_q(c) for c in cc); nn = " AND ".join("%s IS NOT NULL" % _q(c) for c in cc)
        sample = "SELECT %s FROM %s WHERE %s AND ROWNUM <= :n" % (cols, _qt(child), nn)
        cond = " AND ".join("p.%s = c.%s" % (_q(a), _q(b)) for a, b in zip(pc, cc))
        ex = "EXISTS (SELECT 1 FROM %s p WHERE %s)" % (_qt(parent), cond)
        dist = ", COUNT(DISTINCT CASE WHEN %s THEN c.%s END)" % (ex, _q(cc[0])) if len(cc) == 1 else ", NULL"
        cur.execute("SELECT COUNT(*), NVL(SUM(CASE WHEN %s THEN 1 ELSE 0 END), 0)%s FROM (%s) c" % (ex, dist, sample), {"n": n})
        total, match, dmatch = cur.fetchone()
        cur.execute("SELECT NVL(MAX(k), 0) FROM (SELECT COUNT(*) k FROM (%s) GROUP BY %s)" % (sample, cols), {"n": n})
        maxc = cur.fetchone()[0]
        pcols = ", ".join(_q(c) for c in pc)
        psample = "SELECT %s FROM %s WHERE ROWNUM <= :n" % (pcols, _qt(parent))
        cur.execute("SELECT COUNT(*) FROM (%s)" % psample, {"n": n}); prows = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM (SELECT DISTINCT %s FROM (%s))" % (pcols, psample), {"n": n}); pdist = cur.fetchone()[0]
        pct = round(100.0 * match / total, 2) if total else None
        pu = prows == pdist
        obs = "UNKNOWN" if not total else ("ONE_TO_ONE" if pu and maxc <= 1 else "ONE_TO_MANY" if pu else "MANY_TO_MANY" if maxc > 1 else "MANY_TO_ONE")
        res.update(status="VALIDATED", child_rows=total, matching_rows=int(match), unmatched_rows=total - int(match), match_pct=pct,
                   distinct_matching=dmatch, parent_rows=prows, parent_distinct=pdist, parent_unique=pu, max_children_per_parent=maxc,
                   sampled=bool(total >= n or prows >= n), observed_cardinality=obs,
                   high_match=bool(pct is not None and pct >= p.get("MINIMUM_DATA_MATCH_PERCENTAGE", 80)))
    except Exception as e:
        msg = str(e)
        res.update(status="TIMEOUT" if "DPY-4024" in msg or "timeout" in msg.lower() else "ERROR", error=msg[:200])
    finally:
        try: cur.close()
        except Exception: pass
    return res


def apply_validation(info, val, cfg):
    """Fold a data profile into the edge info: HIGH_DATA_MATCH evidence, final score / type, observed cardinality."""
    info["data_validation"] = val
    if val.get("status") != "VALIDATED": return info
    ev = list(info.get("evidence", [])); score = info.get("score", 0)
    if val.get("high_match"):
        w = _w(cfg, "HIGH_DATA_MATCH")
        if w is not None:
            ev.append({"type": "HIGH_DATA_MATCH", "score": w, "note": "%s%% of %d child rows have a parent%s" % (val["match_pct"], val["child_rows"], " (sampled)" if val["sampled"] else "")})
            score += w
    info["final_evidence"] = ev; info["final_score"] = round(score, 2); info["final_type"] = classify(score, cfg)
    info["observed_cardinality"] = val.get("observed_cardinality")
    return info
