"""Prueba de extremo a extremo del proxy de RIVER: arranque, bloqueo por IP, conexiones
lentas, migración de una base antigua, panel y registro.

Uso: python3 pruebas/prueba_proxy.py     (Linux: simula varias IP con 127.0.0.x; usa los puertos
8000, 8080, 8081 y 8090, así que cierra RIVER antes)
"""
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
OLD_SCHEMA = """
CREATE TABLE observations (id TEXT PRIMARY KEY, service TEXT NOT NULL, stamp REAL NOT NULL,
  received REAL NOT NULL, route TEXT NOT NULL, status INTEGER NOT NULL,
  latency REAL NOT NULL, model TEXT NOT NULL);
CREATE TABLE alerts (id INTEGER PRIMARY KEY, event_id TEXT NOT NULL, metric TEXT NOT NULL,
  observed REAL NOT NULL, reference REAL NOT NULL, threshold REAL NOT NULL,
  samples INTEGER NOT NULL, review TEXT NOT NULL DEFAULT 'pending');
CREATE TABLE heartbeat (key INTEGER PRIMARY KEY CHECK(key=1), stamp REAL NOT NULL, dropped INTEGER NOT NULL);
INSERT INTO observations VALUES ('old1','http.request',1700000000,1700000000,'/',200,12.5,'ewma-1');
INSERT INTO alerts(event_id,metric,observed,reference,threshold,samples) VALUES ('old1','latency_ms',90,10,30,40);
"""
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'OK ' if ok else 'FALLO'} {name}{' · ' + detail if detail else ''}", flush=True)


def get(url, source="127.0.0.1"):
    """GET con IP de origen elegida (Linux acepta cualquier 127.x.x.x)."""
    host, port = "127.0.0.1", int(url.split(":")[2].split("/")[0])
    path = "/" + url.split("/", 3)[3] if url.count("/") > 2 else "/"
    with socket.create_connection((host, port), timeout=5, source_address=(source, 0)) as s:
        s.sendall(f"GET {path} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n".encode())
        data = b""
        while chunk := s.recv(65536):
            data += chunk
    head = data.split(b"\r\n\r\n", 1)[0].decode()
    if not head:
        return 0, ""          # conexión cerrada sin respuesta
    return int(head.split()[1]), head


def status():
    with urlopen("http://127.0.0.1:8090/status", timeout=3) as r:
        return json.load(r)


def unit_tests():
    import inline_gateway as g
    lim = g.RateLimiter(limit=3, window=10, block_seconds=60, max_tracked=2)
    seq = [lim.check("a", now=t)[0] for t in (0, 1, 2, 3)]
    check("Limitador: bloquea la 4.ª petición en la ventana", seq == [True, True, True, False], str(seq))
    check("Limitador: sigue bloqueado antes de 60 s", lim.check("a", now=50)[0] is False)
    check("Limitador: libera tras el bloqueo", lim.check("a", now=64)[0] is True)
    lim.check("b", now=64)
    check("Limitador: memoria llena no bloquea a ciegas", lim.check("c", now=64)[0] is True)
    old = g.PROXY_HOPS
    g.PROXY_HOPS = 0
    check("IP real: sin proxy se ignora X-Forwarded-For (no se puede falsificar)",
          g.client_ip("10.0.0.5", "1.2.3.4") == "10.0.0.5")
    g.PROXY_HOPS = 1
    check("IP real: con 1 proxy se toma la última de la cadena",
          g.client_ip("10.0.0.5", "6.6.6.6, 1.2.3.4") == "1.2.3.4")
    check("IP real: valor basura se descarta", g.client_ip("10.0.0.5", "nada") == "10.0.0.5")
    g.PROXY_HOPS = old
    from start_panel import LogSink
    folder = tempfile.mkdtemp()
    sink = LogSink(os.path.join(folder, "r.log"), max_bytes=1000, console=False)
    for i in range(105):
        sink.write("x" * 50)
    sink.close()
    files = sorted(os.listdir(folder))
    sizes = [os.path.getsize(os.path.join(folder, f)) for f in files]
    check("Registro: rota y no pasa de 2 archivos acotados",
          files == ["r.log", "r.log.1"] and max(sizes) < 1100 and sizes[0] > 0, f"{files} {sizes}")


def end_to_end():
    folder = Path(tempfile.mkdtemp(prefix="river_proxy_"))
    db = folder / "antigua.sqlite"
    with sqlite3.connect(db) as con:
        con.executescript(OLD_SCHEMA)
    env = dict(os.environ, RIVER_LIVE_DB=str(db), RIVER_RATE_LIMIT="30", RIVER_RATE_WINDOW="10",
               RIVER_BLOCK_SECONDS="5", RIVER_SOCKET_TIMEOUT="2", RIVER_MAX_CONNECTIONS_PER_IP="20")
    log = folder / "RIVER_ARRANQUE.log"
    proc = subprocess.Popen([sys.executable, "-u", "start_panel.py", "--log", str(log)], cwd=HERE, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        for _ in range(100):
            if proc.poll() is not None or (log.exists() and "Panel:" in log.read_text(encoding="utf-8")):
                break
            time.sleep(0.2)
        check("Arranque con una base de la versión anterior", proc.poll() is None
              and "Panel:" in log.read_text(encoding="utf-8"))
        if proc.poll() is not None:
            print(log.read_text(encoding="utf-8"))
            return

        codes = []
        for _ in range(10):
            codes.append(get("http://127.0.0.1:8000/")[0])
            time.sleep(0.3)
        check("Tráfico normal: 10 visitas pausadas pasan", codes == [200] * 10, str(codes))

        flood = [get("http://127.0.0.1:8000/")[0] for _ in range(60)]
        passed = flood.count(200)
        check("Ataque: 60 peticiones seguidas desde una IP -> se bloquea a partir de la 31.ª",
              passed == 20 and flood[20:] == [429] * 40, f"{passed} pasan, {flood.count(429)} con 429")
        code, head = get("http://127.0.0.1:8000/")
        check("Bloqueo: responde 429 con Retry-After", code == 429 and "Retry-After:" in head)
        code_other, _ = get("http://127.0.0.1:8000/", source="127.0.0.2")
        check("Otra IP no se ve afectada por el bloqueo", code_other == 200)
        time.sleep(3)
        data = status()
        blocks = [a for a in data["alerts"] if a["metric"] == "ip_blocked"]
        check("Panel: alerta 'IP bloqueada' con origen seudonimizado",
              len(blocks) == 1 and len(blocks[0]["source"]) == 16 and "127" not in blocks[0]["source"],
              json.dumps(blocks[:1], ensure_ascii=False)[:160])
        check("Panel: contador de peticiones bloqueadas", data["heartbeat"]["blocked"] >= 40,
              str(data["heartbeat"]))
        legacy = [a for a in data["alerts"] if a["event_id"] == "old1"]
        check("Migración: se conserva la alerta antigua", len(legacy) == 1)
        time.sleep(3)
        check("El bloqueo caduca y la IP vuelve a pasar", get("http://127.0.0.1:8000/")[0] == 200)

        slow = []
        for _ in range(25):
            s = socket.create_connection(("127.0.0.1", 8000), timeout=5)
            s.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n")      # cabeceras sin terminar
            slow.append(s)
        time.sleep(0.5)
        refused = 0
        for s in slow[20:]:
            s.settimeout(1)
            try:
                refused += s.recv(1) == b""
            except (ConnectionResetError, socket.timeout):
                refused += 1
        check("Slowloris: una IP no pasa de 20 conexiones abiertas", refused == 5, f"{refused}/5 rechazadas")
        check("Slowloris: una visita legítima entra durante el ataque",
              get("http://127.0.0.1:8000/", source="127.0.0.3")[0] == 200)
        time.sleep(3)
        closed = 0
        for s in slow[:20]:
            s.settimeout(1)
            try:
                closed += s.recv(4096) == b""          # el servidor cerró la conexión
            except ConnectionResetError:
                closed += 1
            except socket.timeout:
                pass                                    # sigue abierta: fallo
        for s in slow:
            s.close()
        check("Slowloris: el servidor corta las conexiones lentas tras el plazo", closed == 20, f"{closed}/20")
        check("Tras el ataque lento la IP vuelve a conectar", get("http://127.0.0.1:8000/")[0] == 200)

        get("http://127.0.0.1:8000/no-existe.js", source="127.0.0.4")
        get("http://127.0.0.1:8000/no-existe.js", source="127.0.0.4")
        try:
            urlopen(Request("http://127.0.0.1:8090/alerts/1", data=b'{"review":"confirmed"}',
                            headers={"Origin": "http://evil.example"}), timeout=3)
            csrf = 200
        except HTTPError as e:
            csrf = e.code
        check("Panel: rechaza cambios desde otra web", csrf == 403)
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    time.sleep(1)
    leftovers = [port for port in (8000, 8080, 8081, 8090)
                 if socket.socket().connect_ex(("127.0.0.1", port)) == 0]
    check("Al detener RIVER no quedan procesos huérfanos", not leftovers, str(leftovers))
    text = log.read_text(encoding="utf-8")
    check("Registro: contiene el bloqueo con la IP para el administrador", "RIVER_BLOQUEO ip=127.0.0.1" in text)
    check("Registro: sin líneas por petición ni por consulta del panel",
          "RIVER_INLINE" not in text and "GET /status" not in text and "EVOLUTION_PUSH_LEARN" not in text)
    check("Registro: ruta rechazada anotada una sola vez", text.count("RIVER_RUTA_RECHAZADA GET /no-existe.js") == 1)
    print(f"   (registro: {len(text.splitlines())} líneas)")


if __name__ == "__main__":
    unit_tests()
    end_to_end()
    print(f"\n{sum(results)}/{len(results)} comprobaciones correctas")
    sys.exit(0 if all(results) else 1)
