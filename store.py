"""
Base de datos (Turso) por HTTP: el plan de búsquedas, las filas y el diario de cada run.

Las tablas las crea y las lee el programa que usa los datos; aquí solo se escriben.
"""
import json

import requests


class Turso:
    def __init__(self, url: str, token: str):
        self._url = url.replace("libsql://", "https://") + "/v2/pipeline"
        self._session = requests.Session()
        self._session.headers["Authorization"] = f"Bearer {token}"

    @staticmethod
    def _encode(value):
        if value is None:
            return {"type": "null"}
        if isinstance(value, int):
            return {"type": "integer", "value": str(value)}
        return {"type": "text", "value": str(value)}

    def execute(self, sql: str, params=()) -> list:
        """Una sentencia, que se confirma sola. Devuelve las filas."""
        reply = self._session.post(self._url, timeout=90, json={"requests": [
            {"type": "execute", "stmt": {"sql": sql, "args": [self._encode(p) for p in params]}},
            {"type": "close"}]})
        reply.raise_for_status()
        result = reply.json()["results"][0]
        if result["type"] == "error":
            raise RuntimeError(result["error"]["message"])
        return [tuple(int(c["value"]) if c["type"] == "integer" else c.get("value") for c in row)
                for row in result["response"]["result"]["rows"]]


class Store:
    def __init__(self, db):
        self.db = db

    def plan(self) -> dict:
        rows = self.db.execute("SELECT plan_json FROM scan_plan WHERE id = 1")
        return json.loads(rows[0][0]) if rows else {}

    def last_scans(self) -> dict:
        """(país, término) → última vez que trajo datos, en los últimos dos días."""
        rows = self.db.execute(
            "SELECT country_code, term, MAX(timestamp) FROM trends "
            "WHERE timestamp >= datetime('now', '-2 days') AND data_type != 'trending_rss' "
            "GROUP BY country_code, term")
        return {(country, term): last for country, term, last in rows}

    def start_run(self, run_id: str, group: str, now: str, planned: int):
        self.db.execute("INSERT OR IGNORE INTO scan_runs (run_id, group_name, started_at, planned) "
                        "VALUES (?, ?, ?, ?)", (run_id, group, now, planned))

    def finish_run(self, run_id: str, now: str):
        self.db.execute("UPDATE scan_runs SET finished_at = ? WHERE run_id = ?", (now, run_id))

    def save_scan(self, run_id: str, group: str, scan: dict):
        """
        Guarda una búsqueda: sus filas y su línea en el diario del run. Se puede repetir
        si falló a medias: las filas van en una sola sentencia y no se insertan dos veces.
        """
        where = (scan["country"], scan["timestamp"], scan["term"])
        if scan["rows"] and not self.db.execute(
                "SELECT COUNT(*) FROM trends WHERE country_code = ? AND timestamp = ? AND term = ?",
                where)[0][0]:
            values = [v for kind, title, value, link in scan["rows"]
                      for v in (scan["timestamp"], scan["term"], scan["country"], scan["name"],
                                kind, title, value, link, group)]
            self.db.execute(
                "INSERT INTO trends (timestamp, term, country_code, country_name, data_type, title, "
                "value, link, run_group) VALUES "
                + ", ".join(["(?, ?, ?, ?, ?, ?, ?, ?, ?)"] * len(scan["rows"])), values)
        self.db.execute(
            "INSERT OR REPLACE INTO scan_log (run_id, position, country_code, country_name, term, "
            "timestamp, saved_at, rows, error_type) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, scan["position"], scan["country"], scan["name"], scan["term"],
             scan["timestamp"], scan["saved_at"], len(scan["rows"]), scan["error"]))

    def save_headlines(self, run_id: str, country: str, titles: list):
        self.db.execute("INSERT OR REPLACE INTO scan_headlines (run_id, country_code, titles_json) "
                        "VALUES (?, ?, ?)", (run_id, country, json.dumps(titles, ensure_ascii=False)))
