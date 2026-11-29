"""Lee el registro de Unbound y recuerda qué aparato preguntó qué dominio.

Uso en la Raspberry:
    python3 -m river.dns.lector_dns                       # resumen de lo que hay en el registro
    python3 -m river.dns.lector_dns --seguir              # sigue el registro y resume cada 60 s
    python3 -m river.dns.lector_dns --registro /otra/ruta.log

Sirve para el "Listo cuando" del paso 4 (ver qué aparatos ya preguntan a RIVER) y, en el
paso 7, para saber qué dominios consultó cada aparato.

Limitación medida (Unbound 1.19): el registro NO incluye las IP de las respuestas, así que
aquí no se puede saber a qué dominio corresponde una IP de destino. Ver docs/PASO4_dns.md.

Seguridad: los nombres de dominio los puede inventar cualquiera (incluido un atacante que
use el DNS como túnel). Se analizan con expresiones estrictas, se validan, nunca se ejecutan
ni se interpretan, y la memoria tiene topes para que una avalancha de nombres no la agote.
Lo que no se entiende se cuenta, no se ignora en silencio.
"""
from __future__ import annotations

import argparse
import ipaddress
import os
import re
import sys
import time
from collections import Counter, OrderedDict, deque
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from comun.mensajes import es_dominio  # noqa: E402

REGISTRO = Path("/var/log/unbound/river-dns.log")
MAX_LINEA = 4096
MAX_APARATOS = 1024
MAX_DOMINIOS_POR_APARATO = 5000

# Formatos comprobados en el código de Unbound 1.17.1 y 1.22.0 (util/data/msgreply.c, services/rpz.c,
# services/localzone.c) y ejecutados con 1.19.2. "reply:" aparece si se activa log-tag-queryreply, y
# " on udp IP PUERTO" si se activa log-destaddr (1.20+): ninguno está activo, pero se aceptan.
_CAB = r"^\[(?P<ts>\d{9,11})\] unbound\[\d+:\d+\] (?:info|reply): "
_DESTINO = r"(?: on (?:udp|tcp|dot|unix|raw) \S+ \d+)?"
_RESPUESTA = re.compile(_CAB + r"(?P<ip>[0-9a-fA-F:.]+) (?P<nombre>\S+) (?P<tipo>[A-Z0-9]+) (?P<clase>[A-Z0-9]+) "
                        r"(?P<rcode>[A-Z]+[0-9]*) (?P<tiempo>\d+\.\d+) (?P<cache>[01]) (?P<bytes>\d+)" + _DESTINO + "$")
# Consulta mal formada (FORMERR): Unbound no escribe nombre, tipo ni clase.
_MALFORMADA = re.compile(_CAB + r"(?P<ip>[0-9a-fA-F:.]+) - - - (?P<rcode>[A-Z]+[0-9]*) - - - ?" + _DESTINO + "$")
_RPZ = re.compile(_CAB + r"rpz: applied \[(?P<zona>[^\]\s]+)\] (?P<regla>\S+) (?P<accion>\S+) "
                  r"(?P<ip>[0-9a-fA-F:.]+)@\d+ (?P<nombre>\S+) (?P<tipo>[A-Z0-9]+) (?P<clase>[A-Z0-9]+)$")
_LOCAL = re.compile(_CAB + r"(?P<zona>\S+) (?P<accion>always_\w+|deny|refuse|static|redirect|inform\w*) "
                    r"(?P<ip>[0-9a-fA-F:.]+)@\d+ (?P<nombre>\S+) (?P<tipo>[A-Z0-9]+) (?P<clase>[A-Z0-9]+)$")
# log-servfail: por qué falló una resolución (no lleva la IP del aparato; esa va en la respuesta)
_SERVFAIL = re.compile(_CAB.replace("(?:info|reply): ", "error: ") + r"SERVFAIL <(?P<nombre>\S+) (?P<tipo>[A-Z0-9]+) (?P<clase>[A-Z0-9]+)>: ")
# Líneas propias de Unbound que no son consultas (arranque, parada, estadísticas)
_SERVICIO = re.compile(_CAB.replace("(?:info|reply): ", r"(info|notice|warning|error): ") +
                       r"(start of service|service stopped|server stats|init module|"
                       r"(auth zone|rpz).*(reload|update)|.*average recursion)")


def analizar(linea: str):
    """Una línea del registro -> dict, o None si no es una consulta. Nunca lanza excepción."""
    if len(linea) > MAX_LINEA:
        return {"tipo_linea": "rara"}
    for patron, tipo in ((_RESPUESTA, "respuesta"), (_MALFORMADA, "respuesta"), (_RPZ, "bloqueo"),
                         (_LOCAL, "local")):
        m = patron.match(linea)
        if m:
            d = m.groupdict()
            d.setdefault("nombre", "")          # malformada: sin nombre, cuenta como nombre raro
            try:
                d["ip"] = str(ipaddress.ip_address(d["ip"]))
            except ValueError:
                return {"tipo_linea": "rara"}
            d["ts"] = int(d["ts"])
            d["tipo_linea"] = tipo
            nombre = d["nombre"].lower().rstrip(".")
            d["dominio"] = nombre if es_dominio(nombre) else None
            return d
    if _SERVFAIL.match(linea):
        return {"tipo_linea": "fallo"}
    if _SERVICIO.match(linea):
        return None
    return {"tipo_linea": "rara"}


@dataclass
class Dato:
    veces: int = 0
    primera: int = 0
    ultima: int = 0
    bloqueado: int = 0


@dataclass
class Aparato:
    consultas: int = 0
    primera: int = 0
    ultima: int = 0
    nombres_raros: int = 0          # nombres que no son dominios válidos (posible túnel DNS)
    respuestas: Counter = field(default_factory=Counter)
    dominios: "OrderedDict[str, Dato]" = field(default_factory=OrderedDict)


class Memoria:
    """Qué preguntó cada aparato. Con topes: los más antiguos se olvidan primero."""

    def __init__(self, max_aparatos=MAX_APARATOS, max_dominios=MAX_DOMINIOS_POR_APARATO):
        self.max_aparatos, self.max_dominios = max_aparatos, max_dominios
        self.aparatos: OrderedDict[str, Aparato] = OrderedDict()
        self.lineas_raras = 0
        self.muestras_raras = deque(maxlen=5)   # para diagnosticar, recortadas y escapadas
        self.olvidados = 0               # dominios o aparatos expulsados por los topes
        self.fallos_resolucion = 0       # SERVFAIL: Unbound no pudo resolver (¿internet caído?)

    def _aparato(self, ip: str, ts: int) -> Aparato:
        a = self.aparatos.get(ip)
        if a is None:
            a = self.aparatos[ip] = Aparato(primera=ts)
            if len(self.aparatos) > self.max_aparatos:
                self.aparatos.popitem(last=False)
                self.olvidados += 1
        self.aparatos.move_to_end(ip)
        return a

    def _dato(self, a: Aparato, dominio: str, ts: int) -> Dato:
        d = a.dominios.get(dominio)
        if d is None:
            d = a.dominios[dominio] = Dato(primera=ts)
            if len(a.dominios) > self.max_dominios:
                a.dominios.popitem(last=False)
                self.olvidados += 1
        a.dominios.move_to_end(dominio)
        return d

    def anotar(self, linea: str) -> None:
        r = analizar(linea)
        if r is None:
            return
        if r["tipo_linea"] == "fallo":
            self.fallos_resolucion += 1
            return
        if r["tipo_linea"] == "rara":
            self.lineas_raras += 1
            self.muestras_raras.append(ascii(linea[:200]))
            return
        a = self._aparato(r["ip"], r["ts"])
        a.ultima = max(a.ultima, r["ts"])
        if r["tipo_linea"] == "respuesta":
            a.consultas += 1
            a.respuestas[r["rcode"]] += 1
            if r["dominio"] is None:
                a.nombres_raros += 1
                return
            d = self._dato(a, r["dominio"], r["ts"])
            d.veces += 1
            d.ultima = r["ts"]
        elif r["tipo_linea"] == "bloqueo" and r["dominio"] is not None:
            self._dato(a, r["dominio"], r["ts"]).bloqueado += 1

    def dominios_de(self, ip: str) -> dict:
        a = self.aparatos.get(ip)
        return dict(a.dominios) if a else {}


class Seguidor:
    """Sigue un archivo como `tail -F`: aguanta que se rote, se trunque o aún no exista."""

    def __init__(self, ruta: Path, desde_inicio: bool = True):
        self.ruta = Path(ruta)
        self.f = None
        self.inodo = None
        self.resto = b""
        self.desde_inicio = desde_inicio

    def _abrir(self, al_final: bool) -> bool:
        try:
            self.f = open(self.ruta, "rb")
        except FileNotFoundError:
            return False
        self.inodo = os.fstat(self.f.fileno()).st_ino
        if al_final:
            self.f.seek(0, os.SEEK_END)
        self.resto = b""
        return True

    def _trozos(self) -> list[str]:
        datos = self.resto + self.f.read()
        *lineas, self.resto = datos.split(b"\n")
        if len(self.resto) > MAX_LINEA:          # una "línea" sin fin no llena la memoria
            self.resto = b""
            lineas.append(b"x" * (MAX_LINEA + 1))
        return [l.decode("utf-8", "replace") for l in lineas]

    def leer(self) -> list[str]:
        """Devuelve las líneas completas nuevas desde la última llamada."""
        if self.f is None:
            if not self._abrir(al_final=not self.desde_inicio):
                return []
            self.desde_inicio = True             # tras una rotación, el archivo nuevo se lee entero
        lineas = self._trozos()
        try:
            st = os.stat(self.ruta)
        except FileNotFoundError:
            return lineas                        # rotado y aún sin archivo nuevo: se reintenta luego
        if st.st_ino != self.inodo:              # rotación: se termina el viejo y se abre el nuevo
            lineas += self._trozos()
            self.f.close()
            self.f = None
            if self._abrir(al_final=False):
                lineas += self._trozos()
        elif st.st_size < self.f.tell():         # truncado en el sitio (copytruncate)
            self.f.seek(0)
            self.resto = b""
            lineas += self._trozos()
        return lineas


def resumen(m: Memoria, ahora: float | None = None) -> str:
    ahora = ahora or time.time()
    filas = [f"{'Aparato':<40} {'consultas':>9} {'dominios':>8} {'bloq.':>5} {'raros':>5}  última"]
    for ip, a in sorted(m.aparatos.items(), key=lambda kv: -kv[1].consultas):
        bloq = sum(1 for d in a.dominios.values() if d.bloqueado)
        hace = int(ahora - a.ultima)
        filas.append(f"{ip:<40} {a.consultas:>9} {len(a.dominios):>8} {bloq:>5} {a.nombres_raros:>5}  hace {hace} s")
    for muestra in m.muestras_raras:
        filas.append(f"  no reconocida: {muestra}")
    filas.append(f"\n{len(m.aparatos)} aparatos · {m.fallos_resolucion} fallos de resolución · {m.lineas_raras} líneas no reconocidas · {m.olvidados} olvidados por los topes")
    return "\n".join(filas)


def main(argv=None) -> int:
    a = argparse.ArgumentParser(description="Qué aparatos preguntan a RIVER y qué dominios")
    a.add_argument("--registro", type=Path, default=REGISTRO)
    a.add_argument("--seguir", action="store_true", help="sigue el registro y resume periódicamente")
    a.add_argument("--cada", type=float, default=60.0, help="segundos entre resúmenes con --seguir")
    args = a.parse_args(argv)
    if not args.registro.exists():
        print(f"No existe {args.registro}: ¿está Unbound configurado con river/dns/configurar.py?", file=sys.stderr)
        return 1
    memoria, seguidor = Memoria(), Seguidor(args.registro, desde_inicio=True)
    for linea in seguidor.leer():
        memoria.anotar(linea)
    print(resumen(memoria), flush=True)
    proximo = time.monotonic() + args.cada
    try:
        while args.seguir:
            for linea in seguidor.leer():
                memoria.anotar(linea)
            if time.monotonic() >= proximo:
                print("\n" + resumen(memoria), flush=True)
                proximo += args.cada
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
