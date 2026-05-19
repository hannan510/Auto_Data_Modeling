"""
Helper script: load the four CSVs in this folder into a single SQLite
database so you can test the 'SQLite File' upload path of the app.

Usage:
    cd sample_data
    python build_sample_db.py
    # produces sample_data/sample.db
"""
import os
import sqlite3
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "sample.db")

if os.path.exists(DB):
    try:
        os.remove(DB)
    except OSError as e:
        print(f"Warning: could not remove existing {DB} ({e})")
        print("Writing to sample_new.db instead.")
        DB = os.path.join(HERE, "sample_new.db")

con = sqlite3.connect(DB)
for fname in ("customers.csv", "products.csv", "orders.csv", "order_items.csv"):
    tname = os.path.splitext(fname)[0]
    df = pd.read_csv(os.path.join(HERE, fname))
    df.to_sql(tname, con, index=False)
    print(f"Loaded {len(df):>4} rows into {tname}")
con.close()
print(f"\nDone. Wrote {DB}")
