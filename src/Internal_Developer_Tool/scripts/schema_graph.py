"""Schema relationship graph: table-to-table paths over Oracle foreign keys (and optional column-name inference).

Metadata only (ALL_TABLES / ALL_CONSTRAINTS / ALL_CONS_COLUMNS / ALL_TAB_COLUMNS) - no table rows are read, nothing is
persisted in the database. The graph is a small pure-Python structure (no networkx needed); Oracle access is isolated in
`load_oracle_metadata`, so another database only needs its own loader that returns the same `Meta`.
"""
import os, re, json, time, heapq, threading, shutil, datetime as _dt
from pathlib import Path
import schema_inference as inf
import p6spy_relations as p6
import path_validation as pv

CONFIG_NAME = "relationship_ranking_config.xlsx"
SHEETS = ["RelationshipWeights", "RankingParameters", "ColumnExclusions", "TableExclusions", "ConfigurationMetadata"]
DEFAULTS = {
    "weights": {"FK": 1.0, "CONFIRMED": 1.5, "SQL_OBSERVED": 1.75, "VALIDATED_INFERRED": 2.0, "STRONG_INFERRED": 3.0, "WEAK_INFERRED": 6.0},
    "params": {"HOP_PENALTY": 0.5, "INFERRED_EDGE_PENALTY": 2.0, "MAX_PATHS": 5, "MAX_DEPTH": 10,
               "TIMEOUT_SECONDS": 10, "MAX_TABLES_PER_INFERRED_COLUMN": 40, "MAX_SELECTED_TABLES": 12, "MAX_NEIGHBOURS": 30, **inf.DEFAULT_PARAMS},
    "col_excl": ["CREATED_BY", "CREATED_DATE", "CREATED_ON", "CREATED_TS", "UPDATED_BY", "UPDATED_DATE", "UPDATED_ON", "UPDATED_TS",
                 "MODIFIED_BY", "MODIFIED_DATE", "LAST_UPDATED", "LAST_UPDATE_DATE", "UPDATE_TS", "CREATE_TS", "VERSION", "STATUS",
                 "STATUS_CODE", "ACTIVE_IND", "ACTIVE_FLAG", "DESCRIPTION", "NAME", "COMMENTS", "NOTES", "CODE", "TYPE", "ROW_VERSION"],
    "tab_excl": [],
    "naming": inf.DEFAULT_RULES,
    "inf_weights": inf.DEFAULT_EVIDENCE,
    "conv_rules": inf.DEFAULT_CONV,
    "confirmed": [],
    "rejected": [],
    "p6spy": dict(p6.DEFAULT_SETTINGS),
    "pv_settings": pv.default_settings(),
    "pv_weights": pv.default_weights(),
}
INFERRED_TYPES = ("STRONG_INFERRED", "WEAK_INFERRED", "VALIDATED_INFERRED")
EVIDENCE_TYPES = [e["type"] for e in inf.DEFAULT_EVIDENCE]
_IDENT = re.compile(r"^[A-Za-z][A-Za-z0-9_$#]{0,127}$")


def ident(s):
    s = (s or "").strip()
    if not _IDENT.match(s): raise ValueError("invalid identifier: %r" % s[:40])
    return s.upper()


def qident(s): return '"%s"' % ident(s)


# ---------------------------------------------------------------- ranking configuration (xlsx)
_cfg_lock = threading.RLock()


def cfg_path(base):
    """base is either a directory (the shared default file) or the .xlsx path of one App + DB-schema specific file."""
    b = Path(base)
    return b if b.suffix.lower() == ".xlsx" else b / CONFIG_NAME


_LEGACY_DIR = None          # folder of the old shared relationship_ranking_config.xlsx (set by register); used only to seed a new per-schema file


def scoped_path(apps_root, app, schema):
    """<apps_root>/<App>/DataBase/Oracle/<SCHEMA>/relationship_ranking_config.xlsx - one workbook per application and DB schema."""
    a = re.sub(r"[^A-Za-z0-9_-]", "_", str(app or "").strip())[:60] or "shared"
    root = Path(apps_root)
    try:
        for d in root.iterdir():                                                    # the application folder keeps its own capitalisation (Payor)
            if d.is_dir() and d.name.lower() == a.lower(): a = d.name; break
    except OSError: pass
    return root / a / "DataBase" / "Oracle" / (ident(schema) if schema else "ALL") / CONFIG_NAME


def _migrate_old(old_dir, app, schema, new):
    """Move a file written by the previous version (scripts/relationship_ranking_config/relationship_ranking_config_<app>_<SCHEMA>.xlsx) to its new home."""
    if new.exists() or not old_dir: return
    a = re.sub(r"[^A-Za-z0-9_-]", "_", str(app or "").strip())[:60] or "shared"
    d = Path(old_dir) / "relationship_ranking_config"
    for f in (d.glob("relationship_ranking_config_*_%s.xlsx" % (ident(schema) if schema else "ALL")) if d.is_dir() else []):
        if f.name.lower() == ("relationship_ranking_config_%s_%s.xlsx" % (a, ident(schema) if schema else "ALL")).lower():
            new.parent.mkdir(parents=True, exist_ok=True); shutil.move(str(f), str(new)); return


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
    ws = wb.create_sheet("ColumnNamingRules"); ws.append(["RuleID", "RuleType", "Pattern", "Replacement", "Priority", "Enabled", "Description"])
    for r in cfg.get("naming", []): ws.append([r["id"], r["type"], r["pattern"], r["replacement"], r["priority"], "TRUE" if r["enabled"] else "FALSE", r["description"]])
    ws = wb.create_sheet("InferenceWeights"); ws.append(["EvidenceType", "Score", "Enabled", "Description"])
    for r in cfg.get("inf_weights", []): ws.append([r["type"], r["score"], "TRUE" if r["enabled"] else "FALSE", r["description"]])
    ws = wb.create_sheet("DatatypeConversionRules"); ws.append(["RuleID", "SourceType", "TargetType", "ConversionStrategy", "Enabled", "Penalty", "RequiresValidation", "Description"])
    for r in cfg.get("conv_rules", []): ws.append([r["id"], r["source"], r["target"], r["strategy"], "TRUE" if r["enabled"] else "FALSE", r["penalty"], "TRUE" if r["requires_validation"] else "FALSE", r["description"]])
    ws = wb.create_sheet("ConfirmedRelationships"); ws.append(["RelationshipID", "ParentSchema", "ParentTable", "ParentColumns", "ChildSchema", "ChildTable", "ChildColumns", "ConversionStrategy", "Enabled", "ConfirmedBy", "ConfirmedAt", "Description"])
    for r in cfg.get("confirmed", []):
        ps, pt = r["parent"].split(".", 1); cs, ct = r["child"].split(".", 1)
        ws.append([r["id"], ps, pt, ";".join(r["pcols"]), cs, ct, ";".join(r["ccols"]), r["strategy"], "TRUE" if r["enabled"] else "FALSE", r["by"], r["at"], r["description"]])
    ws = wb.create_sheet("RejectedRelationships"); ws.append(["RelationshipID", "ParentSchema", "ParentTable", "ParentColumns", "ChildSchema", "ChildTable", "ChildColumns", "RejectedBy", "RejectedAt", "Reason"])
    for r in cfg.get("rejected", []):
        ps, pt = r["parent"].split(".", 1); cs, ct = r["child"].split(".", 1)
        ws.append([r["id"], ps, pt, ";".join(r["pcols"]), cs, ct, ";".join(r["ccols"]), r["by"], r["at"], r["reason"]])
    ws = wb.create_sheet("P6SpyIngestion"); ws.append(["Setting", "Value", "Description"])
    p6c = p6.clean_settings(cfg.get("p6spy"))
    for k, v, d in (("AutomaticMonitoring", "TRUE" if p6c["auto"] else "FALSE", "Scan the P6Spy log in the background (default FALSE)"), ("LogDirectory", p6c["log_dir"], "Empty = the application's P6Spy logs folder"),
                    ("LogPattern", p6c["pattern"], "File name or wildcard, e.g. spy.log or spy.log*"), ("ScanIntervalSeconds", p6c["interval"], "Seconds between automatic scans"),
                    ("IncludeSqlObserved", "TRUE" if p6c["include"] else "FALSE", "Use SQL_OBSERVED relationships in pathfinding")): ws.append([k, v, d])
    ws = wb.create_sheet("PathValidationSettings"); ws.append(["Parameter", "Value", "Description"])
    pvs = pv.clean_settings(cfg.get("pv_settings"))
    for k, d, _t, x in pv.SETTINGS: ws.append([k, ("TRUE" if pvs[k] else "FALSE") if isinstance(pvs[k], bool) else pvs[k], x])
    ws = wb.create_sheet("PathValidationWeights"); ws.append(["Metric", "Weight", "Enabled", "Description"])
    for r in pv.clean_weights(cfg.get("pv_weights")): ws.append([r["metric"], r["weight"], "TRUE" if r["enabled"] else "FALSE", r["description"]])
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
        cfg["naming"], cfg["inf_weights"] = _read_inference_sheets(wb)
        cfg["conv_rules"], cfg["confirmed"], cfg["rejected"] = _read_extra_sheets(wb)
        cfg["p6spy"] = dict(p6.DEFAULT_SETTINGS)
        if "P6SpyIngestion" in wb.sheetnames:                                     # optional sheet: workbooks written by an earlier version still load
            kv = {str(r[0]).strip(): r[1] for r in wb["P6SpyIngestion"].iter_rows(min_row=2, values_only=True) if r and r[0]}
            try: cfg["p6spy"] = p6.clean_settings({"auto": kv.get("AutomaticMonitoring", False), "log_dir": kv.get("LogDirectory") or "", "pattern": kv.get("LogPattern") or "spy.log",
                                                   "interval": kv.get("ScanIntervalSeconds", 60), "include": kv.get("IncludeSqlObserved", True)})
            except ValueError: pass
        cfg["pv_settings"], cfg["pv_weights"] = pv.default_settings(), pv.default_weights()
        try:
            if "PathValidationSettings" in wb.sheetnames:                             # optional sheets: workbooks written by an earlier version still load
                cfg["pv_settings"] = pv.clean_settings({str(r[0]).strip(): r[1] for r in wb["PathValidationSettings"].iter_rows(min_row=2, values_only=True) if r and r[0] and r[1] is not None})
            if "PathValidationWeights" in wb.sheetnames:
                cfg["pv_weights"] = pv.clean_weights([{"metric": r[0], "weight": r[1], "enabled": r[2], "description": r[3] or ""} for r in wb["PathValidationWeights"].iter_rows(min_row=2, values_only=True) if r and r[0]])
        except ValueError: pass
        cfg["meta"] = {"version": int(float(meta.get("Version", 1) or 1)), "modified": str(meta.get("LastModified", "")), "by": str(meta.get("ModifiedBy", ""))}
        return cfg
    finally:
        wb.close()


def _truthy(v): return v if isinstance(v, bool) else str(v).strip().upper() in ("TRUE", "1", "YES", "Y")


def _read_inference_sheets(wb):
    """The two inference sheets are optional, so a workbook written by an earlier version still loads (defaults are used)."""
    rows = lambda n: [r for r in wb[n].iter_rows(min_row=2, values_only=True) if r and r[0] is not None and str(r[0]).strip()] if n in wb.sheetnames else None
    nr, er = rows("ColumnNamingRules"), rows("InferenceWeights")
    naming = copy_list(DEFAULTS["naming"])
    if nr is not None:
        naming, _errs = inf.validate_rules([{"id": r[0], "type": r[1], "pattern": r[2], "replacement": r[3], "priority": r[4], "enabled": _truthy(r[5]) if len(r) > 5 and r[5] is not None else True,
                                             "description": r[6] if len(r) > 6 else ""} for r in nr])
    ev = {e["type"]: dict(e) for e in DEFAULTS["inf_weights"]}
    for r in er or []:
        k = str(r[0]).strip().upper()
        if k == "HIGH_DATA_MATCH": k = "HIGH_MATCH_COVERAGE"            # name used before cross-datatype validation existed
        if k in ev:
            try: ev[k]["score"] = float(r[1])
            except Exception: pass
            if len(r) > 2 and r[2] is not None: ev[k]["enabled"] = _truthy(r[2])
            if len(r) > 3 and r[3]: ev[k]["description"] = str(r[3])
    return naming, [ev[t] for t in EVIDENCE_TYPES]


def _read_extra_sheets(wb):
    """DatatypeConversionRules / ConfirmedRelationships / RejectedRelationships: optional, so older workbooks still load."""
    rows = lambda n: [r for r in wb[n].iter_rows(min_row=2, values_only=True) if r and r[0] is not None and str(r[0]).strip()] if n in wb.sheetnames else None
    g = lambda r, i: r[i] if len(r) > i else None
    cr = rows("DatatypeConversionRules")
    conv = copy_list(DEFAULTS["conv_rules"])
    if cr is not None:
        conv, _e = inf.validate_conv_rules([{"id": r[0], "source": g(r, 1), "target": g(r, 2), "strategy": g(r, 3), "enabled": _truthy(g(r, 4)) if g(r, 4) is not None else True,
                                             "penalty": g(r, 5) or 0, "requires_validation": _truthy(g(r, 6)) if g(r, 6) is not None else False, "description": g(r, 7) or ""} for r in cr])
    def rel(rs, kind):
        out = []
        for r in rs or []:
            try:
                d = {"id": str(r[0]), "parent": "%s.%s" % (g(r, 1), g(r, 2)), "pcols": _cols_in(g(r, 3)), "child": "%s.%s" % (g(r, 4), g(r, 5)), "ccols": _cols_in(g(r, 6))}
                if kind == "confirmed": d.update(strategy=g(r, 7) or "DIRECT", enabled=_truthy(g(r, 8)) if g(r, 8) is not None else True, by=g(r, 9) or "", at=str(g(r, 10) or ""), description=g(r, 11) or "")
                else: d.update(by=g(r, 7) or "", at=str(g(r, 8) or ""), reason=g(r, 9) or "")
                out.append(d)
            except Exception: pass
        return validate_relationships(out, kind)[0]                      # rows that no longer pass the shape check are dropped, not trusted
    return conv, rel(rows("ConfirmedRelationships"), "confirmed"), rel(rows("RejectedRelationships"), "rejected")


def _cols_in(v): return [x.strip().upper() for x in str(v or "").split(";") if x.strip()]


def validate_relationships(rows, kind):
    """Shape check of confirmed / rejected relationship rows (no database needed): identifiers, column counts, known strategy, unique id. -> (clean, errors)"""
    out, errs, ids = [], [], set()
    for n, r in enumerate(rows or [], 1):
        try:
            parent, child = [str(r[k]).strip().upper() for k in ("parent", "child")]
            pc, cc = [[str(x).strip().upper() for x in r[k]] for k in ("pcols", "ccols")]
            for t in (parent, child):
                o, _, tn = t.partition(".")
                if not (_IDENT.match(o) and _IDENT.match(tn)): raise ValueError("table must be SCHEMA.TABLE")
            if not pc or len(pc) != len(cc) or not all(_IDENT.match(x) for x in pc + cc): raise ValueError("column lists must be valid, non-empty and of equal length")
            rid = str(r.get("id") or inf.rel_id(parent, pc, child, cc)).upper()
            if rid in ids: raise ValueError("duplicate relationship")
            ids.add(rid)
            row = {"id": rid, "parent": parent, "pcols": pc, "child": child, "ccols": cc, "by": str(r.get("by", ""))[:60], "at": str(r.get("at", ""))[:30]}
            if kind == "confirmed":
                st = str(r.get("strategy", "DIRECT")).strip().upper()
                if st not in inf.STRATEGIES: raise ValueError("unsupported conversion strategy %s" % st)
                row.update(strategy=st, enabled=_truthy(r.get("enabled", True)), description=str(r.get("description", "") or "")[:200])
            else: row["reason"] = str(r.get("reason", "") or "")[:200]
            out.append(row)
        except (KeyError, ValueError, TypeError) as e: errs.append("%s relationship %d: %s" % (kind, n, e))
    return out, errs


def copy_list(rows): return [dict(r) for r in rows]


def _copy_defaults():
    return {"weights": dict(DEFAULTS["weights"]), "params": dict(DEFAULTS["params"]), "col_excl": list(DEFAULTS["col_excl"]), "tab_excl": list(DEFAULTS["tab_excl"]),
            "naming": copy_list(DEFAULTS["naming"]), "inf_weights": copy_list(DEFAULTS["inf_weights"]), "conv_rules": copy_list(DEFAULTS["conv_rules"]), "confirmed": [], "rejected": [], "p6spy": dict(p6.DEFAULT_SETTINGS), "pv_settings": pv.default_settings(), "pv_weights": pv.default_weights()}


def load_config(base):
    p = cfg_path(base)
    with _cfg_lock:
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            d, legacy = _copy_defaults(), Path(_LEGACY_DIR or ".") / CONFIG_NAME
            if _LEGACY_DIR and p.parent.parent.name == "Oracle" and legacy.exists():          # first use of an App/schema file: start from the previous shared tuning
                try:
                    d = _read_cfg(legacy); sch = p.parent.name.upper()
                    for k in ("confirmed", "rejected"): d[k] = [r for r in d[k] if r["parent"].split(".")[0] == sch and r["child"].split(".")[0] == sch]
                except Exception: d = _copy_defaults()
            _write_cfg(p, d, 1)
        try:
            return _read_cfg(p)
        except Exception:
            d = _copy_defaults(); d["meta"] = {"version": 0, "modified": "", "by": "defaults (config file unreadable)"}
            return d


def save_config(base, cfg, who="DWB"):
    """Validate, back up the current file, bump the version, write atomically."""
    p = cfg_path(base)
    clean = {"weights": {}, "params": {}, "col_excl": [], "tab_excl": []}
    cur0 = load_config(base) if p.exists() else _copy_defaults()                             # a tab saves only its own section: the others keep their current values
    cfg = dict({k: cur0[k] for k in ("weights", "params", "col_excl", "tab_excl", "p6spy", "pv_settings", "pv_weights")}, **cfg)
    for k, v in (cfg.get("weights") or {}).items(): clean["weights"][str(k).strip().upper()] = _num(v, k)
    for k, v in (cfg.get("params") or {}).items(): clean["params"][str(k).strip().upper()] = _num(v, k)
    for k in DEFAULTS["weights"]: clean["weights"].setdefault(k, DEFAULTS["weights"][k])
    for k in DEFAULTS["params"]: clean["params"].setdefault(k, DEFAULTS["params"][k])
    for k in ("col_excl", "tab_excl"):
        clean[k] = sorted({str(x).strip().upper() for x in (cfg.get(k) or []) if str(x).strip()})
    cur = load_config(base) if cfg_path(base).exists() else _copy_defaults()          # a request that leaves the naming rules / evidence weights out keeps the current ones
    clean["naming"], errs = inf.validate_rules(cfg["naming"] if "naming" in cfg else cur["naming"])
    if errs: raise ValueError("Column naming rules: " + "; ".join(errs))
    ev = {e["type"]: dict(e) for e in DEFAULTS["inf_weights"]}
    for r in (cfg["inf_weights"] if "inf_weights" in cfg else cur["inf_weights"]):
        k = str(r.get("type", "")).strip().upper()
        if k not in ev: raise ValueError("unknown evidence type: %s" % k)
        ev[k].update(score=_score(r.get("score", 0), k), enabled=_truthy(r.get("enabled", True)), description=str(r.get("description", ev[k]["description"]))[:200])
    clean["inf_weights"] = [ev[t] for t in EVIDENCE_TYPES]
    clean["p6spy"] = p6.clean_settings(cfg.get("p6spy"))
    clean["pv_settings"] = pv.clean_settings(cfg.get("pv_settings"))
    clean["pv_weights"] = pv.clean_weights(cfg.get("pv_weights"))
    clean["conv_rules"], errs = inf.validate_conv_rules(cfg["conv_rules"] if "conv_rules" in cfg else cur["conv_rules"])
    if errs: raise ValueError("Datatype conversion rules: " + "; ".join(errs))
    for kind in ("confirmed", "rejected"):                                                   # managed through confirm_relationship / reject_relationship; a plain config save keeps them
        clean[kind], errs = validate_relationships(cfg[kind] if kind in cfg else cur[kind], kind)
        if errs: raise ValueError("; ".join(errs))
    if clean["params"].get("WEAK_INFERENCE_THRESHOLD", 0) > clean["params"].get("STRONG_INFERENCE_THRESHOLD", 0): raise ValueError("WEAK_INFERENCE_THRESHOLD must not exceed STRONG_INFERENCE_THRESHOLD")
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


def _score(v, k):
    try: f = float(v)
    except Exception: raise ValueError("%s must be a number" % k)
    if not -1000 <= f <= 1000: raise ValueError("%s out of range" % k)
    return int(f) if f == int(f) else f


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
    def __init__(self): self.tables, self.fks, self.cols, self.pks, self.keys, self.colinfo = set(), [], {}, {}, {}, {}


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
    cur.execute("""SELECT table_name, column_name, data_type, data_length, data_precision, data_scale, nullable
                   FROM all_tab_columns WHERE owner = :o ORDER BY table_name, column_id""", {"o": schema})
    for t, c, dt, ln, pr, sc, nl in cur.fetchall():
        t = "%s.%s" % (schema, t)
        m.cols.setdefault(t, {})[c] = dt; m.colinfo.setdefault(t, {})[c] = {"type": dt, "length": ln, "precision": pr, "scale": sc, "nullable": nl == "Y"}
    cur.execute("""SELECT k.constraint_name, k.table_name, k.constraint_type, cc.column_name FROM all_constraints k JOIN all_cons_columns cc
                   ON cc.constraint_name = k.constraint_name AND cc.owner = k.owner
                   WHERE k.owner = :o AND k.constraint_type IN ('P', 'U') ORDER BY k.constraint_name, cc.position""", {"o": schema})
    ks = {}
    for cn, t, ty, c in cur.fetchall(): ks.setdefault((cn, "%s.%s" % (schema, t), ty), []).append(c)
    for (cn, t, ty), cl in ks.items():                                      # composite keys stay together: a column of a composite key is not unique alone
        m.keys.setdefault(t, []).append((tuple(cl), ty))
        if ty == "P": m.pks.setdefault(t, set()).update(cl)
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
        if not meta.keys and meta.pks: meta.keys = {t: [(tuple(sorted(c)), "P")] for t, c in meta.pks.items()}
        self.meta_keys = meta.keys
        rules = cfg.get("naming", [])
        self.meta = meta
        self.rules = rules; self.obs_rev = None; self.obs_stats = None; self._obs_lock = threading.RLock(); self._obs_attached, self._obs_nodes = [], set()
        self.paths = {}                                            # discovered paths by path_id (exact edges for Validate Path); dropped with the graph
        self.validation = {}                                       # data profiles by relationship id (dropped whenever the graph is rebuilt)
        fk_maps = set()
        for name, a, b, ac, bc in meta.fks:
            if a == b or not ok(a) or not ok(b): continue
            card, basis = inf.cardinality(meta, b, bc, a, ac, declared=True)
            self._add(a, b, "FK", ac, bc, name, {"evidence": [{"type": "DECLARED_FK", "score": None, "note": "Foreign key constraint " + name}],
                                                 "norm_a": [inf.normalize_column(c, rules) for c in ac], "norm_b": [inf.normalize_column(c, rules) for c in bc],
                                                 "cardinality": card, "cardinality_basis": basis, "rel_id": inf.rel_id(b, bc, a, ac), "origin": "ORACLE_FK",
                                                 "a_types": [inf.colinfo(meta, a, c).get("type") for c in ac], "b_types": [inf.colinfo(meta, b, c).get("type") for c in bc]})
            fk_maps.add((a, b, tuple(ac), tuple(bc)))
        self.fk_count = len(self.edges)
        # user-confirmed relationships (ConfirmedRelationships sheet): their own edge type, never presented as an Oracle FK
        have, self.invalid_confirmed, conf_ids = set(fk_maps), [], set()
        for r in cfg.get("confirmed", []):
            if not r.get("enabled", True): continue
            err = check_mapping(self, r["parent"], r["pcols"], r["child"], r["ccols"], r["strategy"])
            if err: self.invalid_confirmed.append({"id": r["id"], "error": err}); continue
            k = (r["child"], r["parent"], tuple(r["ccols"]), tuple(r["pcols"]))
            if k in fk_maps: continue                                              # the same mapping is already a declared FK, which takes precedence
            card, basis = inf.cardinality(meta, r["parent"], r["pcols"], r["child"], r["ccols"])
            conv = conv_for_strategy(r["strategy"], [inf.colinfo(meta, r["parent"], c).get("type") for c in r["pcols"]], [inf.colinfo(meta, r["child"], c).get("type") for c in r["ccols"]])
            self._add(r["child"], r["parent"], "CONFIRMED", r["ccols"], r["pcols"], "confirmed:" + r["id"],
                      {"evidence": [{"type": "USER_CONFIRMED", "score": None, "note": "Confirmed by %s%s" % (r.get("by") or "a user", " on " + r["at"] if r.get("at") else "")}],
                       "norm_a": [inf.normalize_column(c, rules) for c in r["ccols"]], "norm_b": [inf.normalize_column(c, rules) for c in r["pcols"]],
                       "cardinality": card, "cardinality_basis": "INFERRED_METADATA" if card != "UNKNOWN" else "UNKNOWN", "rel_id": r["id"], "origin": "USER_CONFIRMED",
                       "conv": conv, "conversion_strategy": r["strategy"], "confirmed_by": r.get("by"), "confirmed_at": r.get("at"), "description": r.get("description", ""),
                       "a_types": [inf.colinfo(meta, r["child"], c).get("type") for c in r["ccols"]], "b_types": [inf.colinfo(meta, r["parent"], c).get("type") for c in r["pcols"]]})
            have.add(k); conf_ids.add(r["id"])
        rej = {r["id"] for r in cfg.get("rejected", [])}
        # inferred relationships: candidates from an inverted index of normalized names (cross-datatype ones included), scored with the configured evidence weights
        cands, _norm = inf.generate_candidates(meta, cfg, rules)
        scored, nrej, suppressed = [], 0, 0
        for c in cands:
            k = (c["child"], c["parent"], tuple(c["ccols"]), tuple(c["pcols"]))
            if k in have: continue                                                  # already an FK / confirmed edge with this exact mapping
            rid = inf.rel_id(c["parent"], c["pcols"], c["child"], c["ccols"])
            if rid in rej: suppressed += 1; continue                                # the user rejected this mapping
            sc = inf.score_candidate(c, meta, cfg, rules)
            if not sc or sc["type"] == "REJECTED": nrej += 1; continue
            sc["rel_id"] = rid; scored.append(sc)
        per, cap = {}, int(cfg["params"].get("MAX_CANDIDATES_PER_TABLE_PAIR", 5))
        scored.sort(key=lambda c: (-c["score"], c["rel_id"]))
        margin = cfg["params"].get("AMBIGUITY_MARGIN", 15); kept = []
        for sc in scored:                                                           # keep the best few mappings per table pair, never just the closest name match
            pk = frozenset((sc["parent"], sc["child"]))
            if len(per.setdefault(pk, [])) >= cap: continue
            per[pk].append(sc); kept.append(sc)
        for sc in kept:
            grp = per[frozenset((sc["parent"], sc["child"]))]
            card, basis = inf.cardinality(meta, sc["parent"], sc["pcols"], sc["child"], sc["ccols"])
            self._add(sc["child"], sc["parent"], sc["type"], sc["ccols"], sc["pcols"], "inferred:" + ",".join(sc["pcols"]),
                      {"score": sc["score"], "evidence": sc["evidence"], "norm_a": sc["norm_child"], "norm_b": sc["norm_parent"], "cardinality": card, "cardinality_basis": basis,
                       "ambiguous_direction": sc["ambiguous"], "parent_key": sc["parent_key"], "rel_id": sc["rel_id"], "origin": "INFERRED", "datatype_class": sc["datatype_class"],
                       "conv": sc["conv"], "requires_validation": sc["requires_validation"], "conversion_ambiguous": sc["conversion_ambiguous"],
                       "a_types": sc["ctypes"], "b_types": sc["ptypes"], "competing": len(grp) - 1,
                       "ambiguous": len(grp) > 1 and any(o is not sc and abs(o["score"] - sc["score"]) <= margin for o in grp)})
        self.bridges = sorted(inf.bridge_tables(meta, [e for e in self.edges if e["type"] == "FK"]))
        self.stats = {"tables": len(self.nodes), "fk_edges": self.fk_count, "confirmed_edges": sum(1 for e in self.edges if e["type"] == "CONFIRMED"),
                      "inferred_edges": sum(1 for e in self.edges if e["type"] in INFERRED_TYPES),
                      "strong_inferred": sum(1 for e in self.edges if e["type"] == "STRONG_INFERRED"), "weak_inferred": sum(1 for e in self.edges if e["type"] == "WEAK_INFERRED"),
                      "cross_datatype_edges": sum(1 for e in self.edges if (e["info"] or {}).get("datatype_class") == "CONVERTIBLE"),
                      "rejected_candidates": nrej, "user_rejected_suppressed": suppressed, "invalid_confirmed": len(self.invalid_confirmed), "bridge_tables": len(self.bridges),
                      "components": self._components(), "built": self.built}
        self.timings = {"candidates": len(cands)}

    def _add(self, a, b, kind, ac, bc, name, info=None):
        e = {"id": len(self.edges), "a": a, "b": b, "type": kind, "acols": list(ac), "bcols": list(bc), "name": name, "info": info or {}}
        self.edges.append(e); self.adj.setdefault(a, []).append(e); self.adj.setdefault(b, []).append(e)

    def _components(self):
        seen, n = {}, 0
        for s in self.nodes:
            if s in seen: continue
            n += 1; st = [s]; seen[s] = n
            while st:
                u = st.pop()
                for e in self.adj.get(u, ()):
                    v = e["b"] if e["a"] == u else e["a"]
                    if v not in seen: seen[v] = n; st.append(v)
        self.comp = seen                                           # published only when complete
        return n

    def mapping_index(self):
        return {(e["a"], e["b"], tuple(e["acols"]), tuple(e["bcols"])): e for e in self.edges if e["type"] in ("FK", "CONFIRMED")}

    def set_observed(self, specs, rev, counts=None):
        """Replace the SQL_OBSERVED edges (and the P6Spy evidence attached to FK / confirmed edges) with `specs`. The new adjacency is built aside and swapped in
        in one step, so a concurrent search sees either the old or the new graph, never a half-updated one; only the tables involved are touched."""
        with self._obs_lock:
            for e in self._obs_attached: (e.get("info") or {}).pop("observed", None)
            used = {e["id"] for e in self.edges}; new, attached = [], []
            for m in specs:
                obs = {"source": "P6SPY", "first_seen": m["first"], "last_seen": m["last"], "exec_count": m["exec"], "patterns": m["patterns"], "validation": "VALIDATED",
                       "join_types": m["join_types"], "ambiguous_direction": m["ambiguous_direction"]}
                if m["attach_to"] is not None:
                    m["attach_to"].setdefault("info", {})["observed"] = obs; attached.append(m["attach_to"]); continue
                eid = 10 ** 9 + int(m["keys"][0][:8], 16)
                while eid in used: eid += 1
                used.add(eid)
                child, parent = m["child"], m["parent"]
                info = {"evidence": [{"type": "SQL_OBSERVED", "score": None, "note": "Observed in P6Spy SQL: %d execution(s) of %d distinct statement(s)" % (m["exec"], m["patterns"])}],
                        "norm_a": [inf.normalize_column(c, self.rules or []) for c in m["ccols"]], "norm_b": [inf.normalize_column(c, self.rules or []) for c in m["pcols"]],
                        "cardinality": m["cardinality"], "cardinality_basis": m["cardinality_basis"], "ambiguous_direction": m["ambiguous_direction"], "rel_id": m["rel_id"], "origin": "P6SPY",
                        "a_types": [inf.colinfo(self.meta, child, c).get("type") for c in m["ccols"]], "b_types": [inf.colinfo(self.meta, parent, c).get("type") for c in m["pcols"]],
                        "observed": obs, "obs_tpl": {"child": m["ctpl"], "parent": m["ptpl"]}}
                new.append({"id": eid, "a": child, "b": parent, "type": "SQL_OBSERVED", "acols": list(m["ccols"]), "bcols": list(m["pcols"]), "name": "sql:" + m["keys"][0][:8], "info": info})
            touched = {n for e in new for n in (e["a"], e["b"])} | self._obs_nodes
            adj = dict(self.adj)
            for n in touched: adj[n] = [e for e in self.adj.get(n, ()) if e["type"] != "SQL_OBSERVED"]
            for e in new: adj.setdefault(e["a"], []).append(e); adj.setdefault(e["b"], []).append(e)
            changed = {x["id"] for x in self.edges if x["type"] == "SQL_OBSERVED"} != {x["id"] for x in new} or touched != self._obs_nodes
            self.edges = [e for e in self.edges if e["type"] != "SQL_OBSERVED"] + new
            self.adj = adj
            self._obs_attached, self._obs_nodes, self.obs_rev = attached, {n for e in new for n in (e["a"], e["b"])}, rev
            if changed: self.stats["components"] = self._components()
            self.obs_stats = dict(counts or {}, observed_edges=len(new), observed_attached=len(attached))
            self.stats.update(observed_edges=len(new), observed_attached=len(attached))

    # ---- path search
    def etype(self, e):
        """The type used for ranking: an inferred edge whose data profile showed high coverage counts as VALIDATED_INFERRED (the stored type is unchanged)."""
        t, v = e["type"], self.validation.get((e.get("info") or {}).get("rel_id"))
        return "VALIDATED_INFERRED" if t in ("STRONG_INFERRED", "WEAK_INFERRED") and v and v.get("status") == "VALIDATED" and v.get("high_match") else t

    def cost(self, e, cfg, inferred):
        p, w = cfg["params"], cfg["weights"]; t = self.etype(e)
        return w.get(t, 1.0) + p["HOP_PENALTY"] + (p["INFERRED_EDGE_PENALTY"] if t in INFERRED_TYPES else 0.0)

    @staticmethod
    def edge_ok(e, inferred, confirmed=True, observed=True):
        t = e["type"]
        return t == "FK" or (t == "CONFIRMED" and confirmed) or (t == "SQL_OBSERVED" and observed) or (t in INFERRED_TYPES and inferred)

    def k_paths(self, src, dst, cfg, inferred, k, depth, deadline, confirmed=True):
        """K cheapest simple paths. A* over partial paths with the exact remaining cost (reverse Dijkstra) as the heuristic, and each table expanded
        at most 2k times, so the search stays near the best paths even in a graph with 100k+ inferred edges. -> (paths, status)"""
        obs = _obs_on(cfg); cc = {}
        def cost(e):
            c = cc.get(e["id"])
            if c is None: c = cc[e["id"]] = self.cost(e, cfg, inferred)
            return c
        h, q = {dst: 0.0}, [(0.0, dst)]
        while q:
            d, u = heapq.heappop(q)
            if d > h.get(u, 1e18): continue
            for e in self.adj.get(u, ()):
                if not self.edge_ok(e, inferred, confirmed, obs): continue
                v = e["b"] if e["a"] == u else e["a"]; nd = d + cost(e)
                if nd < h.get(v, 1e18): h[v] = nd; heapq.heappush(q, (nd, v))
            if time.time() > deadline: return [], "TIMEOUT"
        if src not in h: return [], "OK"
        heap, out, n, pops, cap = [(h[src], 0, 0.0, [src], [])], [], 1, {}, max(2 * k, 4)
        while heap:
            if time.time() > deadline: return out, "TIMEOUT"
            _f, _, c, nodes, es = heapq.heappop(heap)
            u = nodes[-1]
            if u == dst:
                out.append((nodes, es))
                if len(out) >= k: return out, ("OK" if not heap else "LIMIT_REACHED")
                continue
            pops[u] = pops.get(u, 0) + 1
            if pops[u] > cap or len(es) >= depth: continue
            for e in self.adj.get(u, ()):
                if not self.edge_ok(e, inferred, confirmed, obs): continue
                v = e["b"] if e["a"] == u else e["a"]
                if v in nodes or v not in h: continue
                n += 1; nc = c + cost(e)
                heapq.heappush(heap, (nc + h[v], n, nc, nodes + [v], es + [e]))
        return out, "OK"

    def score(self, es, cfg):
        p, w = cfg["params"], cfg["weights"]
        sw = sum(w.get(self.etype(e), 1.0) for e in es); hp = len(es) * p["HOP_PENALTY"]
        n_inf = sum(1 for e in es if self.etype(e) in INFERRED_TYPES); ip = n_inf * p["INFERRED_EDGE_PENALTY"]
        return {"total": round(sw + hp + ip, 4), "edge_weights": round(sw, 4), "hop_penalty": round(hp, 4), "inferred_penalty": round(ip, 4),
                "hops": len(es), "inferred_edges": n_inf, "confirmed_edges": sum(1 for e in es if e["type"] == "CONFIRMED")}


def join_condition(e, qa, qb, quote=True, version=None):
    """ON condition for edge e (a = child side, b = parent side); qa / qb are the aliases. A converted column is wrapped with its predefined strategy only."""
    q = qident if quote else (lambda x: x)
    convs, parts = (e.get("info") or {}).get("conv") or [], []
    ot = (e.get("info") or {}).get("obs_tpl")                                  # SQL_OBSERVED: the conversions exactly as they appear in the application SQL
    for i, (x, y) in enumerate(zip(e["acols"], e["bcols"])):
        c = convs[i] if i < len(convs) else None
        ce, pe = "%s.%s" % (qa, q(x)), "%s.%s" % (qb, q(y))
        if c and c["side"] == "child": ce = inf.render_conv(c["strategy"], ce, version)
        if c and c["side"] == "parent": pe = inf.render_conv(c["strategy"], pe, version)
        if ot: ce, pe = ot["child"][i].replace("{}", ce), ot["parent"][i].replace("{}", pe)
        parts.append("%s = %s" % (pe, ce))
    return " AND ".join(parts)


def _obs_on(cfg): return bool((cfg.get("p6spy") or {}).get("include", True))


def join_text(e): return join_condition(e, e["a"], e["b"], quote=False)


def _register_path(graph, nodes, es):
    """Remember the exact edges of a discovered path under its stable id, so path validation uses them and never rediscovers or substitutes edges."""
    schema = nodes[0].split(".", 1)[0] if nodes else ""
    pid = pv.path_fingerprint(es, schema)
    graph.paths[pid] = {"tables": list(nodes), "edges": list(es), "schema": schema}
    while len(graph.paths) > 3000: graph.paths.pop(next(iter(graph.paths)))
    return pid


def _edge_out(e):
    t = e["type"]
    out = {"id": e["id"], "from": e["a"], "to": e["b"], "type": t, "label": ", ".join(e["acols"]) + " → " + ", ".join(e["bcols"]),
           "kind": "confirmed" if t == "CONFIRMED" else "observed" if t == "SQL_OBSERVED" else "inferred" if t in INFERRED_TYPES else "", "name": e["name"], "a_cols": e["acols"], "b_cols": e["bcols"], "join": join_text(e)}
    out.update(e.get("info") or {})
    return out


def build_sql(order, es):
    """Oracle JOIN over tables in `order` (connected through edges `es`); text only, never executed. A cross-datatype join carries its explicit conversion strategy."""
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
            on = join_condition(e, al[e["a"]], al[e["b"]])
            info, notes = e.get("info") or {}, []
            if e["type"] == "CONFIRMED": notes.append("-- relationship confirmed by %s (not an Oracle foreign key)" % (info.get("confirmed_by") or "a user"))
            elif e["type"] != "FK": notes.append("-- inferred relationship (%s, score %s, %s) - verify before relying on it" % (e["type"], info.get("score"), info.get("cardinality", "UNKNOWN")))
            for c in {(c["strategy"], c["side"]) for c in info.get("conv") or [] if c}:
                notes.append("-- conversion %s on the %s column: %s" % (c[0], c[1].upper(), inf.STRATEGIES[c[0]]) + (" Oracle 12.2+ syntax; older versions need the REGEXP_LIKE form." if c[0] == "SAFE_TO_NUMBER" else ""))
            if info.get("conversion_ambiguous"): notes.append("-- AMBIGUOUS: another conversion (the other direction) is also possible - confirm the relationship with an explicit strategy before using this join")
            parts.append("%sJOIN %s %s ON %s" % ("".join(n + "\n" for n in notes), _qn(new), al[new], on))
            done.add(new); pend.remove(e); prog = True
        if not prog: break
    return "\n".join(parts) + "\n"


def _qn(t): o, n = t.split(".", 1); return "%s.%s" % (qident(o), qident(n))


def find(graph, tables, cfg, inferred=False, max_paths=None, depth=None, timeout=None, confirmed=None):
    p = cfg["params"]
    confirmed = bool(p.get("INCLUDE_CONFIRMED_IN_PATHS", 1)) if confirmed is None else bool(confirmed)
    k = max(1, min(int(max_paths or p["MAX_PATHS"]), 50)); depth = max(1, min(int(depth or p["MAX_DEPTH"]), 30))
    timeout = max(1, min(float(timeout or p["TIMEOUT_SECONDS"]), 120)); deadline = time.time() + timeout
    terms = []
    for t in tables:
        t = t.upper()
        if t not in graph.adj: raise ValueError("table not found in graph: " + t)
        if t not in terms: terms.append(t)
    if len(terms) < 2: raise ValueError("select at least two tables")
    if len(terms) > int(p["MAX_SELECTED_TABLES"]): raise ValueError("too many tables (max %d)" % int(p["MAX_SELECTED_TABLES"]))
    res = {"selected": terms, "approximate": len(terms) > 2, "inferred": bool(inferred), "confirmed": confirmed, "paths": [], "status": "OK", "groups": []}
    if len(terms) == 2:
        paths, st = graph.k_paths(terms[0], terms[1], cfg, inferred, k, depth, deadline, confirmed)
        if not paths:
            res["status"] = st if st == "TIMEOUT" else "NO_CONNECTION"
            res["message"] = "No relationship found within %d hops%s." % (depth, "" if inferred else " using foreign keys only - try including inferred relationships")
            return res
        res["status"] = st
        ranked = sorted(((graph.score(es, cfg), nodes, es) for nodes, es in paths), key=lambda x: (x[0]["total"], x[0]["hops"], x[0]["inferred_edges"], [e["id"] for e in x[2]]))
        for i, (sc, nodes, es) in enumerate(ranked):
            res["paths"].append({"rank": i + 1, "score": sc, "tables": nodes, "edges": [_edge_out(e) for e in es], "sql": build_sql(nodes, es), "path_id": _register_path(graph, nodes, es)})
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
                    paths, st = graph.k_paths(grp[i], grp[j], cfg, inferred, 1, depth, deadline, confirmed)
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
            res["paths"].append({"rank": len(res["paths"]) + 1, "score": sc, "tables": ns, "edges": [_edge_out(e) for e in es], "sql": build_sql(ns, es), "approximate": True, "path_id": _register_path(graph, ns, es)})
    seen_e, ns = {}, []
    for pth in res["paths"]:
        for e in pth["edges"]: seen_e[e["id"]] = e
        for t in pth["tables"]:
            if t not in ns: ns.append(t)
    res["edges"] = list(seen_e.values())
    res["nodes"], res["root"] = _view_nodes(graph, ns, res["edges"], terms[0], set(terms))
    br = set(graph.bridges)
    for pth in res["paths"]:                                    # A <- B -> C where B is a bridge table: possible many-to-many between A and C
        es = pth["edges"]
        pth["many_to_many_via"] = sorted({es[i]["from"] for i in range(len(es) - 1) if es[i]["from"] == es[i + 1]["from"] and es[i]["from"] in br})
    return res


def _validate_edges(graph, edges, cfg, conn, force=False):
    """Profile inferred edges (strongest metadata evidence first) within the configured limits; a profile is kept by relationship id until the graph is rebuilt."""
    p = cfg["params"]; cap = int(p.get("MAX_CANDIDATES_VALIDATED", 20)); budget = time.time() + float(p.get("MAX_VALIDATION_SECONDS", 60)); minsc = p.get("MIN_SCORE_TO_VALIDATE", 20)
    done = 0
    for e in sorted(edges, key=lambda e: (-((e.get("info") or {}).get("score") or 0), e["id"])):
        rid = (e.get("info") or {}).get("rel_id")
        if e["type"] not in INFERRED_TYPES or not rid: continue
        old = graph.validation.get(rid)
        if old and old.get("status") == "VALIDATED" and not force: continue
        if done >= cap: graph.validation[rid] = {"status": "SKIPPED", "note": "candidate limit (%d) reached" % cap}; continue
        if ((e.get("info") or {}).get("score") or 0) < minsc: graph.validation[rid] = {"status": "SKIPPED", "note": "evidence score below %s" % minsc}; continue
        if time.time() > budget: graph.validation[rid] = {"status": "SKIPPED", "note": "validation time budget used up"}; continue
        graph.validation[rid] = inf.validate_data(conn, e, cfg); done += 1


def validate_result(graph, res, cfg, conn):
    """Optional: profile the inferred edges of a result against real data (bounded, read-only)."""
    ids = {o["id"] for o in res["edges"] if o["type"] in INFERRED_TYPES}
    _validate_edges(graph, [graph.edges[i] for i in ids], cfg, conn)
    for coll in [res["edges"]] + [p["edges"] for p in res["paths"]]:
        for o in coll:
            v = graph.validation.get(o.get("rel_id"))
            if v and o["type"] in INFERRED_TYPES: inf.apply_validation(o, v, cfg)
    res["data_validation"] = {"requested": True, "validated": sum(1 for i in ids if graph.validation.get(graph.edges[i]["info"].get("rel_id"), {}).get("status") == "VALIDATED")}
    return res


# ---------------------------------------------------------------- confirmed / rejected relationships, candidate comparison
def conv_for_strategy(strategy, ptypes, ctypes):
    """The explicit per-column conversion of a chosen strategy: SAFE_TO_NUMBER converts the character-typed side, TO_CHAR the number-typed side."""
    out = []
    for pt, ct in zip(ptypes, ctypes):
        fp, fc = inf._fam(pt), inf._fam(ct)
        if strategy == "DIRECT": out.append(None)
        elif strategy == "SAFE_TO_NUMBER": out.append({"strategy": strategy, "side": "parent" if fp == "CHAR" else "child", "rule_id": None, "penalty": 0, "requires_validation": False})
        elif strategy == "TO_CHAR": out.append({"strategy": strategy, "side": "parent" if fp == "NUM" else "child", "rule_id": None, "penalty": 0, "requires_validation": False})
        else: raise ValueError("unsupported conversion strategy: %s" % strategy)
    return out


def check_mapping(graph, parent, pcols, child, ccols, strategy):
    """Does this mapping exist in the schema and does the strategy fit the datatypes? -> error text or None."""
    m = graph.meta
    for t in (parent, child):
        if t not in m.tables: return "table %s does not exist" % t
    if not pcols or len(pcols) != len(ccols): return "the column mappings are incomplete"
    for t, cs in ((parent, pcols), (child, ccols)):
        for c in cs:
            if c not in (m.cols.get(t) or {}): return "column %s.%s does not exist" % (t, c)
    if strategy not in inf.STRATEGIES: return "unsupported conversion strategy %s" % strategy
    for a, b in zip(pcols, ccols):
        fp, fc = inf._fam(inf.colinfo(m, parent, a).get("type")), inf._fam(inf.colinfo(m, child, b).get("type"))
        ok = {"DIRECT": fp == fc and fp != "LOB", "SAFE_TO_NUMBER": {fp, fc} == {"CHAR", "NUM"}, "TO_CHAR": {fp, fc} == {"CHAR", "NUM"}}[strategy]
        if not ok: return "strategy %s does not fit the datatypes of %s.%s and %s.%s" % (strategy, parent, a, child, b)
    return None


def _user():
    try:
        import getpass; return getpass.getuser()
    except Exception: return "user"


def confirm_relationship(base, graph, parent, pcols, child, ccols, strategy="DIRECT", description="", edit_id=None):
    """Add / replace a confirmed relationship in the workbook (atomic, versioned, backed up through save_config)."""
    parent, child = parent.upper(), child.upper(); pcols = [c.upper() for c in pcols]; ccols = [c.upper() for c in ccols]; strategy = (strategy or "DIRECT").upper()
    err = check_mapping(graph, parent, pcols, child, ccols, strategy)
    if err: raise ValueError(err)
    cfg = load_config(base); rid = inf.rel_id(parent, pcols, child, ccols)
    if any(r["id"] == rid and r["id"] != edit_id for r in cfg["confirmed"]): raise ValueError("this relationship is already confirmed")
    row = {"id": rid, "parent": parent, "pcols": pcols, "child": child, "ccols": ccols, "strategy": strategy, "enabled": True, "by": _user(),
           "at": _dt.datetime.now().isoformat(timespec="seconds"), "description": description}
    cfg["confirmed"] = [r for r in cfg["confirmed"] if r["id"] not in (rid, edit_id)] + [row]
    cfg["rejected"] = [r for r in cfg["rejected"] if r["id"] != rid]                # confirming undoes a rejection of the same mapping
    return save_config(base, cfg)


def unconfirm_relationship(base, rid):
    cfg = load_config(base); n = len(cfg["confirmed"])
    cfg["confirmed"] = [r for r in cfg["confirmed"] if r["id"] != rid.upper()]
    if len(cfg["confirmed"]) == n: raise ValueError("no such confirmed relationship")
    return save_config(base, cfg)


def reject_relationship(base, graph, parent, pcols, child, ccols, reason=""):
    parent, child = parent.upper(), child.upper(); pcols = [c.upper() for c in pcols]; ccols = [c.upper() for c in ccols]
    err = check_mapping(graph, parent, pcols, child, ccols, "DIRECT") if all(inf._fam(inf.colinfo(graph.meta, parent, a).get("type")) == inf._fam(inf.colinfo(graph.meta, child, b).get("type")) for a, b in zip(pcols, ccols)) else None
    if err and "does not exist" in err: raise ValueError(err)
    cfg = load_config(base); rid = inf.rel_id(parent, pcols, child, ccols)
    cfg["rejected"] = [r for r in cfg["rejected"] if r["id"] != rid] + [{"id": rid, "parent": parent, "pcols": pcols, "child": child, "ccols": ccols, "by": _user(),
                                                                         "at": _dt.datetime.now().isoformat(timespec="seconds"), "reason": reason}]
    cfg["confirmed"] = [r for r in cfg["confirmed"] if r["id"] != rid]
    return save_config(base, cfg)


def unreject_relationship(base, rid):
    cfg = load_config(base); n = len(cfg["rejected"])
    cfg["rejected"] = [r for r in cfg["rejected"] if r["id"] != rid.upper()]
    if len(cfg["rejected"]) == n: raise ValueError("no such rejected relationship")
    return save_config(base, cfg)


def pair_candidates(graph, cfg, t1, t2):
    """Every plausible column mapping between two tables, ranked, with the reason one outranks another. Includes rejected / low-evidence ones so they can be reviewed."""
    t1, t2 = t1.upper(), t2.upper(); m = graph.meta
    for t in (t1, t2):
        if t not in m.tables: raise ValueError("table not found: " + t)
    sub = Meta(); sub.tables = {t1, t2}
    for t in sub.tables:
        sub.cols[t] = m.cols.get(t, {}); sub.colinfo[t] = (m.colinfo or {}).get(t, {}); sub.keys[t] = m.keys.get(t, []); sub.pks[t] = m.pks.get(t, set())
    rules = cfg["naming"]; t0 = time.time()
    cands, _ = inf.generate_candidates(sub, cfg, rules)
    conf = {r["id"]: r for r in cfg["confirmed"]}; rej = {r["id"]: r for r in cfg["rejected"]}
    fkmaps = {(e["a"], e["b"], tuple(e["acols"]), tuple(e["bcols"])) for e in graph.edges if e["type"] == "FK"}
    out = []
    for c in cands:
        rid = inf.rel_id(c["parent"], c["pcols"], c["child"], c["ccols"])
        sc = inf.score_candidate(dict(c), sub, cfg, rules)
        if sc is None:
            tp = inf.pair_types(sub, c["parent"], c["pcols"], c["child"], c["ccols"], cfg["conv_rules"])
            sc = dict(c, evidence=[], score=0, type="INCOMPATIBLE", datatype_class="INCOMPATIBLE", conv=tp["conv"], ptypes=tp["ptypes"], ctypes=tp["ctypes"], requires_validation=False, conversion_ambiguous=False, norm_parent=[], norm_child=[])
        card, basis = inf.cardinality(sub, sc["parent"], sc["pcols"], sc["child"], sc["ccols"])
        e = {"a": sc["child"], "b": sc["parent"], "acols": sc["ccols"], "bcols": sc["pcols"], "type": sc["type"], "info": {"conv": sc["conv"], "conversion_ambiguous": sc["conversion_ambiguous"]}}
        info = {"rel_id": rid, "parent": sc["parent"], "pcols": sc["pcols"], "child": sc["child"], "ccols": sc["ccols"], "ptypes": sc["ptypes"], "ctypes": sc["ctypes"], "datatype_class": sc["datatype_class"],
                "conv": sc["conv"], "requires_validation": sc["requires_validation"], "conversion_ambiguous": sc["conversion_ambiguous"], "type": sc["type"], "score": sc["score"], "evidence": sc["evidence"],
                "cardinality": card, "cardinality_basis": basis, "norm_parent": sc["norm_parent"], "norm_child": sc["norm_child"], "ambiguous_direction": sc["ambiguous"],
                "join": join_condition(e, c["child"], c["parent"], quote=False), "sql": build_sql([c["parent"], c["child"]], [e]),
                "status": "CONFIRMED" if rid in conf else "REJECTED" if rid in rej else "FK" if (c["child"], c["parent"], tuple(c["ccols"]), tuple(c["pcols"])) in fkmaps else "CANDIDATE"}
        if rid in conf:
            info["conversion_strategy"] = conf[rid]["strategy"]; info["confirmed_by"] = conf[rid]["by"]; info["confirmed_at"] = conf[rid]["at"]
            info["conv"] = conv_for_strategy(conf[rid]["strategy"], sc["ptypes"], sc["ctypes"])
            e["info"]["conv"] = info["conv"]; info["join"] = join_condition(e, c["child"], c["parent"], quote=False); info["sql"] = build_sql([c["parent"], c["child"]], [e])
        v = graph.validation.get(rid)
        if v: inf.apply_validation(info, v, cfg)
        else: info["data_validation"] = None
        info["rank_score"] = info.get("final_score", info["score"])
        info["classification"] = "CONFIRMED" if rid in conf else ("VALIDATED_INFERRED" if info.get("validated_inferred") else info.get("final_type", info["type"]))
        info["label"] = "%s.%s = %s.%s" % (c["parent"].split(".", 1)[1], ",".join(c["pcols"]), c["child"].split(".", 1)[1], ",".join(c["ccols"]))
        out.append(info)
    prec = {"CONFIRMED": 0, "FK": 1, "CANDIDATE": 2, "REJECTED": 3}
    out.sort(key=lambda i: (prec[i["status"]], -i["rank_score"], i["rel_id"]))
    live = [i for i in out if i["status"] != "REJECTED" and i["type"] != "INCOMPATIBLE"]
    margin = cfg["params"].get("AMBIGUITY_MARGIN", 15)
    amb = len(live) > 1 and abs(live[0]["rank_score"] - live[1]["rank_score"]) <= margin and live[0]["status"] == "CANDIDATE"
    return {"candidates": out, "ambiguous": amb, "explanations": inf.explain_ranking([dict(i, evidence=i.get("final_evidence", i["evidence"])) for i in live[:4]]),
            "generation_ms": round((time.time() - t0) * 1000, 1)}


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


def neighbours(graph, table, cfg, inferred=False, depth=1, limit=None, confirmed=True):
    """Tables within `depth` relationships of `table`, the cheapest (by the ranking config) first, capped at `limit`."""
    table = table.upper()
    if table not in graph.adj: raise ValueError("table not found in graph: " + table)
    depth = max(1, min(int(depth or 1), 20)); limit = max(1, min(int(limit or cfg["params"].get("MAX_NEIGHBOURS", 30)), 200))
    obs = _obs_on(cfg)
    best, back, fr, hop = {table: 0.0}, {}, [table], {table: 0}
    for _ in range(depth):
        nxt = []
        for u in fr:
            for e in graph.adj.get(u, ()):
                if not graph.edge_ok(e, inferred, confirmed, obs): continue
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
        if e["a"] in ks and e["b"] in ks and graph.edge_ok(e, inferred, confirmed, obs): edges[e["id"]] = e
    nodes, root = _view_nodes(graph, ns, [_edge_out(e) for e in edges.values()], table, {table})
    return {"nodes": nodes, "root": root, "edges": [_edge_out(e) for e in edges.values()], "total": len(best) - 1, "shown": len(keep), "steps": max([hop[t] for t in ks] + [0]), "status": "OK" if len(best) > 1 else "NO_CONNECTION"}


def sync_observed(graph, scope, schema, force=False):
    """Bring the in-memory graph up to date with the persisted P6Spy evidence (cheap: one SQLite read unless the evidence changed). -> stats"""
    rev = scope.store.rev()
    if not force and graph.obs_rev == rev and graph.obs_stats is not None: return graph.obs_stats
    t0 = time.time()
    specs, counts = p6.build_specs(graph.meta, ident(schema), scope.store.relationships(), graph.mapping_index())
    graph.set_observed(specs, rev, counts)
    graph.obs_stats["sync_ms"] = round((time.time() - t0) * 1000)
    scope.sync = graph.obs_stats
    return graph.obs_stats


# ---------------------------------------------------------------- cache + search
def build_sig(cfg):
    """Settings that change the graph itself. Ranking weights / path parameters are deliberately NOT in it: changing them never rebuilds anything."""
    import json
    keep = ("MAX_TABLES_PER_INFERRED_COLUMN", "STRONG_INFERENCE_THRESHOLD", "WEAK_INFERENCE_THRESHOLD", "ALLOW_POTENTIAL_TYPES", "REJECT_INCOMPATIBLE_TYPES", "CONVERTIBLE_MIN_SCORE",
            "AMBIGUITY_MARGIN", "MAX_CANDIDATES_PER_TABLE_PAIR", "MIN_CONVERSION_SUCCESS_PERCENTAGE", "MINIMUM_DATA_MATCH_PERCENTAGE", "LOW_MATCH_PERCENTAGE")
    return json.dumps([cfg["col_excl"], cfg["tab_excl"], cfg.get("naming"), cfg.get("inf_weights"), cfg.get("conv_rules"), cfg.get("confirmed"), cfg.get("rejected"),
                       {k: cfg["params"].get(k) for k in keep}], sort_keys=True, default=str)


class GraphCache:
    """Oracle metadata is read once per schema (or on an explicit Refresh). When rules / confirmations change, the graph is rebuilt from the cached metadata - no Oracle round trip."""
    def __init__(self): self._lock, self._g, self._building = threading.RLock(), {}, {}

    def get(self, key, loader, cfg, refresh=False):
        with self._lock:
            g = self._g.get(key)
            if g and not refresh and g.sig == build_sig(cfg): return g, None
            lk = self._building.setdefault(key, threading.Lock())
        with lk:
            with self._lock:
                g = self._g.get(key)
                if g and not refresh and g.sig == build_sig(cfg): return g, None
            try:
                t0 = time.time()
                if g and not refresh: ng, meta_ms = SchemaGraph(g.meta, cfg), 0
                else: m = loader(); meta_ms = round((time.time() - t0) * 1000); ng = SchemaGraph(m, cfg)
                ng.sig = build_sig(cfg); ng.timings.update(metadata_ms=meta_ms, build_ms=round((time.time() - t0) * 1000) - meta_ms)
                ng.stats["timings_ms"] = dict(ng.timings)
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
def register(app, get_conn, base_dir, apps_root=None, p6_logs=None, p6_pull=None, p6_roots=()):
    """get_conn() -> a new DB connection (local or remote, chosen from the request); the xlsx is per App and DB schema under base_dir."""
    global _LEGACY_DIR
    _LEGACY_DIR = str(base_dir)
    from flask import request, jsonify, send_file
    import io

    def bp():
        j = request.get_json(silent=True) or {}
        a, sc = request.args.get("app") or j.get("app"), request.args.get("schema") or j.get("schema")
        p = scoped_path(apps_root or base_dir, a, sc)
        try: _migrate_old(base_dir, a, sc, p)
        except Exception: pass
        return p

    def mkkey(a, vm, conn, schema): return "%s|%s|%s|%s" % ((a or "").lower(), vm or "", conn or "", ident(schema))

    def key():
        return mkkey(request.args.get("app", ""), request.args.get("vm_ip", ""), request.args.get("conn", ""), request.args.get("schema") or (request.get_json(silent=True) or {}).get("schema", ""))

    # ---- P6Spy SQL-observed relationships: per App + DB schema SQLite evidence next to the ranking workbook
    def p6_scope(path): return p6.scope_for(Path(path).parent / "p6spy_evidence.sqlite")

    def p6_dirname(path): return Path(path).parent.parent.parent.parent.name

    def p6_files(path, settings):
        d, files, warn = p6.log_sources(settings, p6_logs(p6_dirname(path)) if p6_logs else Path(path).parent, p6_roots)
        return d, files, warn

    def p6_after(path, schema, k, build_vm=None):
        """Synchronize the cached graph with the stored evidence (building the graph first, from a request-less thread, when `build_vm` is not None)."""
        def after():
            sc = p6_scope(path); g = CACHE.peek(k)
            if g is None and build_vm is not None:
                cfg = load_config(path)
                def loader():
                    with app.test_request_context("/", query_string={"vm_ip": build_vm}):
                        c = get_conn()
                        try: return load_oracle_metadata(c, schema)
                        finally: c.close()
                g, _w = CACHE.get(k, loader, cfg)
            return sync_observed(g, sc, schema, force=True) if g is not None else None
        return after

    def p6_apply(path, cfg, schema=None):
        """Start / stop the monitoring thread to match the saved setting."""
        sc, s = p6_scope(path), cfg["p6spy"]
        if s["auto"]:
            sch = schema or Path(path).parent.name
            p6.ensure_monitor(sc, lambda: load_config(path)["p6spy"], lambda: (lambda r: (r[1], r[2]))(p6_files(path, load_config(path)["p6spy"])),
                              p6_after(path, sch, mkkey(p6_dirname(path), "", "", sch)))
        else: p6.stop_monitor(sc)

    def graph(refresh=False):
        cfg = load_config(bp())
        schema = request.args.get("schema") or (request.get_json(silent=True) or {}).get("schema", "")
        def loader():
            c = get_conn()
            try: return load_oracle_metadata(c, schema)
            finally: c.close()
        res = CACHE.get(key(), loader, cfg, refresh)
        path = bp()
        try:
            sync_observed(res[0], p6_scope(path), schema)                                 # persisted SQL evidence is always merged, whatever the monitoring setting
            if cfg["p6spy"]["auto"]: p6_apply(path, cfg, schema)                          # restores a saved "Automatic Monitoring" after a restart
        except Exception as e:
            res = (res[0], res[1] or "SQL-observed relationships could not be loaded: %s" % e)
        return res, cfg

    def err(e, code=200): return jsonify({"ok": False, "error": str(e)}), code

    @app.route("/api/schema/relationships/find", methods=["POST"])
    def api_schema_rel_find():
        try:
            b = request.get_json(silent=True) or {}
            (g, warn), cfg = graph()
            r = find(g, [str(t) for t in (b.get("tables") or [])], cfg, bool(b.get("include_inferred")), b.get("max_paths"), b.get("max_depth"), b.get("timeout"), b.get("include_confirmed"))
            if b.get("include_inferred") and b.get("validate_data"):
                c = get_conn()
                try: validate_result(g, r, cfg, c)
                finally: c.close()
            r.update(ok=True, warning=warn, graph=g.stats)
            return jsonify(r)
        except ValueError as e: return err(e)
        except Exception as e: return err(e)

    @app.route("/api/schema/relationships/candidates", methods=["GET"])
    def api_schema_rel_candidates():
        try:
            (g, warn), cfg = graph()
            r = pair_candidates(g, cfg, request.args.get("a", ""), request.args.get("b", "")); r.update(ok=True, warning=warn); return jsonify(r)
        except Exception as e: return err(e)

    def _mapping(b):
        return str(b.get("parent", "")), [str(x) for x in b.get("pcols") or []], str(b.get("child", "")), [str(x) for x in b.get("ccols") or []]

    @app.route("/api/schema/relationships/validate", methods=["POST"])
    def api_schema_rel_validate():
        try:
            b = request.get_json(silent=True) or {}
            (g, warn), cfg = graph()
            pa, pcs, ch, ccs = _mapping(b); pa, ch = pa.upper(), ch.upper()
            cand = next((c for c in pair_candidates(g, cfg, pa, ch)["candidates"] if c["parent"] == pa and c["child"] == ch and c["pcols"] == [x.upper() for x in pcs] and c["ccols"] == [x.upper() for x in ccs]), None)
            if not cand: raise ValueError("candidate not found")
            e = {"a": ch, "b": pa, "acols": cand["ccols"], "bcols": cand["pcols"], "type": cand["type"], "info": {"conv": cand["conv"], "rel_id": cand["rel_id"]}}
            c = get_conn()
            try: g.validation[cand["rel_id"]] = inf.validate_data(c, e, cfg)
            finally: c.close()
            return jsonify({"ok": True, "candidates": pair_candidates(g, cfg, pa, ch)})
        except Exception as e: return err(e)

    @app.route("/api/schema/relationships/confirm", methods=["POST"])
    def api_schema_rel_confirm():
        try:
            b = request.get_json(silent=True) or {}
            (g, _w), cfg = graph(); pa, pcs, ch, ccs = _mapping(b)
            confirm_relationship(bp(), g, pa, pcs, ch, ccs, b.get("strategy", "DIRECT"), str(b.get("description", ""))[:200], b.get("edit_id"))
            (g, _w), cfg = graph(); return jsonify({"ok": True, "candidates": pair_candidates(g, cfg, pa, ch), "stats": g.stats})
        except Exception as e: return err(e)

    @app.route("/api/schema/relationships/confirm/<rid>", methods=["DELETE"])
    def api_schema_rel_unconfirm(rid):
        try: unconfirm_relationship(bp(), rid); return jsonify({"ok": True})
        except Exception as e: return err(e)

    @app.route("/api/schema/relationships/reject", methods=["POST"])
    def api_schema_rel_reject():
        try:
            b = request.get_json(silent=True) or {}
            (g, _w), cfg = graph(); pa, pcs, ch, ccs = _mapping(b)
            reject_relationship(bp(), g, pa, pcs, ch, ccs, str(b.get("reason", ""))[:200])
            (g, _w), cfg = graph(); return jsonify({"ok": True, "candidates": pair_candidates(g, cfg, pa, ch), "stats": g.stats})
        except Exception as e: return err(e)

    @app.route("/api/schema/relationships/reject/<rid>", methods=["DELETE"])
    def api_schema_rel_unreject(rid):
        try: unreject_relationship(bp(), rid); return jsonify({"ok": True})
        except Exception as e: return err(e)

    @app.route("/api/schema/neighbours", methods=["GET"])
    def api_schema_neighbours():
        try:
            (g, warn), cfg = graph()
            r = neighbours(g, request.args.get("table", ""), cfg, request.args.get("inferred") == "1", request.args.get("depth"), request.args.get("limit"), request.args.get("confirmed", "1") == "1")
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
                body = {k: v for k, v in (request.get_json(silent=True) or {}).items() if k not in ("app", "schema")}
                if "p6spy" in body: p6_files(bp(), body["p6spy"])                              # validates a custom log directory
                c = save_config(bp(), body)
                if "p6spy" in body: p6_apply(bp(), c, request.args.get("schema"))
                return jsonify({"ok": True, "config": c})
            return jsonify({"ok": True, "config": load_config(bp()), "defaults": DEFAULTS, "path": str(bp().resolve())})
        except ValueError as e: return err(e)
        except Exception as e: return err(e)

    # ---------------- Path validation API (Validate Path / Validate All Paths): server-side ids only, read-only Oracle SELECTs
    PVJ = pv.Jobs()

    def pv_store(): return pv.Store(bp().parent / "path_validation.sqlite")

    def pv_conn_factory():
        args = {k: v for k, v in request.args.items() if k == "vm_ip"}
        def f():
            with app.test_request_context("/", query_string=args): return get_conn()
        return f

    def pv_resolve(g, pid):
        p = g.paths.get(str(pid))
        if not p: raise ValueError("unknown path id - run Find Relationships again")
        return p

    def pv_item(g, cfg, store, pid):
        """Stored result of one path as presented now (current weights / thresholds; stale reasons)."""
        r = store.get(pid)
        if not r: return {"path_id": pid, "state": "NOT_VALIDATED", "evidence": None, "stale": []}
        p = g.paths.get(pid); sig = pv.meta_signature(g.meta, {t for e in p["edges"] for t in (e["a"], e["b"])}) if p else None
        return pv.present(r, cfg["pv_settings"], cfg["pv_weights"], sig)

    def pv_worker(g, cfg, store, factory, force, schema):
        def work(pid, _a, cancel):
            p = g.paths[pid]; st = cfg["pv_settings"]
            if st["CACHE_VALIDATION_RESULTS"] and not force:
                r = pv_item(g, cfg, store, pid)
                if r["state"] != "NOT_VALIDATED" and not r["stale"] and r.get("execution") == "COMPLETED": r["cached"] = True; return r
            r = pv.validate_path(factory, g, p["edges"], p["tables"], st, cfg["pv_weights"], cancel, schema)
            if r["execution"] == "CANCELLED": return {"path_id": pid, "state": "NOT_VALIDATED", "execution": "CANCELLED", "evidence": "INCONCLUSIVE"}
            try: store.put(r)
            except Exception as e: r["persist_error"] = "result could not be stored: %s" % str(e)[:120]
            r["stale"] = []; return r
        return work

    def pv_start(ids, force):
        (g, _w), cfg = graph(); st = cfg["pv_settings"]
        if not st["VALIDATION_ENABLED"]: raise ValueError("path validation is disabled in the Path validation configuration")
        ids = [str(i) for i in ids][: st["MAX_PATHS_TO_VALIDATE"]]
        if not ids: raise ValueError("no paths to validate")
        for i in ids: pv_resolve(g, i)
        schema = ident(request.args.get("schema") or (request.get_json(silent=True) or {}).get("schema", ""))
        return PVJ.start([(i, None) for i in ids], pv_worker(g, cfg, pv_store(), pv_conn_factory(), force, schema), st["MAX_CONCURRENT_VALIDATIONS"]), ids

    @app.route("/api/schema/relationships/validate-path", methods=["POST"])
    def api_schema_pv_path():
        try:
            b = request.get_json(silent=True) or {}
            jid, ids = pv_start([b.get("path_id")], bool(b.get("force")))
            return jsonify({"ok": True, "job": jid, "path_ids": ids})
        except Exception as e: return err(e)

    @app.route("/api/schema/relationships/validate-all", methods=["POST"])
    def api_schema_pv_all():
        try:
            b = request.get_json(silent=True) or {}; all_ids = [str(i) for i in (b.get("path_ids") or [])]
            jid, ids = pv_start(all_ids, bool(b.get("force")))
            return jsonify({"ok": True, "job": jid, "path_ids": ids, "not_started": all_ids[len(ids):]})
        except Exception as e: return err(e)

    @app.route("/api/schema/relationships/validation-status", methods=["GET"])
    def api_schema_pv_status():
        try:
            d = PVJ.get(request.args.get("job", ""))
            if d is None: raise ValueError("unknown validation job")
            return jsonify(dict(d, ok=True))
        except Exception as e: return err(e)

    @app.route("/api/schema/relationships/validation-cancel", methods=["POST"])
    def api_schema_pv_cancel():
        try: return jsonify({"ok": PVJ.cancel((request.get_json(silent=True) or {}).get("job", ""))})
        except Exception as e: return err(e)

    @app.route("/api/schema/relationships/validation-results", methods=["GET"])
    def api_schema_pv_results():
        try:
            (g, _w), cfg = graph(); st = pv_store()
            ids = [i for i in (request.args.get("path_ids") or "").split(",") if i][:200]
            return jsonify({"ok": True, "results": [pv_item(g, cfg, st, i) for i in ids]})
        except Exception as e: return err(e)

    @app.route("/api/schema/validation/config", methods=["GET", "PUT"])
    def api_schema_pv_cfg():
        try:
            if request.method == "PUT":
                b = request.get_json(silent=True) or {}
                body = {k: b[k] for k in ("pv_settings", "pv_weights") if k in b}
                c = save_config(bp(), body)
                return jsonify({"ok": True, "settings": c["pv_settings"], "weights": c["pv_weights"]})
            c = load_config(bp()); return jsonify({"ok": True, "settings": c["pv_settings"], "weights": c["pv_weights"], "defaults": {"settings": pv.default_settings(), "weights": pv.default_weights()}})
        except Exception as e: return err(e)

    # ---------------- P6Spy ingestion API
    def p6_ctx():
        path = bp(); cfg = load_config(path); schema = request.args.get("schema") or (request.get_json(silent=True) or {}).get("schema", "")
        return path, cfg, ident(schema), p6_scope(path), key()

    def p6_status_doc(path, cfg, schema, sc, k):
        s = cfg["p6spy"]; tot = sc.store.totals(); st = sc.state
        try: d, files, warn = p6_files(path, s)
        except ValueError as e: d, files, warn = Path(s["log_dir"]), [], str(e)
        g = CACHE.peek(k)
        hold = sc.store.get("hold_auto", "0") == "1"
        mon = ("Running" if p6.monitor_running(sc) else "Starting" if s["auto"] else "Disabled") + (" (paused after Clear SQL Evidence - run Scan Now to resume)" if s["auto"] and hold else "")
        return {"ok": True, "settings": s, "log": {"dir": str(d), "pattern": s["pattern"], "files": [{"name": f.name, "size": f.stat().st_size} for f in files], "warning": warn},
                "monitoring": {"enabled": s["auto"], "running": p6.monitor_running(sc), "hold": hold, "text": mon},
                "ingestion": {"status": st["status"], "phase": st["phase"], "message": st["message"], "started": st["started"], "finished": st["finished"], "mode": st["mode"],
                              "progress": st["progress"], "result": st["result"]},
                "totals": tot, "sync": sc.sync or (g.obs_stats if g is not None else None), "graph_loaded": g is not None}

    @app.route("/api/schema/p6spy/config", methods=["GET", "PUT"])
    def api_schema_p6_config():
        try:
            path = bp()
            if request.method == "PUT":
                body = request.get_json(silent=True) or {}
                p6_files(path, body)
                c = save_config(path, {"p6spy": {k: v for k, v in body.items() if k in p6.DEFAULT_SETTINGS}}); p6_apply(path, c, request.args.get("schema"))
                return jsonify({"ok": True, "settings": c["p6spy"]})
            return jsonify({"ok": True, "settings": load_config(path)["p6spy"], "defaults": p6.DEFAULT_SETTINGS})
        except Exception as e: return err(e)

    @app.route("/api/schema/p6spy/status", methods=["GET"])
    def api_schema_p6_status():
        try:
            path, cfg, schema, sc, k = p6_ctx(); return jsonify(p6_status_doc(path, cfg, schema, sc, k))
        except Exception as e: return err(e)

    @app.route("/api/schema/p6spy/scan", methods=["POST"])
    def api_schema_p6_scan():
        try:
            path, cfg, schema, sc, k = p6_ctx(); vm = request.args.get("vm_ip", ""); a = request.args.get("app", "")
            def files():
                if p6_pull and a:
                    try: p6_pull(a)                                                         # refresh the Windows copy of spy.log from the app-server container
                    except Exception: pass
                d, fl, w = p6_files(path, load_config(path)["p6spy"]); return fl, w
            p6.start_scan(sc, files, "manual", p6_after(path, schema, k, vm))
            return jsonify({"ok": True, "started": True})
        except p6.Busy as e: return jsonify({"ok": False, "error": str(e), "busy": True})
        except Exception as e: return err(e)

    @app.route("/api/schema/p6spy/clear", methods=["POST"])
    def api_schema_p6_clear():
        try:
            if not (request.get_json(silent=True) or {}).get("confirm"): return err("Clearing SQL evidence needs an explicit confirmation", 400)
            path, cfg, schema, sc, k = p6_ctx()
            p6.clear_evidence(sc, cfg["p6spy"]["auto"], p6_after(path, schema, k))
            return jsonify(p6_status_doc(path, cfg, schema, sc, k))
        except p6.Busy as e: return jsonify({"ok": False, "error": str(e), "busy": True})
        except Exception as e: return err(e)

    @app.route("/api/schema/p6spy/relationships", methods=["GET"])
    def api_schema_p6_relationships():
        try:
            path, cfg, schema, sc, k = p6_ctx(); g = CACHE.peek(k)
            rows = sc.store.relationships()[:int(request.args.get("limit") or 500)]
            ok = {}
            if g is not None:
                specs, _c = p6.build_specs(g.meta, schema, sc.store.relationships(), {})
                ok = {key_ for m in specs for key_ in m["keys"]}
            out = [{"id": r["rel_key"], "tables": [r["ltab"], r["rtab"]], "columns": [json.loads(r["lcols"]), json.loads(r["rcols"])], "conversions": [json.loads(r["ltpl"]), json.loads(r["rtpl"])],
                    "join_types": json.loads(r["join_types"]), "first_seen": r["first_seen"], "last_seen": r["last_seen"], "exec_count": r["exec_count"], "patterns": r["patterns"],
                    "validation": ("VALIDATED" if r["rel_key"] in ok else "UNRESOLVED") if g is not None else "NOT_CHECKED"} for r in rows]
            return jsonify({"ok": True, "relationships": out})
        except Exception as e: return err(e)

    def _p6_startup():
        """Restore saved Automatic Monitoring after a restart (reads the small workbooks only; nothing is scanned unless a workbook has it ON)."""
        try:
            time.sleep(3)
            for cp in sorted(Path(apps_root or base_dir).glob("*/DataBase/Oracle/*/" + CONFIG_NAME)):
                try:
                    c = load_config(cp)
                    if c["p6spy"]["auto"]: p6_apply(cp, c, cp.parent.name)
                except Exception: continue
        except Exception: pass
    if os.environ.get("DWB_NO_P6SPY_STARTUP") != "1": threading.Thread(target=_p6_startup, name="p6spy-startup", daemon=True).start()
