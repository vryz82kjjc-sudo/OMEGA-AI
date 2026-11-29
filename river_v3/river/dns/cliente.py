"""Cliente DNS mínimo (UDP, una pregunta) para comprobar que RIVER responde bien.

Lo usan pruebas/prueba_dns.py y river/dns/comprobar_casa.py. No es un resolutor: solo
pregunta y lee el código de respuesta, las IP A/AAAA y el bit AD (respuesta validada por DNSSEC).
"""
from __future__ import annotations

import ipaddress
import random
import socket
import struct
from dataclasses import dataclass, field

NOERROR, FORMERR, SERVFAIL, NXDOMAIN, REFUSED = 0, 1, 2, 3, 5
TIPOS = {"A": 1, "AAAA": 28}


@dataclass
class Respuesta:
    rcode: int
    ips: list = field(default_factory=list)
    validada: bool = False          # bit AD: Unbound comprobó la firma DNSSEC

    def __iter__(self):             # permite comparar con (rcode, ips) en las pruebas
        return iter((self.rcode, self.ips))

    def __getitem__(self, i):
        return tuple(self)[i]

    def __eq__(self, otro):
        return tuple(self) == tuple(otro) if isinstance(otro, tuple) else NotImplemented

    def __repr__(self):
        return f"({self.rcode}, {self.ips}{', AD' if self.validada else ''})"


def _saltar_nombre(datos: bytes, i: int) -> int:
    while True:
        n = datos[i]
        if n == 0:
            return i + 1
        if n & 0xC0 == 0xC0:
            return i + 2
        i += n + 1


def consultar(nombre: str, puerto: int = 53, origen: str | None = None, destino: str = "127.0.0.1",
              espera: float = 2.0, tipo: str = "A", pedir_dnssec: bool = False) -> Respuesta | None:
    """Devuelve Respuesta, o None si nadie responde (o la respuesta no es para nosotros)."""
    ident = random.randrange(65536)
    banderas = 0x0100 | (0x0020 if pedir_dnssec else 0)      # RD, y AD si se pide validación
    q = struct.pack(">HHHHHH", ident, banderas, 1, 0, 0, 0)
    q += b"".join(bytes([len(p)]) + p.encode("ascii") for p in nombre.strip(".").split(".")) + b"\0"
    q += struct.pack(">HH", TIPOS[tipo], 1)
    familia = socket.AF_INET6 if ipaddress.ip_address(destino).version == 6 else socket.AF_INET
    with socket.socket(familia, socket.SOCK_DGRAM) as s:
        if origen:
            s.bind((origen, 0))
        s.settimeout(espera)
        try:
            s.sendto(q, (destino, puerto))
            r = s.recv(4096)
        except (socket.timeout, ConnectionRefusedError, OSError):
            return None
    try:
        if len(r) < 12 or struct.unpack(">H", r[:2])[0] != ident:
            return None
        rcode, ad = r[3] & 15, bool(r[3] & 0x20)
        qd, an = struct.unpack(">HH", r[4:8])
        i, ips = (_saltar_nombre(r, 12) + 4 if qd else 12), []
        for _ in range(an):
            i = _saltar_nombre(r, i)
            t, _, _, largo = struct.unpack(">HHIH", r[i:i + 10])
            i += 10
            if t == 1 and largo == 4:
                ips.append(socket.inet_ntop(socket.AF_INET, r[i:i + 4]))
            elif t == 28 and largo == 16:
                ips.append(socket.inet_ntop(socket.AF_INET6, r[i:i + 16]))
            i += largo
    except (IndexError, struct.error):
        return None                 # respuesta truncada o rota: se trata como sin respuesta
    return Respuesta(rcode, ips, ad)
