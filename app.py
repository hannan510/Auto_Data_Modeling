"""
Automatic Data Modeler - Flask entry point.

Run:
    pip install -r requirements.txt
    python app.py
    open http://127.0.0.1:5000/
"""
from __future__ import annotations

import os
import json
import secrets
import tempfile
from pathlib import Path

from flask import (
    Flask, render_template, request, flash, redirect, url_for,
    send_file, session, abort
)

import ingestion
import modeler as modeler_mod
import diagrams as diagrams_mod
import gitpush


APP_DIR = Path(__file__).parent.resolve()
OUTPUT_DIR = APP_DIR / "generated"
OUTPUT_DIR.mkdir(exist_ok=True)

app = Flask(__name__)
app.secret_key = secrets.token_hex(16)
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024  # 200 MB upload cap

# Single-user demo app: we keep the last-generated artifacts on disk
# keyed by a per-session token, so download links survive a page reload.
ARTIFACTS: dict[str, dict] = {}


# --------------------------------------------------------------------------- #
def _persist_artifacts(model: dict) -> str:
    """Generate all four files for the model and stash paths under a token."""
    token = secrets.token_urlsafe(8)
    work = OUTPUT_DIR / token
    work.mkdir(exist_ok=True)

    mer_phys = diagrams_mod.mermaid_physical(model)
    mer_log  = diagrams_mod.mermaid_logical(model)
    dbml_txt = diagrams_mod.dbml(model)

    (work / "physical.mmd").write_text(mer_phys, encoding="utf-8")
    (work / "logical.mmd").write_text(mer_log, encoding="utf-8")
    (work / "model.dbml").write_text(dbml_txt, encoding="utf-8")

    png_phys = diagrams_mod.render_png(model, physical=True,
                                       out_path=str(work / "physical.png"))
    png_log  = diagrams_mod.render_png(model, physical=False,
                                       out_path=str(work / "logical.png"))

    ARTIFACTS[token] = {
        "dir": work,
        "mermaid_physical": work / "physical.mmd",
        "mermaid_logical":  work / "logical.mmd",
        "dbml":             work / "model.dbml",
        "png_physical":     (work / "physical.png") if png_phys else None,
        "png_logical":      (work / "logical.png")  if png_log  else None,
        "model": model,
        "mermaid_phys_text": mer_phys,
        "mermaid_log_text":  mer_log,
        "dbml_text":         dbml_txt,
    }
    return token


def _render_results(token: str):
    art = ARTIFACTS[token]
    model = art["model"]
    return render_template(
        "results.html",
        tables          = model["tables"],
        relationships   = model["relationships"],
        fact_count      = model["fact_count"],
        dim_count       = model["dim_count"],
        bridge_count    = model["bridge_count"],
        mermaid_physical = art["mermaid_phys_text"],
        mermaid_logical  = art["mermaid_log_text"],
        dbml_text        = art["dbml_text"],
        has_png          = bool(art["png_physical"] and art["png_logical"]),
        git_remote       = art.get("git_remote", "https://github.com/hannan510/Auto_Data_Modeling"),
        git_branch       = art.get("git_branch", "main"),
        git_log          = art.get("git_log", ""),
        git_ok           = art.get("git_ok", None),
    )


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/analyze/csv", methods=["POST"])
def analyze_csv():
    files = request.files.getlist("csv_files")
    files = [f for f in files if f and f.filename]
    if not files:
        flash("Please upload at least one CSV file.", "error")
        return redirect(url_for("index"))
    try:
        raw = ingestion.load_csvs(files)
    except Exception as e:
        flash(f"Error reading CSVs: {e}", "error")
        return redirect(url_for("index"))
    if not raw:
        flash("No usable tables found in the uploaded files.", "error")
        return redirect(url_for("index"))

    model = modeler_mod.build_model(raw)
    token = _persist_artifacts(model)
    session["token"] = token
    return _render_results(token)


@app.route("/analyze/sqlite", methods=["POST"])
def analyze_sqlite():
    db_file = request.files.get("db_file")
    if not db_file or not db_file.filename:
        flash("Please upload a SQLite database file.", "error")
        return redirect(url_for("index"))

    filt_raw = (request.form.get("table_filter") or "").strip()
    filt = [s.strip() for s in filt_raw.split(",") if s.strip()] if filt_raw else None

    try:
        raw = ingestion.load_sqlite(db_file, table_filter=filt)
    except Exception as e:
        flash(f"Error reading SQLite DB: {e}", "error")
        return redirect(url_for("index"))
    if not raw:
        flash("No tables found in the uploaded database "
              "(or none matched your filter).", "error")
        return redirect(url_for("index"))

    model = modeler_mod.build_model(raw)
    token = _persist_artifacts(model)
    session["token"] = token
    return _render_results(token)


@app.route("/download/<kind>")
def download(kind):
    token = session.get("token")
    if not token or token not in ARTIFACTS:
        abort(404)
    art = ARTIFACTS[token]
    path = art.get(kind)
    if not path or not Path(path).exists():
        abort(404)
    return send_file(path, as_attachment=True)



@app.route("/push-to-git", methods=["POST"])
def push_to_git():
    """Commit the currently-active artifact directory and push to a remote."""
    token = session.get("token")
    if not token or token not in ARTIFACTS:
        flash("No active model — generate one first.", "error")
        return redirect(url_for("index"))

    remote_url = (request.form.get("remote_url") or "").strip()
    branch     = (request.form.get("branch") or "main").strip() or "main"
    message    = (request.form.get("commit_message") or
                  "Update data model artifacts").strip()

    work_dir = ARTIFACTS[token]["dir"]
    result = gitpush.push_artifacts(
        work_dir=work_dir,
        remote_url=remote_url,
        branch=branch,
        commit_message=message,
    )
    cat = "info" if result["ok"] else "error"
    flash(("Git push: " + result["message"]), cat)
    # Stash the log so we can show it on the results page
    ARTIFACTS[token]["git_log"]    = result.get("log", "")
    ARTIFACTS[token]["git_ok"]     = result["ok"]
    ARTIFACTS[token]["git_remote"] = remote_url
    ARTIFACTS[token]["git_branch"] = branch
    return _render_results(token)



# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    import os, sys, socket, traceback

    HOST = os.environ.get("DM_HOST", "127.0.0.1")
    # If port 5000 is in use, walk forward until we find a free one.
    def _pick_port(start: int) -> int:
        for p in range(start, start + 20):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                try:
                    s.bind((HOST, p))
                    return p
                except OSError:
                    continue
        return start  # give up, let Flask raise

    PORT = int(os.environ.get("DM_PORT", _pick_port(5000)))

    print(f"Data Modeler starting on http://{HOST}:{PORT}", flush=True)
    print("(press Ctrl+C to stop)", flush=True)
    try:
        # threaded=True is default but be explicit; reloader off so the
        # in-memory ARTIFACTS dict isn't wiped between request and download.
        app.run(host=HOST, port=PORT, debug=False, threaded=True)
    except SystemExit:
        raise
    except BaseException:
        print("\n!!! Flask exited unexpectedly. Traceback follows:\n", flush=True)
        traceback.print_exc()
        print("\nIf you're on Microsoft Store Python "
              "(PythonSoftwareFoundation.Python...), it runs in a sandbox "
              "that can block socket binds. Install regular Python from "
              "https://www.python.org/downloads/ and retry.", flush=True)
        sys.exit(1)
