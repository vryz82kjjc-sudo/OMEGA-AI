"""Persistent request evidence and a local dashboard."""
import json
import os
import sqlite3
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

DB = os.environ.get("RIVER_LIVE_DB", "evolution_live.sqlite")
SERVICES = {"http.mi-inversion": "Mi Inversión IA", "http.agentes": "Agentes",
            "http.omega": "Omega AI", "http.request": "Servicio de prueba"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS observations (
  id TEXT PRIMARY KEY, service TEXT NOT NULL, stamp REAL NOT NULL,
  received REAL NOT NULL, route TEXT NOT NULL, status INTEGER NOT NULL,
  latency REAL NOT NULL, model TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS observations_by_time ON observations(stamp);
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY, event_id TEXT NOT NULL, metric TEXT NOT NULL,
  observed REAL NOT NULL, reference REAL NOT NULL, threshold REAL NOT NULL,
  samples INTEGER NOT NULL, review TEXT NOT NULL DEFAULT 'pending'
);
CREATE TABLE IF NOT EXISTS heartbeat (
  key INTEGER PRIMARY KEY CHECK(key=1), stamp REAL NOT NULL, dropped INTEGER NOT NULL
);
"""


MIGRATIONS = (("observations", "source", "TEXT NOT NULL DEFAULT ''"),
              ("heartbeat", "blocked", "INTEGER NOT NULL DEFAULT 0"))


def initialize(path=DB):
    with closing(sqlite3.connect(path, timeout=10)) as db:
        mode = db.execute("PRAGMA journal_mode").fetchone()[0]
        if mode.lower() != "wal":
            db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
        # Bases de versiones anteriores: añade columnas sin tocar el historial.
        for table, column, definition in MIGRATIONS:
            columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
            if column not in columns:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        db.commit()


def record(db, event, signals):
    model = "bloqueo-ip" if event.get("blocked") else "ventana-p99"
    db.execute("""INSERT INTO observations(id,service,stamp,received,route,status,latency,model,source)
                  VALUES (?,?,?,?,?,?,?,?,?)""",
               (event["id"], event["kind"], event["stamp"], time.time(),
                str(event.get("route", ""))[:200], event["status"], event["latency_ms"], model,
                event.get("source", "")))
    for metric, observed, reference, threshold, samples in signals:
        db.execute("""INSERT INTO alerts(event_id,metric,observed,reference,threshold,samples)
                      VALUES (?,?,?,?,?,?)""",
                   (event["id"], metric, observed, reference, threshold, samples))


def snapshot():
    now = time.time()
    with closing(sqlite3.connect(DB)) as db:
        db.row_factory = sqlite3.Row
        heartbeat = db.execute("SELECT stamp,dropped,blocked FROM heartbeat WHERE key=1").fetchone()
        services = []
        model_table = db.execute("SELECT 1 FROM sqlite_master WHERE name='inline_http_service'").fetchone()
        for kind, name in SERVICES.items():
            recent = dict(db.execute("""SELECT COUNT(*) AS count,
                COALESCE(SUM(status>=500),0) AS errors,
                COALESCE(SUM(model='bloqueo-ip'),0) AS blocks,
                AVG(CASE WHEN model<>'bloqueo-ip' THEN latency END) AS latency
                FROM observations WHERE service=? AND stamp>=?""", (kind, now-3600)).fetchone())
            recent["last"] = db.execute("SELECT MAX(stamp) FROM observations WHERE service=?",
                                        (kind,)).fetchone()[0]
            recent["baseline"] = [dict(r) for r in db.execute(
                "SELECT status,n,mean_ms FROM inline_http_service WHERE kind=? ORDER BY status",
                (kind,))] if model_table else []
            services.append(dict(recent, name=name))
        alerts = [dict(r) for r in db.execute("""SELECT a.*,o.stamp,o.service,o.route,o.model,o.source
            FROM alerts a JOIN observations o ON o.id=a.event_id
            ORDER BY o.stamp DESC,a.id DESC LIMIT 100""")]
        for alert in alerts:
            alert["service"] = SERVICES[alert["service"]]
    return {"now": now, "heartbeat": dict(heartbeat) if heartbeat else None,
            "services": services, "alerts": alerts}


class Panel(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, status, data, content_type="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/":
            self.send(200, Path(__file__).with_name("panel.html").read_bytes(),
                      "text/html; charset=utf-8")
        elif path == "/status":
            self.send(200, json.dumps(snapshot()).encode())
        else:
            self.send_error(404)

    def do_POST(self):
        origin = self.headers.get("Origin", "")
        if origin not in {"http://127.0.0.1:8090", "http://localhost:8090"}:
            self.send_error(403)
            return
        try:
            prefix, alert_id = self.path.rsplit("/", 1)
            size = int(self.headers.get("Content-Length", "0"))
            if prefix != "/alerts" or not 0 < size <= 128:
                raise ValueError
            review = json.loads(self.rfile.read(size))["review"]
            if review not in {"pending", "confirmed", "false_alarm"}:
                raise ValueError
            with closing(sqlite3.connect(DB)) as db, db:
                changed = db.execute("UPDATE alerts SET review=? WHERE id=?",
                                     (review, int(alert_id))).rowcount
            self.send(200 if changed else 404, b"{}")
        except (TypeError, ValueError, KeyError):
            self.send_error(400)


if __name__ == "__main__":
    if os.environ.get("RIVER_DB_PREPARED") != "1":
        initialize()
    ThreadingHTTPServer(("127.0.0.1", 8090), Panel).serve_forever()
