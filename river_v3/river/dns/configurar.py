"""Genera la configuración de Unbound de RIVER a partir de la plantilla unbound.conf.

Uso en la Raspberry (como root):
    python3 -m river.dns.configurar --ip 192.168.1.2 --red 192.168.1.0/24
    python3 -m river.dns.configurar --ip 192.168.1.2 --red 192.168.1.0/24 \
        --zona-local fritz.box --router 192.168.1.1

Todo valor se valida antes de escribirlo: un nombre como 'x"\\ninclude: /etc/shadow' no puede
colarse como directiva. La IP y la red deben ser privadas y la red debe contener la IP.
Escribe el archivo de forma atómica y lo comprueba con unbound-checkconf antes de dejarlo.
"""
from __future__ import annotations

import argparse
import ipaddress
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from comun.mensajes import es_dominio  # noqa: E402

AQUI = Path(__file__).resolve().parent
PLANTILLA = AQUI / "unbound.conf"
ZONA_VACIA = AQUI / "rpz" / "bloqueos.rpz"

DESTINO = Path("/etc/unbound/unbound.conf.d/river.conf")
REGISTRO = Path("/var/log/unbound/river-dns.log")
RPZ = Path("/etc/unbound/river/bloqueos.rpz")
PREFIJO_MIN = {4: 16, 6: 48}       # una "red local" más grande que /16 (o /48) es un error


class ConfiguracionInvalida(ValueError):
    pass


def _exigir(condicion, motivo):
    if not condicion:
        raise ConfiguracionInvalida(motivo)


def _ruta(valor) -> str:
    texto = str(valor)
    _exigir(texto.startswith("/") and all(c.isalnum() or c in "/._-" for c in texto),
            f"ruta no válida: {texto!r}")
    return texto


def _ip_local(valor: str):
    try:
        ip = ipaddress.ip_address(valor)
    except ValueError:
        raise ConfiguracionInvalida(f"IP no válida: {valor!r}") from None
    _exigir(ip.is_private and not ip.is_unspecified and not ip.is_multicast,
            f"{ip} no es una IP privada de la red local")
    return ip


def _red_local(valor: str):
    try:
        red = ipaddress.ip_network(valor, strict=True)
    except ValueError:
        raise ConfiguracionInvalida(f"red no válida: {valor!r} (ejemplo: 192.168.1.0/24)") from None
    _exigir(red.is_private, f"{red} no es una red privada")
    _exigir(red.prefixlen >= PREFIJO_MIN[red.version],
            f"{red} es demasiado amplia para una red local (mínimo /{PREFIJO_MIN[red.version]})")
    return red


def _zona_inversa(red) -> str | None:
    """Nombre in-addr.arpa de una red IPv4 /8, /16 o /24. Otras longitudes: no se reenvían."""
    if red.version != 4 or red.prefixlen not in (8, 16, 24):
        return None
    octetos = str(red.network_address).split(".")[: red.prefixlen // 8]
    return ".".join(reversed(octetos)) + ".in-addr.arpa"


def generar(ips, redes, puerto=53, registro=REGISTRO, rpz=RPZ, zona_local=None, router=None,
            extra="", puerto_router=53) -> str:
    """Devuelve el texto de la configuración. `extra` y `puerto_router` solo los usan las pruebas."""
    _exigir(ips, "falta --ip")
    _exigir(redes, "falta --red")
    ips = [_ip_local(i) for i in ips]
    redes = [_red_local(r) for r in redes]
    for ip in ips:
        _exigir(any(ip in r for r in redes), f"{ip} no está dentro de ninguna red indicada")
    _exigir(type(puerto) is int and 1 <= puerto <= 65535, "puerto no válido")

    # También 127.0.0.1: la propia Raspberry puede usarse como cliente (el paquete Debian, con
    # resolvconf, apunta /etc/resolv.conf ahí). No es accesible desde la red.
    escucha = ips + [i for i in [ipaddress.ip_address("127.0.0.1")] if i not in ips]
    interfaces = "\n".join(f"    interface: {ip}" for ip in escucha)
    acceso = "\n".join(f"    access-control: {r} allow" for r in redes)
    zona = ""
    if zona_local is not None or router is not None:
        _exigir(zona_local is not None and router is not None, "--zona-local y --router van juntos")
        zona_local = zona_local.lower().rstrip(".")
        _exigir(es_dominio(zona_local), f"zona local no válida: {zona_local!r}")
        router_ip = _ip_local(router)
        _exigir(any(router_ip in r for r in redes), f"el router {router_ip} no está en la red local")
        lineas = [
            "",
            "    # Nombres de la red de casa (impresora, router...): los conoce el router.",
            f'    private-domain: "{zona_local}."',
            f'    domain-insecure: "{zona_local}."',
        ]
        inversas = [z for z in map(_zona_inversa, redes) if z]
        for z in inversas:
            lineas += [f'    local-zone: "{z}." nodefault', f'    domain-insecure: "{z}."']
        lineas.append("")
        for nombre in [zona_local] + inversas:
            destino = str(router_ip) if puerto_router == 53 else f"{router_ip}@{int(puerto_router)}"
            lineas += ["forward-zone:", f'    name: "{nombre}."', f"    forward-addr: {destino}", ""]
        lineas.append("server:")
        zona = "\n".join(lineas)

    texto = PLANTILLA.read_text(encoding="utf-8")
    for marca, valor in {"@INTERFACES@": interfaces, "@ACCESO@": acceso, "@PUERTO@": str(puerto),
                         "@REGISTRO@": _ruta(registro), "@RPZ@": _ruta(rpz),
                         "@ZONA_LOCAL@": zona, "@EXTRA@": extra}.items():
        _exigir(marca in texto, f"la plantilla no tiene {marca}")
        texto = texto.replace(marca, valor)
    _exigir(not re.search(r"@[A-Z_]+@", texto), "quedan marcas sin sustituir en la plantilla")
    return texto


def comprobar(ruta: Path) -> None:
    """unbound-checkconf sobre un archivo completo. Lanza ConfiguracionInvalida si falla."""
    binario = shutil.which("unbound-checkconf")
    _exigir(binario is not None, "falta unbound-checkconf: sudo apt install unbound")
    r = subprocess.run([binario, str(ruta)], capture_output=True, text=True, timeout=30)
    _exigir(r.returncode == 0, f"unbound-checkconf rechaza la configuración: {r.stderr.strip() or r.stdout.strip()}")


def escribir(texto: str, destino: Path, modo=0o644) -> None:
    """Escritura atómica: nunca queda un archivo a medias que Unbound pueda leer."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=destino.parent, prefix=".river-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(texto)
        os.chmod(tmp, modo)
        os.replace(tmp, destino)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def main(argv=None) -> int:
    a = argparse.ArgumentParser(description="Configura Unbound como DNS de RIVER")
    a.add_argument("--ip", action="append", required=True, help="IP fija de la Raspberry (repetible: IPv4 e IPv6)")
    a.add_argument("--red", action="append", required=True, help="red local, p. ej. 192.168.1.0/24 (repetible)")
    a.add_argument("--zona-local", help="dominio local del router, p. ej. fritz.box, home, lan")
    a.add_argument("--router", help="IP del router, que resuelve los nombres locales")
    a.add_argument("--destino", type=Path, default=DESTINO)
    a.add_argument("--solo-mostrar", action="store_true", help="imprime la configuración sin escribir nada")
    args = a.parse_args(argv)
    try:
        texto = generar(args.ip, args.red, zona_local=args.zona_local, router=args.router)
        if args.solo_mostrar:
            print(texto)
            return 0
        if not RPZ.exists():
            escribir(ZONA_VACIA.read_text(encoding="utf-8"), RPZ)
        REGISTRO.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.chown(REGISTRO.parent, user="unbound", group="adm")
            os.chmod(REGISTRO.parent, 0o750)
        except (LookupError, PermissionError) as error:
            print(f"Aviso: no puedo dar la carpeta {REGISTRO.parent} a unbound: {error}")
        escribir(texto, args.destino)
        try:
            comprobar(Path("/etc/unbound/unbound.conf"))
        except ConfiguracionInvalida:
            args.destino.unlink()               # nunca se deja una configuración que no arranca
            raise
    except ConfiguracionInvalida as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    print(f"Escrito {args.destino}. Aplica con: sudo systemctl restart unbound")
    return 0


if __name__ == "__main__":
    sys.exit(main())
