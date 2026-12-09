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
    {"type": "DATATYPE_EXACT", "score": 10, "enabled": True, "description": "Identical datatype"},
    {"type": "DATATYPE_COMPATIBLE", "score": 8, "enabled": True, "description": "Same datatype family (length / precision differ)"},
    {"type": "DATATYPE_CONVERTIBLE", "score": 4, "enabled": True, "description": "Different datatypes that a conversion rule can bridge (the rule's penalty is subtracted too)"},
    {"type": "TABLE_NAME_CONTEXT", "score": 10, "enabled": True, "description": "Table naming evidence"},
    {"type": "HIGH_MATCH_COVERAGE", "score": 20, "enabled": True, "description": "High child-to-parent referential coverage (data validation)"},
    {"type": "LOW_MATCH_COVERAGE", "score": -60, "enabled": True, "description": "Very low coverage: the mapping is probably wrong (data validation)"},
    {"type": "HIGH_CONVERSION_SUCCESS", "score": 10, "enabled": True, "description": "Nearly all values convert cleanly"},
    {"type": "LOW_CONVERSION_SUCCESS", "score": -15, "enabled": True, "description": "Many values cannot be converted"},
    {"type": "PARENT_UNIQUENESS", "score": 5, "enabled": True, "description": "Parent key values are unique in the data"},
    {"type": "DUPLICATE_PARENT_MATCHES", "score": -10, "enabled": True, "description": "Parent key values repeat, so a child row can match several parents"},
]
DEFAULT_PARAMS = {"STRONG_INFERENCE_THRESHOLD": 60, "WEAK_INFERENCE_THRESHOLD": 40, "MINIMUM_DATA_MATCH_PERCENTAGE": 80, "LOW_MATCH_PERCENTAGE": 20,
                  "MIN_CONVERSION_SUCCESS_PERCENTAGE": 95, "CONVERTIBLE_MIN_SCORE": 30, "AMBIGUITY_MARGIN": 15, "MAX_CANDIDATES_PER_TABLE_PAIR": 5,
                  "ALLOW_POTENTIAL_TYPES": 1, "REJECT_INCOMPATIBLE_TYPES": 1, "INCLUDE_CONFIRMED_IN_PATHS": 1,
                  "DATA_SAMPLE_ROWS": 10000, "PARENT_SAMPLE_ROWS": 1000000, "DATA_QUERY_TIMEOUT_SECONDS": 10, "MAX_CANDIDATES_VALIDATED": 20,
                  "MAX_VALIDATION_SECONDS": 60, "MAX_CONCURRENT_VALIDATIONS": 2, "MIN_SCORE_TO_VALIDATE": 20}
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


# ------------------------------------------------------------------ stage 3: datatype compatibility + conversion
STRATEGIES = {
    "DIRECT": "Compare the columns as they are (same datatype family).",
    "SAFE_TO_NUMBER": "Convert the VARCHAR2 side with TO_NUMBER; values that are not numbers become NULL (numeric equivalence: '00123' = 123).",
    "TO_CHAR": "Convert the NUMBER side with TO_CHAR (exact character comparison: '00123' <> '123').",
}
DEFAULT_CONV = [
    {"id": 1, "source": "NUMBER", "target": "NUMBER", "strategy": "DIRECT", "enabled": True, "penalty": 0, "requires_validation": False, "description": "Same numeric type"},
    {"id": 2, "source": "VARCHAR2", "target": "VARCHAR2", "strategy": "DIRECT", "enabled": True, "penalty": 0, "requires_validation": False, "description": "Same character type"},
    {"id": 3, "source": "VARCHAR2", "target": "NUMBER", "strategy": "SAFE_TO_NUMBER", "enabled": True, "penalty": 5, "requires_validation": True, "description": "Character column compared as a number; bad values become NULL"},
    {"id": 4, "source": "NUMBER", "target": "VARCHAR2", "strategy": "TO_CHAR", "enabled": True, "penalty": 5, "requires_validation": True, "description": "Number compared as text (no leading-zero normalization)"},
]
CLS_ORDER = {"EXACT": 0, "COMPATIBLE": 1, "CONVERTIBLE": 2, "INCOMPATIBLE": 3}


def _fam(t):
    t = (t or "").upper().strip()
    if t in ("NUMBER", "FLOAT", "INTEGER", "NUMERIC", "DECIMAL", "BINARY_FLOAT", "BINARY_DOUBLE", "SMALLINT"): return "NUM"
    if t in ("VARCHAR2", "VARCHAR", "CHAR", "NVARCHAR2", "NCHAR"): return "CHAR"
    if t == "DATE" or t.startswith("TIMESTAMP"): return "TIME"
    if t in ("CLOB", "BLOB", "NCLOB", "LONG", "LONG RAW", "BFILE", "XMLTYPE"): return "LOB"
    return t


def validate_conv_rules(rules):
    """Only predefined strategies; the strategy must fit the type pair. -> (clean, errors)"""
    errs, out, ids, seen = [], [], set(), set()
    if len(rules or []) > 200: return [], ["too many conversion rules (max 200)"]
    for n, r in enumerate(rules or [], 1):
        src, tgt = str(r.get("source", "")).strip().upper(), str(r.get("target", "")).strip().upper(); st = str(r.get("strategy", "")).strip().upper()
        if not re.match(r"^[A-Z][A-Z0-9_ ()]{0,29}$", src) or not re.match(r"^[A-Z][A-Z0-9_ ()]{0,29}$", tgt): errs.append("conversion rule %d: invalid datatype name" % n); continue
        if st not in STRATEGIES: errs.append("conversion rule %d: strategy must be one of %s" % (n, ", ".join(STRATEGIES))); continue
        fs, ft = _fam(src), _fam(tgt)
        if st == "DIRECT" and fs != ft: errs.append("conversion rule %d: DIRECT needs the same datatype family" % n); continue
        if st == "SAFE_TO_NUMBER" and (fs, ft) != ("CHAR", "NUM"): errs.append("conversion rule %d: SAFE_TO_NUMBER converts a character type to NUMBER" % n); continue
        if st == "TO_CHAR" and (fs, ft) != ("NUM", "CHAR"): errs.append("conversion rule %d: TO_CHAR converts NUMBER to a character type" % n); continue
        try:
            pen = float(r.get("penalty", 0))
            if not 0 <= pen <= 1000: raise ValueError
        except Exception: errs.append("conversion rule %d: penalty must be 0-1000" % n); continue
        try: rid = int(r.get("id")) if r.get("id") not in (None, "") else None
        except Exception: rid = None
        if rid is None or rid in ids: rid = max(ids | {0}) + 1
        ids.add(rid)
        en = r.get("enabled", True); en = en if isinstance(en, bool) else str(en).strip().upper() in ("TRUE", "1", "YES", "Y")
        rv = r.get("requires_validation", False); rv = rv if isinstance(rv, bool) else str(rv).strip().upper() in ("TRUE", "1", "YES", "Y")
        if en and (src, tgt) in seen: errs.append("conversion rule %d: duplicate enabled rule for %s -> %s" % (n, src, tgt))
        if en: seen.add((src, tgt))
        out.append({"id": rid, "source": src, "target": tgt, "strategy": st, "enabled": en, "penalty": pen if pen != int(pen) else int(pen), "requires_validation": rv, "description": str(r.get("description", "") or "")[:200]})
    return out, sorted(set(errs))


def _ident_num(ci):
    return (ci.get("type"), ci.get("length") if _fam(ci.get("type")) == "CHAR" else None, ci.get("precision") if _fam(ci.get("type")) == "NUM" else None,
            (ci.get("scale") or 0) if _fam(ci.get("type")) == "NUM" else None)


def classify_types(a, b, rules):
    """a = parent column info, b = child column info. -> {'cls': EXACT|COMPATIBLE|CONVERTIBLE|INCOMPATIBLE, 'conv': None | {strategy, side, rule_id, penalty, requires_validation}, 'ambiguous'}
    CONVERTIBLE never means 'same meaning': such a candidate is flagged requires_validation and carries the explicit strategy."""
    fa, fb = _fam(a.get("type")), _fam(b.get("type"))
    if fa == "LOB" or fb == "LOB": return {"cls": "INCOMPATIBLE", "conv": None, "ambiguous": False}
    if fa == fb:
        exact = (a.get("type") or "").upper() == (b.get("type") or "").upper() and _ident_num(a) == _ident_num(b)
        if fa == "NUM" and not exact:                              # whole numbers: precision need not be identical
            exact = False
        return {"cls": "EXACT" if exact else "COMPATIBLE", "conv": None, "ambiguous": False}
    opts = []
    for r in rules or []:
        if not r.get("enabled") or r["strategy"] == "DIRECT": continue
        sf, tf = _fam(r["source"]), _fam(r["target"])
        if (sf, tf) == (fa, fb): opts.append((r["penalty"], r["id"], r, "parent"))      # the parent column is converted to meet the child's type
        elif (sf, tf) == (fb, fa): opts.append((r["penalty"], r["id"], r, "child"))
    if not opts: return {"cls": "INCOMPATIBLE", "conv": None, "ambiguous": False}
    opts.sort(key=lambda x: (x[0], x[1]))
    _, _, r, side = opts[0]
    return {"cls": "CONVERTIBLE", "ambiguous": len({o[2]["strategy"] for o in opts}) > 1,
            "conv": {"strategy": r["strategy"], "side": side, "rule_id": r["id"], "penalty": r["penalty"], "requires_validation": bool(r["requires_validation"])}}


def render_conv(strategy, expr, version=None):
    """Oracle expression for one converted column. version = (major, minor) of the database, None = assume 12.2+."""
    if strategy in (None, "DIRECT"): return expr
    if strategy == "SAFE_TO_NUMBER":
        if version is None or tuple(version) >= (12, 2): return "TO_NUMBER(TRIM(%s) DEFAULT NULL ON CONVERSION ERROR)" % expr
        return "CASE WHEN REGEXP_LIKE(TRIM(%s), '^[+-]?[0-9]{1,30}(\\.[0-9]{1,30})?$') THEN TO_NUMBER(TRIM(%s)) END" % (expr, expr)       # before 12.2 there is no ON CONVERSION ERROR
    if strategy == "TO_CHAR": return "TO_CHAR(%s, 'TM9', 'NLS_NUMERIC_CHARACTERS=''.,''')" % expr
    raise ValueError("unsupported conversion strategy: %s" % strategy)


def safe_to_number_py(s):
    """Reference semantics of SAFE_TO_NUMBER: trimmed, optional sign, digits with an optional '.' fraction; anything else -> None (never an error). '00123' -> 123."""
    from decimal import Decimal
    if s is None: return None
    t = str(s).strip()
    return Decimal(t) if re.match(r"^[+-]?[0-9]{1,30}(\.[0-9]{1,30})?$", t) else None


def to_char_py(n):
    """Reference semantics of TO_CHAR(n, 'TM9'): the shortest text form, no padding ('00123' is never produced)."""
    from decimal import Decimal
    if n is None: return None
    d = Decimal(str(n)); return str(int(d)) if d == d.to_integral_value() else format(d.normalize(), "f")


def colinfo(meta, t, c):
    ci = ((getattr(meta, "colinfo", {}) or {}).get(t) or {}).get(c)
    if ci: return ci
    dt = (meta.cols.get(t) or {}).get(c, "")
    return {"type": dt, "length": None, "precision": None, "scale": None, "nullable": True}


def pair_types(meta, parent, pcols, child, ccols, rules):
    """Classification of a whole (possibly composite) mapping: the worst column pair decides; every converted pair keeps its strategy."""
    res = [classify_types(colinfo(meta, parent, a), colinfo(meta, child, b), rules) for a, b in zip(pcols, ccols)]
    cls = max((r["cls"] for r in res), key=lambda c: CLS_ORDER[c])
    return {"cls": cls, "conv": [r["conv"] for r in res], "ambiguous": any(r["ambiguous"] for r in res),
            "ptypes": [colinfo(meta, parent, a).get("type") for a in pcols], "ctypes": [colinfo(meta, child, b).get("type") for b in ccols]}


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
    """-> candidate dict with evidence breakdown, datatype class, conversion, score and classification; None only when the datatypes are INCOMPATIBLE (and that is configured to reject)."""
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
    tp = pair_types(meta, c["parent"], c["pcols"], c["child"], c["ccols"], cfg.get("conv_rules", DEFAULT_CONV))
    cls = tp["cls"]
    if cls == "INCOMPATIBLE" and p.get("REJECT_INCOMPATIBLE_TYPES", 1): return None
    if cls == "EXACT": add("DATATYPE_EXACT", "Identical datatype %s" % "/".join(tp["ptypes"]))
    elif cls == "COMPATIBLE": add("DATATYPE_COMPATIBLE", "Same datatype family (%s vs %s)" % ("/".join(tp["ptypes"]), "/".join(tp["ctypes"])))
    elif cls == "CONVERTIBLE":
        cv = [x for x in tp["conv"] if x]
        add("DATATYPE_CONVERTIBLE", "%s -> %s via %s" % ("/".join(tp["ptypes"]), "/".join(tp["ctypes"]), ", ".join(x["strategy"] for x in cv)))
        pen = sum(x["penalty"] for x in cv)
        if pen: ev.append({"type": "CONVERSION_PENALTY", "score": -pen, "note": "Conversion penalty (DatatypeConversionRules)"})
    if table_context(c["parent"], nps, rules): add("TABLE_NAME_CONTEXT", "Parent table name matches the key name")
    total = round(sum(e["score"] for e in ev), 2)
    typ = classify(total, cfg)
    if cls == "CONVERTIBLE" and typ == "REJECTED" and total >= p.get("CONVERTIBLE_MIN_SCORE", 30): typ = "WEAK_INFERRED"           # a cross-datatype candidate is kept (needs validation), not thrown away
    c.update(evidence=ev, score=total, type=typ, norm_parent=nps, norm_child=ncs, parent_key=k, datatype_class=cls, conv=tp["conv"], ptypes=tp["ptypes"], ctypes=tp["ctypes"],
             requires_validation=any(x and x["requires_validation"] for x in tp["conv"]), conversion_ambiguous=tp["ambiguous"])
    return c


def rel_id(parent, pcols, child, ccols):
    import hashlib
    return hashlib.sha1(("%s|%s|%s|%s" % (parent, ",".join(pcols), child, ",".join(ccols))).upper().encode()).hexdigest()[:12].upper()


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


# ------------------------------------------------------------------ stage 5: optional data validation (bounded, read-only) + evidence from data
import threading, time as _time, datetime as _dt
_VAL_SEM = {"sem": None}


def _sem(cfg):
    if _VAL_SEM["sem"] is None: _VAL_SEM["sem"] = threading.BoundedSemaphore(max(1, int(cfg["params"].get("MAX_CONCURRENT_VALIDATIONS", 2))))
    return _VAL_SEM["sem"]


def oracle_version(conn):
    try:
        v = [int(x) for x in str(getattr(conn, "version", "")).split(".")[:2]]
        return tuple(v) if len(v) == 2 else None
    except Exception: return None


def make_profile(cfg, child_rows, matching, distinct_child, distinct_matching, max_children, parent_rows, parent_distinct, dup_keys, conv_checked, conv_failed, n, np_):
    """Turn raw counts into the statistics shown to the user (counts only - no row values ever leave the database)."""
    p = cfg["params"]
    pct = round(100.0 * matching / child_rows, 2) if child_rows else None
    cs = round(100.0 * (conv_checked - conv_failed) / conv_checked, 2) if conv_checked else None
    pu = parent_rows == parent_distinct
    obs = "UNKNOWN" if not child_rows else ("ONE_TO_ONE" if pu and max_children <= 1 else "ONE_TO_MANY" if pu else "MANY_TO_MANY" if max_children > 1 else "MANY_TO_ONE")
    return {"status": "VALIDATED", "child_rows": child_rows, "matching_rows": int(matching), "unmatched_rows": child_rows - int(matching), "match_pct": pct,
            "distinct_child_values": distinct_child, "distinct_matching": distinct_matching, "parent_rows": parent_rows, "parent_distinct": parent_distinct, "parent_unique": pu,
            "duplicate_parent_keys": dup_keys, "max_children_per_parent": max_children, "conversion_checked": conv_checked, "conversion_failed": conv_failed,
            "conversion_success_pct": cs, "conversion_failure_pct": None if cs is None else round(100 - cs, 2),
            "sampled": bool(child_rows >= n), "parent_sampled": bool(parent_rows >= np_), "sample_limit": n, "sampling_method": "FIRST_N_ROWS", "observed_cardinality": obs,
            "high_match": bool(pct is not None and pct >= p.get("MINIMUM_DATA_MATCH_PERCENTAGE", 80)), "validated_at": _dt.datetime.now().isoformat(timespec="seconds")}


def profile_reference(parent_vals, child_vals, conv, cfg, n=10 ** 9, np_=10 ** 9):
    """Pure-Python reference of the validation statistics for ONE column pair - the specification the SQL must agree with (used by the tests, no database needed).
    conv = None | {'strategy': 'SAFE_TO_NUMBER'|'TO_CHAR', 'side': 'parent'|'child'}"""
    def cv(v, side):
        if conv and conv["side"] == side: return safe_to_number_py(v) if conv["strategy"] == "SAFE_TO_NUMBER" else to_char_py(v)
        return v
    cs = [v for v in child_vals if v is not None][:n]
    ps = list(parent_vals)[:np_]
    pk = [cv(v, "parent") for v in ps]
    keys = [k for k in pk if k is not None]
    kset = set(keys)
    ck = [cv(v, "child") for v in cs]
    matched = [(raw, k) for raw, k in zip(cs, ck) if k is not None and k in kset]
    conv_raw = ps if conv and conv["side"] == "parent" else cs if conv else []
    conv_res = pk if conv and conv["side"] == "parent" else ck if conv else []
    checked = sum(1 for v in conv_raw if v is not None); failed = sum(1 for v, r in zip(conv_raw, conv_res) if v is not None and r is None)
    from collections import Counter
    cnt = Counter(cs)
    return make_profile(cfg, len(cs), len(matched), len(set(cs)), len({r for r, _ in matched}), max(cnt.values()) if cnt else 0, len(keys), len(kset),
                        sum(1 for k, c in Counter(keys).items() if c > 1), checked, failed, n, np_)


_IDENT_OK = re.compile(r"^[A-Za-z][A-Za-z0-9_$#]{0,127}$")


def _q(n):
    """Quote a metadata-derived identifier; anything that is not a plain Oracle name is refused (no injection)."""
    n = (n or "").strip()
    if not _IDENT_OK.match(n): raise ValueError("invalid identifier: %r" % n[:40])
    return '"%s"' % n.upper()


def _qt(t):
    o, n = t.split(".", 1)
    return "%s.%s" % (_q(o), _q(n))


def validate_data(conn, edge, cfg):
    """Bounded SELECT-only profile of one inferred relationship (child = edge['a'], parent = edge['b']); identifiers come from metadata only,
    conversion SQL only from the predefined strategies. A timeout / error leaves the candidate unvalidated (never 'disproven')."""
    p = cfg["params"]; n = max(100, min(int(p.get("DATA_SAMPLE_ROWS", 10000)), 1000000)); np_ = max(100, min(int(p.get("PARENT_SAMPLE_ROWS", 1000000)), 10000000))
    child, parent, cc, pc = edge["a"], edge["b"], edge["acols"], edge["bcols"]
    convs = (edge.get("info") or {}).get("conv") or [None] * len(cc)
    res = {"status": "ERROR", "sample_limit": n}
    sem = _sem(cfg)
    if not sem.acquire(timeout=1): return {"status": "BUSY", "note": "too many validations running at once", "sample_limit": n}
    cur = None
    try:
        cur = conn.cursor()
        ver = oracle_version(conn); res["oracle_version"] = ".".join(map(str, ver)) if ver else None
        try: conn.call_timeout = int(max(1, p.get("DATA_QUERY_TIMEOUT_SECONDS", 10)) * 1000)
        except Exception: pass
        try: cur.execute("ALTER SESSION SET NLS_NUMERIC_CHARACTERS = '.,'")          # session only: never rely on the user's NLS settings
        except Exception: pass
        def ex(i, side, alias_col):
            c = convs[i] if i < len(convs) else None
            return render_conv(c["strategy"], alias_col, ver) if c and c["side"] == side else alias_col
        k = range(len(cc))
        pin = "SELECT %s FROM %s WHERE ROWNUM <= :np" % (", ".join("%s AS K%d" % (ex(i, "parent", _q(pc[i])), i) for i in k), _qt(parent))
        cs = "SELECT %s FROM %s WHERE %s AND ROWNUM <= :n" % (", ".join("%s AS C%d" % (_q(cc[i]), i) for i in k), _qt(child), " AND ".join("%s IS NOT NULL" % _q(c) for c in cc))
        cond = " AND ".join("P.K%d = %s" % (i, ex(i, "child", "c.C%d" % i)) for i in k)
        cur.execute("SELECT COUNT(*), NVL(SUM(m), 0), COUNT(DISTINCT C0), COUNT(DISTINCT CASE WHEN m = 1 THEN C0 END) FROM "
                    "(SELECT c.*, CASE WHEN EXISTS (SELECT 1 FROM (%s) P WHERE %s) THEN 1 ELSE 0 END AS m FROM (%s) c)" % (pin, cond, cs), {"n": n, "np": np_})
        total, match, dchild, dmatch = cur.fetchone()
        cur.execute("SELECT NVL(MAX(k), 0) FROM (SELECT COUNT(*) k FROM (%s) GROUP BY %s)" % (cs, ", ".join("C%d" % i for i in k)), {"n": n})
        maxc = cur.fetchone()[0]
        nn = " AND ".join("K%d IS NOT NULL" % i for i in k); kc = ", ".join("K%d" % i for i in k)
        cur.execute("SELECT COUNT(*) FROM (SELECT %s FROM (%s) WHERE %s)" % (kc, pin, nn), {"np": np_}); prows = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM (SELECT DISTINCT %s FROM (%s) WHERE %s)" % (kc, pin, nn), {"np": np_}); pdist = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM (SELECT %s FROM (%s) WHERE %s GROUP BY %s HAVING COUNT(*) > 1)" % (kc, pin, nn, kc), {"np": np_}); dup = cur.fetchone()[0]
        checked = failed = 0
        for i in k:                                                          # how many values of a converted column could not be converted
            c = convs[i] if i < len(convs) else None
            if not c: continue
            if c["side"] == "parent":
                cur.execute("SELECT COUNT(%s), COUNT(%s) FROM %s WHERE ROWNUM <= :np" % (_q(pc[i]), ex(i, "parent", _q(pc[i])), _qt(parent)), {"np": np_})
            else:
                cur.execute("SELECT COUNT(C%d), COUNT(%s) FROM (%s) c" % (i, ex(i, "child", "c.C%d" % i), cs), {"n": n})
            a, b = cur.fetchone(); checked += a; failed += a - b
        res = make_profile(cfg, total, match, dchild, dmatch, maxc, prows, pdist, dup, checked, failed, n, np_)
        res["oracle_version"] = ".".join(map(str, ver)) if ver else None
    except Exception as e:
        msg = str(e)
        res.update(status="TIMEOUT" if ("DPY-4024" in msg or "ORA-01013" in msg or "timeout" in msg.lower()) else "ERROR", error=msg[:200])
    finally:
        sem.release()
        try:
            if cur: cur.close()
        except Exception: pass
    return res


def _ev(cfg, typ, note):
    w = _w(cfg, typ)
    return None if w is None else {"type": typ, "score": w, "note": note}


def data_evidence(val, cfg, conv_used):
    """Evidence contributed by a data profile. Coverage evidence is either high or low (never both); a sampled profile says so."""
    if not val or val.get("status") != "VALIDATED": return []
    p, out = cfg["params"], []
    pct, samp = val.get("match_pct"), " (sampled)" if val.get("sampled") else ""
    if pct is not None:
        if pct >= p.get("MINIMUM_DATA_MATCH_PERCENTAGE", 80): out.append(_ev(cfg, "HIGH_MATCH_COVERAGE", "%s%% of %d child rows have a parent%s" % (pct, val["child_rows"], samp)))
        elif pct < p.get("LOW_MATCH_PERCENTAGE", 20): out.append(_ev(cfg, "LOW_MATCH_COVERAGE", "only %s%% of %d child rows have a parent%s" % (pct, val["child_rows"], samp)))
    cs = val.get("conversion_success_pct")
    if conv_used and cs is not None:
        if cs >= p.get("MIN_CONVERSION_SUCCESS_PERCENTAGE", 95): out.append(_ev(cfg, "HIGH_CONVERSION_SUCCESS", "%s%% of converted values are valid" % cs))
        elif cs < 50: out.append(_ev(cfg, "LOW_CONVERSION_SUCCESS", "only %s%% of converted values are valid" % cs))
    if val.get("parent_unique") and val.get("matching_rows"): out.append(_ev(cfg, "PARENT_UNIQUENESS", "parent key values are unique"))
    if val.get("duplicate_parent_keys"): out.append(_ev(cfg, "DUPLICATE_PARENT_MATCHES", "%d parent key value(s) occur more than once" % val["duplicate_parent_keys"]))
    return [e for e in out if e]


def apply_validation(info, val, cfg):
    """Fold a data profile into the edge info: data evidence, final score / type, observed cardinality. Classification and validation status stay separate fields."""
    info["data_validation"] = val
    if val.get("status") != "VALIDATED": return info
    conv_used = any(c for c in (info.get("conv") or []))
    de = data_evidence(val, cfg, conv_used)
    score = round(info.get("score", 0) + sum(e["score"] for e in de), 2)
    info["final_evidence"] = list(info.get("evidence", [])) + de; info["final_score"] = score; info["final_type"] = classify(score, cfg)
    info["validated_inferred"] = bool(val.get("high_match") and info["final_type"] in ("STRONG_INFERRED", "WEAK_INFERRED"))
    info["observed_cardinality"] = val.get("observed_cardinality")
    return info


def explain_ranking(ranked):
    """ranked: candidate dicts best-first, each with 'label', 'rank_score' and 'evidence' -> one sentence per runner-up saying why it ranks lower."""
    out = []
    if len(ranked) < 2: return out
    top = ranked[0]; tt = {e["type"]: e["score"] for e in top["evidence"]}
    for o in ranked[1:]:
        ot = {e["type"]: e["score"] for e in o["evidence"]}
        diffs = sorted(((tt.get(k, 0) - ot.get(k, 0), k) for k in set(tt) | set(ot) if tt.get(k, 0) != ot.get(k, 0)), key=lambda x: -abs(x[0]))[:3]
        why = "; ".join("%s %+g" % (k, d) for d, k in diffs) or "equal evidence"
        out.append("%s ranks above %s by %g points (%s)" % (top["label"], o["label"], round(top["rank_score"] - o["rank_score"], 2), why))
    return out
