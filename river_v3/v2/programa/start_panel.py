"""Start the gateway, learner, test service and dashboard from one command."""
import json
import os
import signal
import socket
import sqlite3
import tempfile
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from urllib.request import urlopen
import webbrowser
from threading import Lock, Thread

from observatory import initialize

LOG_MAX_BYTES = 5 * 1024 * 1024


class LogSink:
    """Escribe en la consola y, si se pide, en un registro que rota al llegar a 5 MB."""

    def __init__(self, path=None, max_bytes=LOG_MAX_BYTES, console=True):
        self.path, self.max_bytes, self.console, self.lock = path, max_bytes, console, Lock()
        self.file = open(path, "a", encoding="utf-8") if path else None

    def write(self, line):
        if not line.endswith("\n"):
            line += "\n"
        with self.lock:
            if self.console:
                try:
                    sys.stdout.write(line)
                    sys.stdout.flush()
                except (OSError, ValueError):
                    pass
            if self.file is None:
                return
            self.file.write(line)
            self.file.flush()
            if self.file.tell() >= self.max_bytes:
                self.file.close()
                Path(self.path).replace(Path(str(self.path) + ".1"))
                self.file = open(self.path, "a", encoding="utf-8")

    def close(self):
        with self.lock:
            if self.file:
                self.file.close()
                self.file = None


def pump(process, sink):
    for line in process.stdout:
        sink.write(line)


def log_path(argv):
    if "--log" not in argv:
        return None
    index = argv.index("--log")
    if index + 1 >= len(argv):
        raise SystemExit("Falta la ruta después de --log")
    return Path(argv[index + 1]).expanduser().resolve()


def check_ports(port):
    ports = (8080, 8081, port, 8090)
    if len(set(ports)) != len(ports):
        raise RuntimeError("PORT coincide con un puerto interno de RIVER.")
    for number in ports:
        with socket.socket() as connection:
            connection.settimeout(0.25)
            if connection.connect_ex(("127.0.0.1", number)) == 0:
                raise RuntimeError(f"Puerto {number} ocupado. Cierra instancias anteriores de RIVER.")


def wait_for_panel(processes, started):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        for process in processes:
            if process.poll() is not None:
                raise RuntimeError(f"{process.args[2]} terminó durante el arranque. Revisa el error anterior.")
        try:
            with urlopen("http://127.0.0.1:8090/status", timeout=0.4) as response:
                heartbeat = json.load(response)["heartbeat"]
                if heartbeat and heartbeat["stamp"] >= started:
                    return
        except (OSError, ValueError):
            pass
        time.sleep(0.2)
    raise RuntimeError("El panel no recibió el pulso del colector en 15 segundos.")


def prepare_database(root, env):
    legacy = root / "evolution_live.sqlite"
    configured = env.get("RIVER_LIVE_DB")
    if configured:
        path = Path(configured).expanduser()
        if not path.is_absolute():
            path = root / path
    elif os.name == "nt" and env.get("LOCALAPPDATA"):
        path = Path(env["LOCALAPPDATA"]) / "RIVER" / legacy.name
    else:
        path = legacy
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not configured and path != legacy and not path.exists() and legacy.is_file():
        fd, filename = tempfile.mkstemp(suffix=".sqlite", dir=path.parent)
        os.close(fd)
        copy = Path(filename)
        try:
            with closing(sqlite3.connect(legacy.as_uri() + "?mode=ro", uri=True)) as source:
                with closing(sqlite3.connect(copy)) as dest:
                    source.backup(dest, pages=128, progress=backup_progress(time.monotonic() + 10))
            if not path.exists():
                copy.replace(path)
        finally:
            copy.unlink(missing_ok=True)
    initialize(path)
    env["RIVER_LIVE_DB"] = str(path)
    env["RIVER_DB_PREPARED"] = "1"
    return path


def backup_progress(deadline):
    def check(_status, _remaining, _total):
        if time.monotonic() >= deadline:
            raise RuntimeError("La base anterior sigue ocupada. Cierra RIVER antes de copiarla.")
    return check


def stop(_signum, _frame):
    raise SystemExit(0)


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    # Si alguien termina este proceso (kill, gestor de servicios), cierra también los hijos.
    signal.signal(signal.SIGTERM, stop)
    sink = LogSink(log_path(sys.argv[1:]))
    root = Path(__file__).resolve().parent
    env = dict(os.environ)
    env.setdefault("RIVER_BIND", "127.0.0.1")
    env["PYTHONIOENCODING"] = "utf-8"
    processes = []
    try:
        check_ports(int(env.get("PORT", "8000")))
        sink.write(f"Base de datos: {prepare_database(root, env)}")
        started = time.time()
        for args in (("evolution.py", "--live"), ("inline_gateway.py",),
                     ("river.py", "--inline"), ("observatory.py",)):
            process = subprocess.Popen([sys.executable, "-u", *args], cwd=root, env=env,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       text=True, encoding="utf-8", errors="replace")
            processes.append(process)
            Thread(target=pump, args=(process, sink), daemon=True).start()
        wait_for_panel(processes, started)
        sink.write("Panel: http://127.0.0.1:8090/ · Prueba: http://127.0.0.1:8000/")
        sink.write("RIVER funcionando. Deja esta ventana abierta; Ctrl+C para detener.")
        if "--open" in sys.argv[1:]:
            webbrowser.open("http://127.0.0.1:8090/")
        while all(process.poll() is None for process in processes):
            time.sleep(0.25)
        sink.write("Error: un proceso de RIVER se detuvo. Revisa los mensajes anteriores.")
        return 1
    except (RuntimeError, OSError, sqlite3.Error, ValueError) as error:
        sink.write(f"Error: {error}")
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        time.sleep(0.2)   # deja que se vuelquen las últimas líneas
        sink.close()


if __name__ == "__main__":
    sys.exit(main())
