"""HTTP ingress with fixed origins for the services owned by this project."""
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import time
from collections import deque
from queue import Empty, Full, Queue
from threading import Lock, Thread
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
from uuid import uuid4

ORIGINS = {
    "test": "http://127.0.0.1:8081",
    "mi-inversion": "https://mi-inversion-ia.onrender.com",
    "agentes": "https://mi-inversion-ia-agentes.onrender.com",
    "omega": "https://omega-ai-wd4a.onrender.com",
}
API = {
    "agentes": {
        "GET": {"/api/health", "/api/capabilities", "/api/sources"},
        "POST": {"/api/import-listing", "/api/analyze", "/api/research"},
    },
    "omega": {
        "GET": {"/api/healthz", "/api/status"},
        "POST": {"/api/chat"},
    },
}
LEARNER = "http://127.0.0.1:8080/event"
BODY_LIMIT = 4 * 1024 * 1024
RESPONSE_LIMIT = 16 * 1024 * 1024


def setting(name, default, minimum):
    value = int(os.environ.get(name, default))
    if value < minimum:
        raise ValueError(f"{name} debe ser >= {minimum}")
    return value


VERBOSE = os.environ.get("RIVER_VERBOSE") == "1"
# Bloqueo por IP: más de RATE_LIMIT peticiones en RATE_WINDOW s -> 429 durante BLOCK_SECONDS.
RATE_LIMIT = setting("RIVER_RATE_LIMIT", "30", 1)
RATE_WINDOW = setting("RIVER_RATE_WINDOW", "10", 1)
BLOCK_SECONDS = setting("RIVER_BLOCK_SECONDS", "300", 1)
# Detrás de un proxy (Render, Cloudflare...), número de saltos de X-Forwarded-For en los que confiar.
PROXY_HOPS = setting("RIVER_PROXY_HOPS", "0", 0)
# Protección contra conexiones lentas (slowloris).
SOCKET_TIMEOUT = setting("RIVER_SOCKET_TIMEOUT", "10", 1)
MAX_CONNECTIONS = setting("RIVER_MAX_CONNECTIONS", "200", 1)
MAX_CONNECTIONS_PER_IP = setting("RIVER_MAX_CONNECTIONS_PER_IP", "20", 1)
# Clave aleatoria por arranque: el origen se registra seudonimizado, nunca la IP.
SOURCE_KEY = secrets.token_bytes(32)


def pseudonym(ip):
    return hmac.new(SOURCE_KEY, ip.encode(), hashlib.sha256).hexdigest()[:16]


def client_ip(peer, forwarded):
    """IP del cliente. Solo se cree a X-Forwarded-For si RIVER_PROXY_HOPS lo indica."""
    if PROXY_HOPS and forwarded:
        chain = [part.strip() for part in forwarded.split(",") if part.strip()]
        if len(chain) >= PROXY_HOPS:
            candidate = chain[-PROXY_HOPS]
            try:
                return str(ipaddress.ip_address(candidate))
            except ValueError:
                pass
    return peer


class RateLimiter:
    """Ventana deslizante por IP con bloqueo temporal. Memoria acotada."""

    def __init__(self, limit, window, block_seconds, max_tracked=50000):
        self.limit, self.window, self.block_seconds = limit, window, block_seconds
        self.max_tracked = max_tracked
        self.hits = {}
        self.blocked = {}
        self.lock = Lock()
        self.calls = 0

    def purge(self, now):
        for ip in [ip for ip, until in self.blocked.items() if until <= now]:
            del self.blocked[ip]
        for ip in [ip for ip, hits in self.hits.items() if not hits or hits[-1] <= now - self.window]:
            del self.hits[ip]

    def check(self, ip, now=None):
        """Devuelve (permitida, bloqueo_nuevo, peticiones_en_ventana, segundos_restantes)."""
        now = time.monotonic() if now is None else now
        with self.lock:
            self.calls += 1
            if self.calls % 1000 == 0:
                self.purge(now)
            until = self.blocked.get(ip)
            if until is not None:
                if now < until:
                    return False, False, 0, until - now
                del self.blocked[ip]
            hits = self.hits.get(ip)
            if hits is None:
                if len(self.hits) + len(self.blocked) >= self.max_tracked:
                    self.purge(now)
                    if len(self.hits) + len(self.blocked) >= self.max_tracked:
                        return True, False, 0, 0   # memoria llena: no se bloquea a ciegas
                hits = self.hits[ip] = deque()
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            hits.append(now)
            if len(hits) > self.limit:
                count = len(hits)
                del self.hits[ip]
                self.blocked[ip] = now + self.block_seconds
                return False, True, count, self.block_seconds
            return True, False, len(hits), 0


limiter = RateLimiter(RATE_LIMIT, RATE_WINDOW, BLOCK_SECONDS)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class ServerHandler(BaseHTTPRequestHandler):
    timeout = SOCKET_TIMEOUT   # cada lectura del socket tiene plazo: corta las conexiones lentas

    def reply(self, status, body, content_type="application/json", request_id=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if request_id:
            self.send_header("X-River-Request", request_id)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class Backend(ServerHandler):
    def do_GET(self):
        self.reply(200, json.dumps({"service": "river-test-backend",
                                    "request_id": self.headers["X-River-Request"]}).encode())


class Gateway(ServerHandler):
    def do_GET(self):
        if self.admit():
            self.proxy()

    def do_POST(self):
        if self.admit():
            self.proxy()

    def admit(self):
        """Aplica el límite por IP antes de leer el cuerpo o contactar con el origen."""
        ip = client_ip(self.client_address[0], self.headers.get("X-Forwarded-For"))
        self.source = pseudonym(ip)
        allowed, new_block, count, remaining = limiter.check(ip)
        if allowed:
            return True
        token = uuid4().hex
        if new_block:
            # Un evento por bloqueo (no uno por petición): el colector no se satura.
            target = urlsplit(self.path)
            route = self.route(target.path) if not target.netloc else None
            kind = "http.request" if route is None or route[0] == "test" else f"http.{route[0]}"
            telemetry.submit({"id": token * 2, "kind": kind, "stamp": time.time(),
                              "status": 429, "latency_ms": 0.0,
                              "route": target.path[:200], "blocked": True,
                              "count": count, "limit": RATE_LIMIT, "source": self.source})
            print("RIVER_BLOQUEO", f"ip={ip}", f"origen={self.source}",
                  f"peticiones={count}/{RATE_WINDOW}s", f"durante={BLOCK_SECONDS}s", flush=True)
        else:
            telemetry.count_blocked()
        body = b'{"error":"too many requests"}'
        self.send_response(429)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Retry-After", str(max(1, int(remaining + 0.999))))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True
        return False

    def route(self, path):
        if path == "/" and self.command == "GET":
            return "test", "/"
        prefix, _, tail = path.lstrip("/").partition("/")
        if prefix in ORIGINS and prefix != "test" and self.command == "GET":
            if not tail or tail == "index.html":
                return prefix, "/"
        for service, methods in API.items():
            if path in methods.get(self.command, set()):
                return service, path
        return None

    def proxy(self):
        target = urlsplit(self.path)
        route = self.route(target.path) if not target.netloc else None
        if route is None:
            rejected.note(self.command, target.path)
            self.send_error(404)
            return
        service, path = route
        payload = None
        headers = {}
        if self.command == "POST":
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if self.headers.get("Transfer-Encoding") or not 0 < size <= BODY_LIMIT:
                    self.send_error(413)
                    return
                self.connection.settimeout(10)
                payload = self.rfile.read(size)
            except (OSError, ValueError):
                self.send_error(400)
                return
            if len(payload) != size:
                self.send_error(400)
                return
            headers["Content-Type"] = self.headers.get("Content-Type", "application/json")
        token = uuid4().hex
        headers["X-River-Request"] = token
        headers["X-River-Origin"] = "gateway"
        start = time.monotonic()
        content_type = "application/json"
        try:
            query = "?" + target.query if target.query else ""
            request = Request(ORIGINS[service] + path + query, data=payload, headers=headers,
                              method=self.command)
            try:
                response = build_opener(NoRedirect()).open(request, timeout=25)
            except HTTPError as error:
                response = error
            with response:
                status = response.code
                content_type = response.headers.get("Content-Type", content_type)
                body = response.read(RESPONSE_LIMIT + 1)
            if service == "mi-inversion" and "text/html" in content_type:
                start_marker = b"<!-- RIVER-REDIRECT-START -->"
                end_marker = b"<!-- RIVER-REDIRECT-END -->"
                before, marker, rest = body.partition(start_marker)
                if marker and end_marker in rest:
                    body = before + rest.partition(end_marker)[2]
            if len(body) > RESPONSE_LIMIT or 300 <= status < 400:
                raise OSError("unsupported upstream response")
        except OSError:
            status, body = 502, b'{"error":"upstream unavailable"}'
            content_type = "application/json"
        duration = round((time.monotonic() - start) * 1000, 2)
        kind = "http.request" if service == "test" else f"http.{service}"
        event = {"id": token * 2, "kind": kind, "stamp": time.time(),
                 "status": status, "latency_ms": duration}
        event["route"] = path
        event["source"] = self.source
        queued = telemetry.submit(event)
        if VERBOSE:
            print("RIVER_INLINE", token, f"service={service}", f"status={status}",
                  f"upstream_ms={duration}", f"queued={queued}", flush=True)
        self.reply(status, body, content_type, token)


class RejectedRoutes:
    """Anota (una vez) las rutas que el proxy rechaza, para decidir si falta alguna legítima."""

    def __init__(self, limit=200):
        self.seen, self.limit, self.lock = set(), limit, Lock()

    def note(self, method, path):
        key = f"{method} {path[:120]}"
        with self.lock:
            if key in self.seen or len(self.seen) >= self.limit:
                return
            self.seen.add(key)
        print("RIVER_RUTA_RECHAZADA", key, flush=True)


rejected = RejectedRoutes()


class Telemetry:
    def __init__(self):
        self.events = Queue(maxsize=1024)
        self.lock = Lock()
        self.dropped = 0
        self.blocked = 0

    def drop(self):
        with self.lock:
            self.dropped += 1

    def count_blocked(self):
        with self.lock:
            self.blocked += 1

    def submit(self, event):
        try:
            self.events.put_nowait(event)
            return True
        except Full:
            self.drop()
            return False

    def send(self, url, event):
        request = Request(url, data=json.dumps(event).encode(),
                          headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=2):
            pass

    def run(self):
        heartbeat_at = 0
        while True:
            if time.monotonic() >= heartbeat_at:
                with self.lock:
                    beat = {"dropped": self.dropped, "blocked": self.blocked}
                try:
                    self.send(LEARNER.rsplit("/", 1)[0] + "/heartbeat", beat)
                except OSError:
                    pass
                heartbeat_at = time.monotonic() + 5
            try:
                event = self.events.get(timeout=1)
            except Empty:
                continue
            try:
                self.send(LEARNER, event)
            except OSError:
                self.drop()


telemetry = Telemetry()


class GatewayServer(ThreadingHTTPServer):
    """Servidor con tope global y por IP de conexiones simultáneas."""
    daemon_threads = True
    request_queue_size = 128

    def __init__(self, *args, **kwargs):
        self.active = {}
        self.total = 0
        self.slots = Lock()
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        ip = client_address[0]
        # Detrás de un proxy todas las conexiones llegan desde él: solo vale el tope global.
        per_ip = MAX_CONNECTIONS_PER_IP if not PROXY_HOPS else MAX_CONNECTIONS
        with self.slots:
            if self.total >= MAX_CONNECTIONS or self.active.get(ip, 0) >= per_ip:
                full = True
            else:
                full = False
                self.total += 1
                self.active[ip] = self.active.get(ip, 0) + 1
        if full:
            telemetry.count_blocked()
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.release(ip)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.release(client_address[0])

    def release(self, ip):
        with self.slots:
            self.total -= 1
            left = self.active.get(ip, 1) - 1
            if left:
                self.active[ip] = left
            else:
                self.active.pop(ip, None)


def serve_gateway():
    Thread(target=telemetry.run, daemon=True).start()
    print("RIVER_PROTECCION", f"limite={RATE_LIMIT}/{RATE_WINDOW}s", f"bloqueo={BLOCK_SECONDS}s",
          f"proxy_hops={PROXY_HOPS}", f"conexiones={MAX_CONNECTIONS}",
          f"por_ip={MAX_CONNECTIONS_PER_IP}", f"timeout={SOCKET_TIMEOUT}s", flush=True)
    GatewayServer((os.environ.get("RIVER_BIND", "0.0.0.0"), int(os.environ.get("PORT", "8000"))),
                  Gateway).serve_forever()


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8081), Backend).serve_forever()
