# Automatic Data Modeler

A small Flask app that turns a pile of tables (CSVs or a SQLite database) into
a dimensional model with diagrams. You feed it data, it returns:

- **Dim / Fact classification** for every table with reasoning + a heuristic score.
- **Logical** and **Physical** ER diagrams in three formats:
  - Mermaid (renders in-browser, copy-pasteable text)
  - Graphviz PNG (when the `dot` binary is installed)
  - DBML (paste into [dbdiagram.io](https://dbdiagram.io/d) for an interactive ERD)
- **Key & constraint suggestions** – primary keys, foreign keys (by name + value
  overlap), surrogate-key candidates, NOT NULL columns.
- **Data-quality report** per column – null %, unique %, cardinality, value range.

Built for a single-machine workflow on `Flask + pandas + SQLite`.

---

## Install & run

```bash
cd data_modeler
pip install -r requirements.txt
python app.py
# open http://127.0.0.1:5000/
```

Optional: install Graphviz so PNG diagrams render.

- macOS: `brew install graphviz`
- Ubuntu/Debian: `sudo apt install graphviz`
- Windows: download from <https://graphviz.org/download/>

If Graphviz isn't available the app simply skips the PNG tabs — Mermaid and
DBML still work.

---

## Try it instantly

Sample CSVs ship in `sample_data/`. Either:

**A. CSV upload** — on the home page choose the four CSV files in `sample_data/`
(customers, products, orders, order_items) and click **Analyze CSVs**.

**B. SQLite upload** — first build the DB once:

```bash
cd sample_data
python build_sample_db.py     # writes sample_data/sample.db
```

Then upload `sample_data/sample.db` on the home page. Leave the filter empty
to model every table, or type e.g. `orders, order_items` to restrict.

You should see:

- `orders` and `order_items` classified as **fact** (FKs + numeric measures).
- `customers` and `products` classified as **dim**.
- FK arrows from `orders.customer_id → customers.customer_id`,
  `order_items.order_id → orders.order_id`,
  `order_items.product_id → products.product_id`.

---

## How the heuristics work

**Primary keys** — pick the first column that is unique + non-null, preferring
`id`, `<table>_id`, or `<singular>_id`.

**Foreign keys** — for each non-PK column, look for a matching `<other>_id` /
`<other>_key` name in another table, **or** a column whose values overlap with
some other table's PK column by ≥ 80 %.

**Fact vs Dim** — weighted score over:
- number of FKs (more → fact-leaning),
- number of *non-key* numeric columns (measures),
- row count,
- number of descriptive text columns (more → dim-leaning).

The classification is shown along with the score and the reasoning, so you can
verify whether the heuristic landed sensibly on your data.

**Bridge** — tables that are mostly just two FKs with little else.

**Standardization output**:
- table name suggestions: `dim_customer`, `fact_order`, `bridge_user_role`, …
- column rename suggestions: `id → row_key`, `customer → customer_id`, etc.
- standardized SQLite types: `INTEGER / REAL / TEXT / DATE / TIMESTAMP`.

---

## Project layout

```
data_modeler/
├── app.py            Flask routes + orchestration
├── ingestion.py      CSV + SQLite loaders
├── modeler.py        PK/FK detection, classification, DQ stats
├── diagrams.py       Mermaid / Graphviz / DBML generators
├── templates/
│   ├── base.html
│   ├── index.html
│   └── results.html
├── static/style.css
├── sample_data/      Four CSVs + helper to build a SQLite DB
├── generated/        Output artifacts (created at runtime)
└── requirements.txt
```

---

## Limitations & next steps

- For very large tables, stats are computed on the first 200,000 rows (cap
  in `ingestion.py`).
- Foreign-key inference relies on names plus value overlap; it can miss FKs
  when columns are renamed and values don't overlap (e.g. small samples).
- The UI is single-user; if you want multi-user use cases, swap the in-memory
  `ARTIFACTS` dict in `app.py` for a real cache.
