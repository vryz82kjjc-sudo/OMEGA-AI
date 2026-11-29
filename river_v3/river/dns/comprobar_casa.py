"""Comprueba en la Raspberry el «Listo cuando» del paso 4: que la casa pregunta a RIVER.

Uso (en la Raspberry, con el router ya configurado):
    python3 -m river.dns.comprobar_casa              # comprobaciones
    python3 -m river.dns.comprobar_casa --barrido    # además hace ping a la red para descubrir
                                                     # aparatos que no hablan con la Raspberry

Cada comprobación da OK, AVISO, FALLO o SIN COMPROBAR (no se pudo medir: no cuenta como OK).
Lo que esta herramienta NO puede saber: si un aparato apagado o callado usará RIVER cuando
se encienda. Por eso el veredicto final pide además mirar la lista de aparatos del router.

Solo lee: no cambia la configuración del router ni de Unbound. El barrido es un ping a cada IP
de tu propia red (como mucho 1024), para que la Raspberry aprenda sus MAC.
"""
from __future__ import annotations

import argparse
import ipaddress
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from river.dns import lector_dns  # noqa: E402
from river.dns.cliente import NOERROR, NXDOMAIN, consultar  # noqa: E402
from river.dns.configurar import DESTINO, REGISTRO  # noqa: E402

OK, AVISO, FALLO, SIN = "OK", "AVISO", "FALLO", "SIN COMPROBAR"
VENTANA_S = 24 * 3600                 # un aparato "pregunta a RIVER" si lo hizo en las últimas 24 h
MAX_BARRIDO = 1024
_MAC = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


@dataclass
class Resultado:
    estado: str
    nombre: str
    detalle: str = ""


# ---------- Lectura de datos (funciones puras: se prueban sin red) ----------
def leer_config(texto: str) -> tuple[list, list]:
    """IPs en las que escucha RIVER (sin 127.0.0.1) y redes a las que responde (sin loopback)."""
    ips, redes = [], []
    for linea in texto.splitlines():
        linea = linea.split("#")[0].strip()
        m = re.match(r"^interface:\s*(\S+)$", linea)
        if m:
            ip = ipaddress.ip_address(m.group(1))
            if not ip.is_loopback:
                ips.append(ip)
        m = re.match(r"^access-control:\s*(\S+)\s+allow$", linea)
        if m:
            red = ipaddress.ip_network(m.group(1), strict=False)
            if not red.is_loopback:
                redes.append(red)
    return ips, redes


def leer_vecinos(texto: str) -> dict:
    """Salida de `ip neigh show` -> {ip: mac}. Ignora entradas sin MAC (FAILED, INCOMPLETE)."""
    vecinos = {}
    for linea in texto.splitlines():
        partes = linea.split()
        if not partes or "lladdr" not in partes or partes[-1] in ("FAILED", "INCOMPLETE"):
            continue
        mac = partes[partes.index("lladdr") + 1].lower()
        try:
            ip = str(ipaddress.ip_address(partes[0].split("%")[0]))
        except ValueError:
            continue
        if _MAC.match(mac):
            vecinos[ip] = mac
    return vecinos


def leer_nmcli(texto: str) -> dict:
    """Salida de `nmcli -t -f DHCP4,IP4,IP6 device show IFACE` -> DNS por origen.

    Formato terso de NetworkManager: «IP4.DNS[1]:192.168.1.2» y
    «DHCP4.OPTION[7]:domain_name_servers = 192.168.1.2 9.9.9.9».
    """
    datos = {"dhcp4": [], "ip4": [], "ip6": []}
    for linea in texto.splitlines():
        clave, _, valor = linea.partition(":")
        valor = valor.strip()
        if clave.startswith("DHCP4.OPTION") and valor.startswith("domain_name_servers"):
            datos["dhcp4"] = valor.split("=", 1)[1].split()
        elif clave.startswith("IP4.DNS"):
            datos["ip4"].append(valor)
        elif clave.startswith("IP6.DNS"):
            datos["ip6"].append(valor)
    for k in datos:
        validas = []
        for v in datos[k]:
            try:
                validas.append(str(ipaddress.ip_address(v)))
            except ValueError:
                pass
        datos[k] = validas
    return datos


# ---------- Veredictos (funciones puras) ----------
def veredicto_dhcp(dns_router: list, ips_river: list) -> Resultado:
    nombre = "El router reparte por DHCP la IP de RIVER como DNS"
    propias = {str(i) for i in ips_river}
    if not dns_router:
        return Resultado(SIN, nombre, "la Raspberry no recibió DNS por DHCP (¿IP fija?): míralo en el router")
    otros = [d for d in dns_router if d not in propias]
    if not any(d in propias for d in dns_router):
        return Resultado(FALLO, nombre, f"reparte {', '.join(dns_router)}: los aparatos no preguntan a RIVER")
    if otros:
        return Resultado(AVISO, nombre, f"también reparte {', '.join(otros)}: parte de las consultas no pasa "
                                        "por RIVER. Vale en observación; quítalo antes del paso 17")
    return Resultado(OK, nombre, ", ".join(dns_router))


def veredicto_ipv6(dns6: list, ips_river: list) -> Resultado:
    nombre = "Nadie anuncia otro DNS por IPv6"
    propias = {str(i) for i in ips_river}
    ajenos = [d for d in dns6 if d not in propias]
    if ajenos:
        return Resultado(FALLO, nombre, f"el router anuncia {', '.join(ajenos)} por IPv6: los aparatos con IPv6 "
                                        "lo usarán y se saltarán RIVER (ver docs/PASO4_dns.md, punto 6)")
    return Resultado(OK, nombre, ", ".join(dns6) if dns6 else "ningún DNS IPv6 anunciado")


def aparatos_sin_dns(vecinos: dict, clientes: set, excluir: set) -> dict:
    """Agrupa por MAC (un aparato puede tener IPv4 e IPv6). Devuelve {mac: [ips]} de los que
    la Raspberry ve en la red pero no han preguntado a RIVER."""
    por_mac: dict = {}
    for ip, mac in vecinos.items():
        por_mac.setdefault(mac, []).append(ip)
    return {mac: sorted(ips) for mac, ips in sorted(por_mac.items())
            if not any(ip in clientes for ip in ips) and not any(ip in excluir for ip in ips)}


def veredicto_aparatos(vecinos: dict, clientes: set, excluir: set) -> Resultado:
    """Sin ningún aparato con el que comparar no hay nada demostrado: SIN COMPROBAR, nunca OK."""
    otros = {ip for ip in vecinos if ip not in excluir}
    faltan = aparatos_sin_dns(vecinos, clientes, excluir)
    if faltan:
        lista = "; ".join(f"{mac} ({', '.join(ips)})" for mac, ips in faltan.items())
        return Resultado(AVISO, f"{len(faltan)} aparatos en la red no preguntan a RIVER", lista)
    if not otros:
        return Resultado(SIN, "Todos los aparatos vistos en la red preguntan a RIVER",
                         "la Raspberry no ve ningún aparato aparte del router: prueba con --barrido")
    return Resultado(OK, "Todos los aparatos vistos en la red preguntan a RIVER",
                     f"{len({vecinos[ip] for ip in otros})} aparatos vistos")


def veredicto_senal_firefox(respuesta, es_river: bool) -> Resultado:
    """Un NXDOMAIN solo demuestra algo si quien responde es RIVER: cualquier DNS (o un
    interceptor de la red) puede responder NXDOMAIN a todo."""
    nombre = "Firefox recibe la señal para no saltarse RIVER"
    if not es_river:
        return Resultado(SIN, nombre, "no está demostrado que responda RIVER (falló la resolución)")
    return Resultado(OK if respuesta is not None and respuesta.rcode == NXDOMAIN else FALLO, nombre, repr(respuesta))


# ---------- Comprobaciones con el sistema real ----------
def _ejecutar(orden: list, espera: float = 10) -> str | None:
    if shutil.which(orden[0]) is None:
        return None
    try:
        r = subprocess.run(orden, capture_output=True, text=True, timeout=espera)
    except (subprocess.TimeoutExpired, OSError):
        return None
    return r.stdout if r.returncode == 0 else None


def comprobar_dns(ips: list, puerto: int = 53) -> list:
    res = []
    for ip in ips:
        r = consultar("example.com", puerto, destino=str(ip), espera=5, pedir_dnssec=True)
        if r is None:
            res.append(Resultado(FALLO, f"RIVER responde en {ip}", "no hay respuesta"))
            continue
        ok = r.rcode == NOERROR and bool(r.ips)
        res.append(Resultado(OK if ok else FALLO, f"Resuelve internet a través de {ip}", repr(r)))
        if ok:
            res.append(Resultado(OK if r.validada else FALLO, "DNSSEC valida las respuestas (bit AD)",
                                 "" if r.validada else "sin AD: ¿falta /var/lib/unbound/root.key?"))
        senal = consultar("use-application-dns.net", puerto, destino=str(ip))
        res.append(veredicto_senal_firefox(senal, es_river=ok and r.validada))
    return res


def barrer(redes: list) -> int:
    """Ping a cada IP de las redes IPv4 (como mucho MAX_BARRIDO) para llenar la tabla de vecinos."""
    hosts = [str(h) for r in redes if r.version == 4 and r.num_addresses <= MAX_BARRIDO + 2 for h in r.hosts()]
    if not hosts or shutil.which("ping") is None:
        return 0

    def ping(h):
        subprocess.run(["ping", "-c", "1", "-W", "1", h], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with ThreadPoolExecutor(max_workers=64) as hilos:
        list(hilos.map(ping, hosts))
    return len(hosts)


def main(argv=None) -> int:
    a = argparse.ArgumentParser(description="¿Pregunta toda la casa a RIVER?")
    a.add_argument("--barrido", action="store_true", help="ping a la red para descubrir aparatos callados")
    a.add_argument("--config", type=Path, default=DESTINO)
    a.add_argument("--registro", type=Path, default=REGISTRO)
    args = a.parse_args(argv)
    resultados = []

    if not args.config.exists():
        print(f"FALLO No existe {args.config}: sigue el punto 2 de docs/PASO4_dns.md")
        return 1
    ips, redes = leer_config(args.config.read_text(encoding="utf-8"))

    activo = _ejecutar(["systemctl", "is-active", "unbound"])
    resultados.append(Resultado(OK if activo and activo.strip() == "active" else
                                (SIN if activo is None and not shutil.which("systemctl") else FALLO),
                                "Unbound está en marcha", (activo or "").strip()))
    resultados += comprobar_dns(ips)

    ruta = _ejecutar(["ip", "route", "show", "default"]) or ""
    m = re.search(r"via (\S+) dev (\S+)", ruta)
    router, interfaz = (m.group(1), m.group(2)) if m else (None, None)
    nm = _ejecutar(["nmcli", "-t", "-f", "DHCP4,IP4,IP6", "device", "show", interfaz]) if interfaz else None
    if nm is None:
        resultados.append(Resultado(SIN, "Qué DNS reparte el router", "sin NetworkManager: míralo en el router"))
    else:
        dns = leer_nmcli(nm)
        resultados.append(veredicto_dhcp(dns["dhcp4"], ips))
        resultados.append(veredicto_ipv6(dns["ip6"], ips))

    # Aparatos: los que la Raspberry ve en la red frente a los que han preguntado a RIVER
    if args.barrido:
        n = barrer(redes)
        print(f"(barrido: ping a {n} direcciones)")
    memoria = lector_dns.Memoria()
    if args.registro.exists():
        for linea in lector_dns.Seguidor(args.registro).leer():
            memoria.anotar(linea)
    desde = time.time() - VENTANA_S
    clientes = {ip for ip, ap in memoria.aparatos.items() if ap.ultima >= desde}
    vecinos = leer_vecinos(_ejecutar(["ip", "neigh", "show"]) or "")
    excluir = {str(i) for i in ips} | ({router} if router else set())
    preguntan = clientes - excluir
    resultados.append(Resultado(OK if preguntan else FALLO, "Aparatos que preguntan a RIVER (últimas 24 h)",
                                str(len(preguntan))))
    resultados.append(veredicto_aparatos(vecinos, clientes, excluir))

    consultas = sum(ap.consultas for ap in memoria.aparatos.values())
    if consultas >= 100:
        tasa = memoria.fallos_resolucion / consultas
        resultados.append(Resultado(OK if tasa < 0.05 else AVISO, "Fallos de resolución por debajo del 5 %",
                                    f"{tasa:.1%} de {consultas} consultas"))
    else:
        resultados.append(Resultado(SIN, "Fallos de resolución", f"solo {consultas} consultas en el registro"))

    for r in resultados:
        print(f"{r.estado:<13} {r.nombre}{' · ' + r.detalle if r.detalle else ''}")
    estados = {r.estado for r in resultados}
    if FALLO in estados:
        veredicto = "NO CUMPLIDO: corrige los FALLO"
    elif AVISO in estados or SIN in estados:
        veredicto = "REVISAR: mira los AVISO y SIN COMPROBAR"
    else:
        veredicto = "CUMPLIDO en lo medible"
    print(f"\nVeredicto: {veredicto}.\nFalta siempre a mano: comparar con la lista de aparatos del router "
          "y un día de uso normal sin quejas.")
    return 1 if FALLO in estados else 0


if __name__ == "__main__":
    sys.exit(main())
