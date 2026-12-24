"""El recolector completo contra un Turso de mentira que habla su mismo protocolo HTTP."""
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import collector
from store import Store, Turso

SECRET = "zzsecreto"
TABLES = """
CREATE TABLE trends (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT, term TEXT, country_code TEXT,
    country_name TEXT, data_type TEXT, title TEXT, value TEXT, link TEXT, run_group TEXT);
CREATE TABLE scan_plan (id INTEGER PRIMARY KEY, plan_json TEXT);
CREATE TABLE scan_runs (run_id TEXT PRIMARY KEY, group_name TEXT, started_at TEXT, planned INTEGER, finished_at TEXT);
CREATE TABLE scan_log (run_id TEXT, position INTEGER, country_code TEXT, country_name TEXT, term TEXT,
    timestamp TEXT, saved_at TEXT, rows INTEGER, error_type TEXT, PRIMARY KEY (run_id, position));
CREATE TABLE scan_headlines (run_id TEXT, country_code TEXT, titles_json TEXT, PRIMARY KEY (run_id, country_code));
"""
PLAN = {"wait_seconds": 200, "groups": {"group_1": [
    {"code": "AA", "name": f"{SECRET} país", "searches": [
        {"term": f"{SECRET} uno", "timeframe": "now 4-H"},
        {"term": f"{SECRET} dos", "timeframe": "now 1-d", "every_hours": 17}]},
    {"code": "BB", "name": "b", "searches": [{"term": "tres", "timeframe": "now 1-d", "every_hours": 17}]}]}}


@pytest.fixture
def turso(monkeypatch):
    """(conexión SQLite, Store por HTTP, lista de fallos a provocar: 'antes' o 'después' de ejecutar)."""
    db, failures = sqlite3.connect(":memory:", check_same_thread=False), []
    db.executescript(TABLES)
    db.execute("INSERT INTO scan_plan VALUES (1, ?)", (json.dumps(PLAN),))

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            statement = body["requests"][0]["stmt"]
            args = [int(a["value"]) if a["type"] == "integer" else a.get("value") for a in statement["args"]]
            failure = failures.pop(0) if failures and "INSERT INTO trends" in statement["sql"] else None
            if failure != "antes":
                rows = db.execute(statement["sql"], args).fetchall()
                db.commit()
            if failure:
                self.send_error(502)
                return

            def cell(v):
                return ({"type": "null"} if v is None else {"type": "integer", "value": str(v)}
                        if isinstance(v, int) else {"type": "text", "value": v})
            reply = json.dumps({"results": [{"type": "ok", "response": {"type": "execute", "result": {
                "rows": [[cell(v) for v in row] for row in rows]}}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *args):
            pass
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(collector.time, "sleep", lambda s: None)
    yield db, Store(Turso(f"http://127.0.0.1:{server.server_port}", "t")), failures
    server.shutdown()


class FakeTrends:
    def __init__(self, wait_seconds):
        assert wait_seconds == 200

    def related(self, term, country, timeframe):
        return [("queries_top", f"{SECRET} {term} {i} ñ'", str(i), "https://x") for i in range(25)]


class Broken(FakeTrends):
    def related(self, term, country, timeframe):
        raise RuntimeError(f"429 en https://x?q={SECRET}")


def headlines(country):
    return [f"{SECRET} titular"]


def test_full_run(turso, capsys):
    db, store, _ = turso
    assert collector.collect(store, "group_1", FakeTrends, headlines) == 0
    assert db.execute("SELECT COUNT(*), COUNT(DISTINCT title) FROM trends").fetchone() == (75, 75)
    assert db.execute("SELECT position, rows, error_type FROM scan_log ORDER BY 1").fetchall() == [
        (1, 25, ""), (2, 25, ""), (3, 25, "")]
    assert db.execute("SELECT planned, finished_at IS NOT NULL FROM scan_runs").fetchall() == [(3, 1)]
    assert json.loads(db.execute("SELECT titles_json FROM scan_headlines").fetchone()[0]) == [f"{SECRET} titular"]
    out = capsys.readouterr().out
    assert SECRET not in out and "AA" not in out and "[3/3] 25 filas" in out


def test_daily_searches_are_not_repeated(turso):
    db, store, _ = turso
    collector.collect(store, "group_1", FakeTrends, headlines)
    todo = collector.due(PLAN["groups"]["group_1"], store.last_scans(), datetime.now(timezone.utc))
    assert [(c["code"], [s["term"] for s in searches]) for c, searches in todo] == [("AA", [f"{SECRET} uno"])]


@pytest.mark.parametrize("failure", ["antes", "después"])
def test_a_failed_write_is_retried_without_duplicates(turso, failure):
    db, store, failures = turso
    failures.extend([failure] * 4)   # agota los intentos inmediatos y lo recupera al final
    assert collector.collect(store, "group_1", FakeTrends, headlines) == 0
    assert db.execute("SELECT COUNT(*), COUNT(DISTINCT title) FROM trends").fetchone() == (75, 75)
    assert db.execute("SELECT COUNT(*) FROM scan_log").fetchone() == (3,)


def test_lost_data_leaves_the_run_open(turso):
    db, store, failures = turso
    failures.extend(["antes"] * 100)
    assert collector.collect(store, "group_1", FakeTrends, headlines) == 1
    assert db.execute("SELECT finished_at FROM scan_runs").fetchall() == [(None,)]


def test_all_searches_failing_is_an_error_without_leaks(turso, capsys):
    db, store, _ = turso
    assert collector.collect(store, "group_1", Broken, lambda c: []) == 1
    assert db.execute("SELECT DISTINCT error_type FROM scan_log").fetchall() == [("rate_limit",)]
    assert SECRET not in capsys.readouterr().out


def test_unknown_group(turso):
    assert collector.collect(turso[1], "otro", FakeTrends, headlines) == 1


def test_a_crash_does_not_print_the_error_text():
    code = (f"import sys, collector; sys.excepthook = collector.quiet_crash\n"
            f"raise ValueError('{SECRET}')")
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    assert done.returncode == 1
    assert SECRET not in done.stdout + done.stderr and "ValueError" in done.stdout


def test_every_cron_has_its_group():
    with open(os.path.join(ROOT, ".github/workflows/collect.yml"), encoding="utf-8") as f:
        workflow = yaml.safe_load(f)
    crons = [c["cron"] for c in workflow[True]["schedule"]]   # YAML: 'on' → True
    script = workflow["jobs"]["collect"]["steps"][-1]["run"]
    mapped = {cron: group for line in script.splitlines() if "GROUP=" in line and ")" in line
              for group in re.findall(r"GROUP=(\w+)", line) for cron in re.findall(r'"([\d *]+)"', line)}
    assert sorted(mapped) == sorted(crons)
    assert sorted(mapped.values()) == sorted([f"group_{i}" for i in range(1, 6)] * 2)
