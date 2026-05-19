"""
Core modeling engine.

Given the table dicts from `ingestion`, this module:

1. Infers each column's type and standardized type.
2. Detects primary keys (per-table uniqueness check + name heuristic).
3. Detects foreign keys by:
     a) name pattern (`<other_table>_id` / `<other_table_singular>_id`)
     b) value overlap with the candidate PK of another table.
4. Classifies each table as `fact`, `dim`, or `bridge` using a weighted
   heuristic score over PK count, FK count, numeric-measure ratio,
   row count, and descriptive-column ratio.
5. Produces a data-quality report per column (null %, unique %,
   cardinality, value range/sample).
6. Suggests standardized names (snake_case, dim_/fact_ prefix,
   _key suffix for surrogate keys).
"""
from __future__ import annotations

import re
from typing import List, Dict, Tuple, Any

import pandas as pd


# --------------------------------------------------------------------------- #
# Type inference
# --------------------------------------------------------------------------- #
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(:\d{2})?)?$")
_BOOL_VALS = {"true", "false", "0", "1", "yes", "no", "y", "n", "t", "f"}


def _infer_type(series: pd.Series) -> Tuple[str, str]:
    """Returns (inferred_label, standardized_sqlite_type)."""
    s = series.dropna()
    if s.empty:
        return "unknown", "TEXT"

    if pd.api.types.is_integer_dtype(s):
        return "integer", "INTEGER"
    if pd.api.types.is_float_dtype(s):
        if (s % 1 == 0).all():
            return "integer (nullable)", "INTEGER"
        return "decimal", "REAL"
    if pd.api.types.is_bool_dtype(s):
        return "boolean", "INTEGER"
    if pd.api.types.is_datetime64_any_dtype(s):
        return "datetime", "TIMESTAMP"

    sv = s.astype(str).str.strip()
    sample = sv.head(200)

    if sample.str.lower().isin(_BOOL_VALS).all() and sample.nunique() <= 2:
        return "boolean", "INTEGER"
    if sample.str.match(_DATE_RE).all():
        if sample.str.len().max() > 10:
            return "datetime", "TIMESTAMP"
        return "date", "DATE"
    try:
        nums = pd.to_numeric(sample)
        if (nums % 1 == 0).all():
            return "integer (string)", "INTEGER"
        return "decimal (string)", "REAL"
    except (ValueError, TypeError):
        pass

    return "text", "TEXT"


# --------------------------------------------------------------------------- #
# Primary-key detection
# --------------------------------------------------------------------------- #
def _detect_pk(name: str, df: pd.DataFrame) -> str | None:
    if df.empty:
        return None

    singular = name[:-1] if name.endswith("s") else name
    name_candidates = [f"{name}_id", f"{singular}_id", "id", f"{name}_key", "pk"]
    for cand in name_candidates:
        if cand in df.columns:
            col = df[cand]
            if col.is_unique and col.notna().all():
                return cand

    for c in df.columns:
        cl = c.lower()
        if (cl.endswith("_id") or cl.endswith("_key") or cl == "id") \
                and df[c].is_unique and df[c].notna().all():
            return c

    for c in df.columns:
        if df[c].is_unique and df[c].notna().all():
            return c
    return None


# --------------------------------------------------------------------------- #
# Foreign-key detection
# --------------------------------------------------------------------------- #
def _detect_fks(tables: List[Dict], pks: Dict[str, str | None]) -> List[Dict]:
    """
    Pair (table.col) -> (other_table.pk) when:
      * column name matches `<other>_id` / `<other_singular>_id`, OR
      * >= 80% of its non-null values are present in the other table's PK column.
    """
    rels: List[Dict] = []

    for t in tables:
        tname = t["name"]
        df = t["df"]
        own_pk = pks.get(tname)
        for col in df.columns:
            cl = col.lower()
            if col == own_pk:
                continue

            target = None

            # name-based match
            for other in tables:
                oname = other["name"]
                if oname == tname:
                    continue
                singular = oname[:-1] if oname.endswith("s") else oname
                if cl in {f"{oname}_id", f"{singular}_id",
                          f"{oname}_key", f"{singular}_key"}:
                    target = oname
                    break

            # value-overlap match (only id/key-suffixed columns)
            if target is None and (cl.endswith("_id") or cl.endswith("_key")):
                src_vals = set(df[col].dropna().unique())
                if not src_vals:
                    continue
                best, best_score = None, 0.0
                for other in tables:
                    oname = other["name"]
                    if oname == tname:
                        continue
                    opk = pks.get(oname)
                    if not opk:
                        continue
                    other_vals = set(other["df"][opk].dropna().unique())
                    if not other_vals:
                        continue
                    overlap = len(src_vals & other_vals) / max(len(src_vals), 1)
                    if overlap > best_score:
                        best, best_score = oname, overlap
                if best and best_score >= 0.8:
                    target = best

            if target and pks.get(target):
                rels.append({
                    "from_table": tname,
                    "from_col":   col,
                    "to_table":   target,
                    "to_col":     pks[target],
                })

    return rels


# --------------------------------------------------------------------------- #
# Dim / Fact classification
# --------------------------------------------------------------------------- #
_MEASURE_HINTS = (
    "amount", "amt", "total", "qty", "quantity", "price", "cost",
    "revenue", "sales", "value", "balance", "count", "score",
    "tax", "discount", "profit", "margin", "fee", "duration",
)
_DATE_HINTS = ("date", "_at", "_ts", "timestamp", "time")


def _looks_like_measure(col_name: str) -> bool:
    cl = col_name.lower()
    return any(h in cl for h in _MEASURE_HINTS)


def _looks_like_date(col_name: str) -> bool:
    cl = col_name.lower()
    return any(h in cl for h in _DATE_HINTS)


def _classify(t: Dict, fk_cols: set, pk: str | None) -> Tuple[str, float, str]:
    """Heuristic scoring. Returns (label, score, reasoning)."""
    df: pd.DataFrame = t["df"]
    n_rows = len(df)
    n_cols = len(df.columns)
    n_fk   = len(fk_cols)

    numeric_cols = [c for c in df.columns
                    if pd.api.types.is_numeric_dtype(df[c])
                    and c != pk and c not in fk_cols]
    n_measure = len(numeric_cols)
    n_named_measure = sum(1 for c in numeric_cols if _looks_like_measure(c))

    text_cols = [c for c in df.columns if pd.api.types.is_object_dtype(df[c])]
    n_text = len(text_cols)

    n_date_like = sum(1 for c in df.columns
                      if c != pk and _looks_like_date(c))

    # ---- Fact score ----
    fact_score = 0.0
    fact_score += min(n_fk / 1.5, 2.5)
    fact_score += min(n_measure / 2.0, 2.0)
    fact_score += min(n_named_measure * 0.8, 2.0)
    fact_score += min(n_date_like * 0.4, 0.8)
    if n_rows > 1000:
        fact_score += 0.5
    if n_fk >= 1 and n_named_measure >= 1:
        fact_score += 1.0
    if n_fk >= 2 and n_measure >= 1:
        fact_score += 0.5

    # ---- Dim score ----
    dim_score = 0.0
    if pk:
        dim_score += 1.0
    dim_score += min(n_text / 3.0, 1.5)
    if n_fk == 0:
        dim_score += 1.0
    elif n_fk == 1 and n_named_measure == 0:
        dim_score += 0.3
    if n_measure == 0:
        dim_score += 0.5

    # ---- Bridge ----
    bridge_score = 0.0
    descriptive_extras = n_cols - n_fk - (1 if pk else 0) - n_named_measure
    if n_fk >= 2 and descriptive_extras <= 1 and n_named_measure == 0:
        bridge_score = max(fact_score, dim_score) + 0.5

    scores = {"fact": fact_score, "dim": dim_score, "bridge": bridge_score}
    label = max(scores, key=scores.get)

    reasoning = (
        f"{n_fk} FKs, {n_measure} numeric cols "
        f"({n_named_measure} named like measures), "
        f"{n_text} text cols, {n_rows} rows. "
        f"Scores: fact={fact_score:.2f}, dim={dim_score:.2f}, "
        f"bridge={bridge_score:.2f}."
    )
    return label, scores[label], reasoning


# --------------------------------------------------------------------------- #
# Per-column data-quality stats
# --------------------------------------------------------------------------- #
def _col_stats(series: pd.Series) -> Dict[str, Any]:
    n = len(series)
    nulls = int(series.isna().sum())
    null_pct = (nulls / n * 100) if n else 0.0
    nunique = int(series.nunique(dropna=True))
    unique_pct = (nunique / max(n - nulls, 1) * 100) if n else 0.0

    s = series.dropna()
    if s.empty:
        sample_range = "—"
    elif pd.api.types.is_numeric_dtype(s):
        sample_range = f"min={s.min()}, max={s.max()}, mean={s.mean():.2f}"
    elif pd.api.types.is_datetime64_any_dtype(s):
        sample_range = f"{s.min()} → {s.max()}"
    else:
        vals = list(map(str, s.unique()[:3]))
        sample_range = ", ".join(vals) + (" …" if nunique > 3 else "")

    return {
        "null_pct":    null_pct,
        "unique_pct":  unique_pct,
        "cardinality": nunique,
        "sample_range": sample_range,
        "null_class":  "dq-good" if null_pct == 0
                       else ("dq-warn" if null_pct < 20 else "dq-bad"),
        "uniq_class":  "dq-good" if unique_pct > 90
                       else ("dq-warn" if unique_pct > 30 else "dq-bad"),
    }


# --------------------------------------------------------------------------- #
# Naming standardization
# --------------------------------------------------------------------------- #
def _suggest_table_name(name: str, label: str) -> str:
    base = name.lower().lstrip("_")
    for prefix in ("dim_", "fact_", "bridge_"):
        if base.startswith(prefix):
            base = base[len(prefix):]
            break
    return f"{label}_{base}"


def _suggest_column_rename(col: str, is_pk: bool, is_fk: bool) -> str | None:
    cl = col.lower()
    if is_pk and cl == "id":
        return "row_key"
    if is_pk and not (cl.endswith("_key") or cl.endswith("_id")):
        return f"{cl}_key"
    if is_fk and not (cl.endswith("_id") or cl.endswith("_key")):
        return f"{cl}_id"
    return None


# --------------------------------------------------------------------------- #
# Public entry point
# --------------------------------------------------------------------------- #
def build_model(raw_tables: List[Dict]) -> Dict:
    """
    raw_tables: output of ingestion (list of {"name","df","sample"})
    Returns the full model dict consumed by templates + diagrams.
    """
    # ---- pass 1: detect PKs --------------------------------------------------
    pks: Dict[str, str | None] = {}
    for t in raw_tables:
        pks[t["name"]] = _detect_pk(t["name"], t["df"])

    # ---- pass 2: detect FKs --------------------------------------------------
    relationships = _detect_fks(raw_tables, pks)
    fk_lookup: Dict[Tuple[str, str], str] = {
        (r["from_table"], r["from_col"]): f'{r["to_table"]}.{r["to_col"]}'
        for r in relationships
    }
    fk_cols_by_table: Dict[str, set] = {}
    for r in relationships:
        fk_cols_by_table.setdefault(r["from_table"], set()).add(r["from_col"])

    # ---- pass 3: classify + build per-table dict -----------------------------
    out_tables: List[Dict] = []
    counts = {"fact": 0, "dim": 0, "bridge": 0}

    for t in raw_tables:
        tname  = t["name"]
        df     = t["df"]
        pk     = pks.get(tname)
        fkcols = fk_cols_by_table.get(tname, set())

        label, score, reasoning = _classify(t, fkcols, pk)
        counts[label] += 1

        cols_out: List[Dict] = []
        for c in df.columns:
            inferred, std_type = _infer_type(df[c])
            is_pk = (c == pk)
            is_fk = c in fkcols
            stats = _col_stats(df[c])
            cols_out.append({
                "name":             c,
                "inferred_type":    inferred,
                "std_type":         std_type,
                "is_pk":            is_pk,
                "is_fk":            is_fk,
                "fk_target":        fk_lookup.get((tname, c), ""),
                "suggested_rename": _suggest_column_rename(c, is_pk, is_fk),
                **stats,
            })

        sample_df = t["sample"]
        sample_rows = [
            [("" if pd.isna(v) else v) for v in row]
            for row in sample_df.itertuples(index=False, name=None)
        ]

        out_tables.append({
            "name":            tname,
            "classification":  label,
            "score":           score,
            "reasoning":       reasoning,
            "suggested_name":  _suggest_table_name(tname, label),
            "row_count":       int(len(df)),
            "columns":         cols_out,
            "pk":              pk,
            "sample_cols":     list(sample_df.columns),
            "sample_rows":     sample_rows,
        })

    return {
        "tables":        out_tables,
        "relationships": relationships,
        "fact_count":    counts["fact"],
        "dim_count":     counts["dim"],
        "bridge_count":  counts["bridge"],
    }
