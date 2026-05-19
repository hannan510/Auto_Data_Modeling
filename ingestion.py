"""
Ingestion layer: read CSVs or a SQLite database and return a uniform
structure that the modeler can consume.

Output structure (list of dicts):
    [
      {
        "name": "customers",
        "df": <pandas DataFrame, full rows>,   # used for stats only
        "sample": <pandas DataFrame, top 10>,  # shown in UI
      },
      ...
    ]
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
from typing import List, Dict, Optional

import pandas as pd


SAMPLE_ROWS = 10
MAX_ROWS_FOR_STATS = 200_000      # cap so huge tables don't blow up RAM


# --------------------------------------------------------------------------- #
# CSV ingestion
# --------------------------------------------------------------------------- #
def load_csvs(file_storages) -> List[Dict]:
    """`file_storages` is a list of Werkzeug FileStorage objects."""
    tables: List[Dict] = []
    for fs in file_storages:
        if not fs or not fs.filename:
            continue
        tname = os.path.splitext(os.path.basename(fs.filename))[0]
        tname = _safe_table_name(tname)
        try:
            df = pd.read_csv(fs, nrows=MAX_ROWS_FOR_STATS)
        except Exception as e:
            raise RuntimeError(f"Failed to read CSV '{fs.filename}': {e}") from e
        tables.append({
            "name": tname,
            "df": df,
            "sample": df.head(SAMPLE_ROWS).copy(),
        })
    return tables


# --------------------------------------------------------------------------- #
# SQLite ingestion
# --------------------------------------------------------------------------- #
def load_sqlite(file_storage, table_filter: Optional[List[str]] = None) -> List[Dict]:
    """Save the uploaded DB to a temp path, then read every table."""
    suffix = os.path.splitext(file_storage.filename or "")[1] or ".db"
    # On Windows, NamedTemporaryFile holds an exclusive write handle;
    # close it BEFORE FileStorage.save() reopens the path for writing.
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
    tmp_path = tmp.name
    tmp.close()
    file_storage.save(tmp_path)

    tables: List[Dict] = []
    try:
        conn = sqlite3.connect(tmp_path)
        cur = conn.cursor()
        cur.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name;"
        )
        all_tables = [r[0] for r in cur.fetchall()]

        if table_filter:
            wanted = {t.strip() for t in table_filter if t.strip()}
            all_tables = [t for t in all_tables if t in wanted]

        for tname in all_tables:
            try:
                df = pd.read_sql_query(
                    f'SELECT * FROM "{tname}" LIMIT {MAX_ROWS_FOR_STATS}', conn
                )
            except Exception as e:
                raise RuntimeError(f"Failed to read table '{tname}': {e}") from e
            tables.append({
                "name": _safe_table_name(tname),
                "df": df,
                "sample": df.head(SAMPLE_ROWS).copy(),
            })
        conn.close()
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    return tables


# --------------------------------------------------------------------------- #
def _safe_table_name(name: str) -> str:
    """Lowercase + replace odd chars with underscores."""
    name = name.strip().lower()
    out = "".join(c if (c.isalnum() or c == "_") else "_" for c in name)
    while "__" in out:
        out = out.replace("__", "_")
    return out.strip("_") or "table"
