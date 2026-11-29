"""Receive pushed Cowrie events and learn their arrival intervals."""
import hashlib
import json
import math
import os
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.request import Request, urlopen

from observatory import initialize, record

STREAM = "wss://honeypotlive.cc/ws/"
ORIGIN = "https://honeypotlive.cc"
LEARNER = "http://127.0.0.1:8080/event"
DB = os.environ.get("RIVER_LIVE_DB", "evolution_live.sqlite")
HTTP_KINDS = {"http.request", "http.mi-inversion", "http.agentes", "http.omega"}
KINDS = {"session.connect", "login.failed", "login.success"} | HTTP_KINDS
VERBOSE = os.environ.get("RIVER_VERBOSE") == "1"

# Ráfagas: peticiones por ventana fija de RATE_BUCKET segundos.
RATE_BUCKET = 10
RATE_WARMUP = 30          # ventanas observadas (incluidas las vacías) antes de alertar
RATE_ALPHA = 0.05
RATE_MAX_GAP = 360        # ventanas vacías que se aplican como máximo tras un silencio
RATE_MIN = int(os.environ.get("RIVER_BURST_MIN", "20"))

# Latencia: percentiles de una ventana de referencia por servicio y estado.
# Una petición lenta suelta no es un problema; 8 de las 10 últimas, sí.
LAT_WINDOW = 256
LAT_WARMUP = 50
LAT_RECENT = 10           # últimas peticiones que se miran
LAT_TRIGGER = 8           # avisa si al menos 8 de las 10 últimas son lentas
LAT_RESET = 2             # el episodio termina cuando quedan 2 o menos lentas
LAT_MIN_EXTRA_MS = 20.0


def percentile(values, q):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))]


def latency_limit(window):
    """Lenta = por encima del p99 habitual y al menos el doble de la mediana (y +20 ms)."""
    median = percentile(window, 0.5)
    return median, max(percentile(window, 0.99), 2 * median, median + LAT_MIN_EXTRA_MS)


def learn_http(db, event, signals):
    status, latency = event["status"], event["latency_ms"]
    db.execute("""CREATE TABLE IF NOT EXISTS inline_http_service
               (kind TEXT, status INTEGER, n INTEGER, mean_ms REAL, variance REAL,
                PRIMARY KEY(kind, status))""")
    db.execute("""CREATE TABLE IF NOT EXISTS inline_latency
               (kind TEXT, status INTEGER, state TEXT NOT NULL, PRIMARY KEY(kind, status))""")
    kind = event["kind"]
    row = db.execute("SELECT state FROM inline_latency WHERE kind=? AND status=?",
                     (kind, status)).fetchone()
    state = json.loads(row[0]) if row else {"window": [], "recent": "", "alerted": 0}
    anomaly = False
    sample = latency
    if len(state["window"]) >= LAT_WARMUP:
        median, limit = latency_limit(state["window"])
        state["recent"] = (state["recent"] + ("1" if latency > limit else "0"))[-LAT_RECENT:]
        slow = state["recent"].count("1")
        # Un aviso por episodio, con histéresis para no repetirlo en bucle.
        if not state["alerted"] and slow >= LAT_TRIGGER:
            state["alerted"], anomaly = 1, True
            signals.append(("latency_ms", latency, median, limit, len(state["window"])))
        elif state["alerted"] and slow <= LAT_RESET:
            state["alerted"] = 0
        sample = min(latency, limit)   # lo anómalo no enseña a la referencia
    state["window"] = (state["window"] + [round(sample, 3)])[-LAT_WINDOW:]
    db.execute("INSERT OR REPLACE INTO inline_latency VALUES (?,?,?)",
               (kind, status, json.dumps(state, separators=(",", ":"))))
    # Media informativa para el panel (no decide alertas).
    previous = db.execute("SELECT n,mean_ms,variance FROM inline_http_service WHERE kind=? AND status=?",
                          (kind, status)).fetchone()
    n, mean, variance = previous or (0, sample, 0.0)
    alpha = 1 / (n + 1) if n < 12 else 0.1
    delta = sample - mean
    mean += alpha * delta
    variance = (1 - alpha) * (variance + alpha * delta * delta)
    db.execute("INSERT OR REPLACE INTO inline_http_service VALUES (?,?,?,?,?)",
               (kind, status, n + 1, mean, variance))
    return {"status": status, "latency_ms": latency, "status_samples": n + 1,
            "mean_latency_ms": round(mean, 3), "latency_anomaly": anomaly}


def rate_limit(n, mean, variance):
    # Conteos: la dispersión natural es como mínimo la de Poisson (varianza = media).
    # Además exige al menos el doble de lo habitual: un pico estadístico no es un ataque.
    return max(RATE_MIN, 2 * mean, mean + 5 * math.sqrt(max(variance, mean, 1.0)))


def learn_rate(db, kind, stamp, signals):
    db.execute("""CREATE TABLE IF NOT EXISTS push_rate
               (kind TEXT PRIMARY KEY, bucket INTEGER NOT NULL, count INTEGER NOT NULL,
                n INTEGER NOT NULL, mean REAL NOT NULL, variance REAL NOT NULL,
                alerted INTEGER NOT NULL)""")
    bucket = int(stamp // RATE_BUCKET)
    row = db.execute("SELECT bucket,count,n,mean,variance,alerted FROM push_rate WHERE kind=?",
                     (kind,)).fetchone()
    current, count, n, mean, variance, alerted = row or (bucket, 0, 0, 0.0, 0.0, 0)
    if bucket < current:
        return False                      # evento atrasado: no altera ventanas cerradas

    def close(value, n, mean, variance):
        if n >= RATE_WARMUP:
            value = min(value, rate_limit(n, mean, variance))
        alpha = 1 / (n + 1) if n < RATE_WARMUP else RATE_ALPHA
        delta = value - mean
        mean += alpha * delta
        return n + 1, mean, (1 - alpha) * (variance + alpha * delta * delta)

    if bucket > current:
        n, mean, variance = close(count, n, mean, variance)
        for _ in range(min(bucket - current - 1, RATE_MAX_GAP)):
            n, mean, variance = close(0, n, mean, variance)
        count, alerted = 0, 0
    count += 1
    limit = rate_limit(n, mean, variance)
    anomaly = n >= RATE_WARMUP and count > limit and not alerted
    if anomaly:
        alerted = 1
        signals.append(("rate_10s", count, mean, limit, n))
    db.execute("INSERT OR REPLACE INTO push_rate VALUES (?,?,?,?,?,?,?)",
               (kind, bucket, count, n, mean, variance, alerted))
    return anomaly


def learn(event):
    kind, stamp = event["kind"], event["stamp"]
    with closing(sqlite3.connect(DB, timeout=10)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS push_seen (id TEXT PRIMARY KEY, stamp REAL)")
        db.execute("""CREATE TABLE IF NOT EXISTS push_baseline
                   (kind TEXT PRIMARY KEY, n INTEGER, last REAL, gaps INTEGER,
                    mean REAL, variance REAL)""")
        if not db.execute("INSERT OR IGNORE INTO push_seen VALUES (?,?)",
                          (event["id"], stamp)).rowcount:
            return {"learned": False}
        db.execute("DELETE FROM push_seen WHERE stamp < ?", (time.time() - 600,))
        # Intervalo medio: solo informativo. Ya no genera alertas.
        previous = db.execute(
            "SELECT n,last,gaps,mean,variance FROM push_baseline WHERE kind=?", (kind,)
        ).fetchone()
        n, last, gaps, mean, variance = previous or (0, stamp, 0, 0.0, 0.0)
        gap = stamp - last
        if n and gap > 0:
            alpha = 1 / (gaps + 1) if gaps < 12 else 0.1
            delta = gap - mean
            mean += alpha * delta
            variance = (1 - alpha) * (variance + alpha * delta * delta)
            gaps += 1
        db.execute("INSERT OR REPLACE INTO push_baseline VALUES (?,?,?,?,?,?)",
                   (kind, n + 1, max(stamp, last), gaps, mean, variance))
        signals = []
        burst = learn_rate(db, kind, stamp, signals)
        http = {}
        if kind in HTTP_KINDS and "status" in event:
            if event.get("blocked"):
                signals.append(("ip_blocked", event["count"], event["limit"], event["limit"], 0))
            else:
                http = learn_http(db, event, signals)
            record(db, event, signals)
    result = {"learned": True, "kind": kind, "events": n + 1, "intervals": gaps,
              "mean_interval_s": round(mean, 3) if gaps else None, "burst": burst, **http}
    if signals:
        result["signals"] = [s[0] for s in signals]
    return result


def valid_event(event):
    if (event["kind"] not in KINDS or type(event["id"]) is not str or len(event["id"]) != 64
            or not time.time() - 300 <= event["stamp"] <= time.time() + 10):
        return False
    if event["kind"] in HTTP_KINDS and "status" in event:
        if (type(event["status"]) is not int or not 100 <= event["status"] <= 599
                or not 0 <= event["latency_ms"] <= 60000):
            return False
        source = event.get("source", "")
        if (type(source) is not str or len(source) > 32
                or any(c not in "0123456789abcdef" for c in source)):
            return False
        if event.get("blocked"):
            if (event["blocked"] is not True or type(event.get("count")) is not int
                    or type(event.get("limit")) is not int or event["status"] != 429):
                return False
    return True


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        if self.path == "/heartbeat":
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 128:
                    raise ValueError
                beat = json.loads(self.rfile.read(size))
                dropped, blocked = beat["dropped"], beat.get("blocked", 0)
                if (type(dropped) is not int or dropped < 0
                        or type(blocked) is not int or blocked < 0):
                    raise ValueError
                with closing(sqlite3.connect(DB, timeout=10)) as db, db:
                    db.execute("INSERT OR REPLACE INTO heartbeat(key,stamp,dropped,blocked) "
                               "VALUES (1,?,?,?)", (time.time(), dropped, blocked))
            except (ValueError, TypeError, KeyError):
                self.send_error(400)
                return
            self.send_response(204)
            self.end_headers()
            return
        if self.path != "/event":
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 1024:
                raise ValueError
            event = json.loads(self.rfile.read(size))
            if not valid_event(event):
                raise ValueError
            result = learn(event)
        except (ValueError, TypeError, KeyError):
            self.send_error(400)
            return
        body = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        if result.get("signals"):
            print("RIVER_ALERTA", event["kind"], ",".join(result["signals"]), flush=True)
        elif result["learned"] and VERBOSE:
            print("EVOLUTION_PUSH_LEARN", body.decode(), flush=True)


def run_evolution():
    if os.environ.get("RIVER_DB_PREPARED") != "1":
        initialize()
    server = HTTPServer(("127.0.0.1", 8080), Handler)
    print("EVOLUTION_PUSH_READY", flush=True)
    server.serve_forever()


def run_river():
    from websockets.sync.client import connect

    delay = 3
    while True:
        try:
            with connect(STREAM, origin=ORIGIN, open_timeout=15,
                         ping_interval=25, max_size=262144) as stream:
                print("RIVER_STREAM_CONNECTED", flush=True)
                delay = 3
                for message in stream:
                    try:
                        event = metadata(json.loads(message))
                    except (ValueError, TypeError, KeyError, AttributeError):
                        continue
                    if event is None:
                        continue
                    request = Request(LEARNER, data=json.dumps(event).encode(),
                                      headers={"Content-Type": "application/json"})
                    with urlopen(request, timeout=5) as response:
                        result = json.load(response)
                    if result["learned"]:
                        print("RIVER_PUSH", event["kind"], flush=True)
        except Exception as error:
            print("RIVER_STREAM_RECONNECT", type(error).__name__,
                  getattr(getattr(error, "response", None), "status_code", ""), flush=True)
        time.sleep(delay)
        delay = min(delay * 2, 60)
