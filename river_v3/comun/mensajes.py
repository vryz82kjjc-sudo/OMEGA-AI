"""Formato común de los mensajes que viajan entre RIVER, EVOLUTION y el panel.

Cuatro tipos, todos con la misma cabecera:
  - Evento:    lo que RIVER ve en la red (solo metadatos, nunca contenido).
  - Decision:  lo que RIVER decide sobre un evento (pasa, dudoso, bloquear).
  - Regla:     lo que EVOLUTION ordena a RIVER (bloqueos, pesos de la puntuación).
  - Veredicto: lo que dice el dueño o el agente sobre una decisión (normal o amenaza).

Inspirado en OCSF (clase 4001, actividad de red) pero reducido a lo que usa RIVER.
Todo mensaje se valida al crearlo y al recibirlo: lo que no cumple se rechaza.
Al recibir se exigen exactamente los campos del tipo: ni de más ni de menos
(un campo ausente nunca se rellena con un valor por defecto).

El campo `origen` se comprueba contra el tipo (una regla solo puede venir de EVOLUTION),
pero eso es coherencia, no autenticación: cualquiera con el token del buzón puede escribir
`origen="evolution"`. La autenticidad de las reglas llega con la firma ed25519 (paso 13).
"""
from __future__ import annotations

import ipaddress
import json
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Optional

VERSION = 1
MAX_BYTES = 8 * 1024          # ningún mensaje legítimo se acerca a esto

# Asuntos del buzón (NATS). Un asunto por tipo de mensaje.
ASUNTO = {
    "evento": "river.eventos",
    "decision": "river.decisiones",
    "veredicto": "river.veredictos",
    "regla": "evolution.reglas",
}

ACCIONES = {"pasa", "dudoso", "bloquear"}
MODOS = {"observacion", "activo"}
TIPOS_REGLA = {"bloquear_ip", "bloquear_dominio", "aislar_mac", "pesos"}
VEREDICTOS = {"normal", "amenaza"}
QUIEN = {"dueno", "agente"}
PROTOCOLOS = {"tcp", "udp", "icmp", "otro"}

# Quién puede emitir cada tipo. Un veredicto del dueño llega por el panel o por los avisos
# de Telegram, que viven en RIVER (paso 16); el del agente, solo desde el agente.
ORIGENES = {
    "evento": {"river"},
    "decision": {"river", "evolution"},
    "regla": {"evolution"},
    "veredicto": {"panel", "river", "agente"},
}

_MAC = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")
_DOMINIO = re.compile(r"^(?=.{1,253}$)([a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?\.)*[a-z0-9_-]{1,63}\.?$")
_ID = re.compile(r"^[0-9a-f]{32}$")
_TEXTO_CORTO = 200


class MensajeInvalido(ValueError):
    """El mensaje no cumple el formato: se descarta, nunca se procesa a medias."""


def _exigir(condicion: bool, motivo: str) -> None:
    if not condicion:
        raise MensajeInvalido(motivo)


def _ip(valor: str, campo: str) -> str:
    # ipaddress acepta enteros (3232235777 -> 192.168.1.1): en un mensaje solo vale texto.
    _exigir(isinstance(valor, str), f"{campo}: IP no válida")
    try:
        return str(ipaddress.ip_address(valor))
    except (ValueError, TypeError):
        raise MensajeInvalido(f"{campo}: IP no válida")


def _texto(valor, campo: str, maximo: int = _TEXTO_CORTO) -> str:
    _exigir(isinstance(valor, str) and 0 < len(valor) <= maximo, f"{campo}: texto vacío o demasiado largo")
    return valor


def _entero(valor, campo: str, minimo: int, maximo: int) -> int:
    _exigir(type(valor) is int and minimo <= valor <= maximo, f"{campo}: fuera de rango [{minimo}, {maximo}]")
    return valor


def _numero(valor, campo: str, minimo: float, maximo: float) -> float:
    _exigir(type(valor) in (int, float) and minimo <= valor <= maximo, f"{campo}: fuera de rango")
    return float(valor)


def _minusculas(valor):
    """Zeek y los aparatos pueden escribir dominios y MAC en mayúsculas: se normalizan."""
    return valor.lower() if isinstance(valor, str) else valor


def es_dominio(valor) -> bool:
    """Nombre de dominio válido en minúsculas (el mismo criterio que los mensajes)."""
    return isinstance(valor, str) and bool(_DOMINIO.match(valor))


def nuevo_id() -> str:
    return uuid.uuid4().hex


@dataclass
class Cabecera:
    tipo: str
    sitio: str                       # la red vigilada: "casa", "bar-marina"...
    origen: str                      # "river", "evolution", "panel", "agente"
    id: str = field(default_factory=nuevo_id)
    ts: float = field(default_factory=time.time)
    version: int = VERSION

    def validar(self) -> None:
        _exigir(self.version == VERSION, "versión de mensaje desconocida")
        _exigir(self.tipo in ASUNTO, "tipo de mensaje desconocido")
        _exigir(isinstance(self.id, str) and bool(_ID.match(self.id)), "id no válido")
        _texto(self.sitio, "sitio", 64)
        _exigir(self.origen in ORIGENES[self.tipo], f"origen '{self.origen}' no puede emitir {self.tipo}")
        _numero(self.ts, "ts", 1_600_000_000, 4_000_000_000)


@dataclass
class Evento(Cabecera):
    """Una conexión vista por RIVER. Solo metadatos."""
    aparato_mac: str = ""
    aparato_ip: str = ""
    destino_ip: str = ""
    destino_puerto: int = 0
    protocolo: str = "tcp"
    bytes_salida: int = 0
    bytes_entrada: int = 0
    duracion_s: float = 0.0
    dominio: Optional[str] = None
    pais: Optional[str] = None          # ISO 3166, dos letras
    asn: Optional[int] = None
    ja4: Optional[str] = None
    reputacion: list = field(default_factory=list)   # listas en las que aparece el destino

    def validar(self) -> None:
        super().validar()
        _exigir(self.tipo == "evento", "tipo incorrecto")
        self.aparato_mac = _minusculas(self.aparato_mac)
        self.dominio = _minusculas(self.dominio)
        _exigir(isinstance(self.aparato_mac, str) and bool(_MAC.match(self.aparato_mac)), "aparato_mac no válida")
        self.aparato_ip = _ip(self.aparato_ip, "aparato_ip")
        self.destino_ip = _ip(self.destino_ip, "destino_ip")
        _entero(self.destino_puerto, "destino_puerto", 0, 65535)
        _exigir(self.protocolo in PROTOCOLOS, "protocolo desconocido")
        _entero(self.bytes_salida, "bytes_salida", 0, 10**13)
        _entero(self.bytes_entrada, "bytes_entrada", 0, 10**13)
        _numero(self.duracion_s, "duracion_s", 0, 86400 * 7)
        if self.dominio is not None:
            _exigir(isinstance(self.dominio, str) and bool(_DOMINIO.match(self.dominio)), "dominio no válido")
        if self.pais is not None:
            _exigir(isinstance(self.pais, str) and len(self.pais) == 2 and self.pais.isupper(), "pais no válido")
        if self.asn is not None:
            _entero(self.asn, "asn", 0, 4_294_967_295)
        if self.ja4 is not None:
            _texto(self.ja4, "ja4", 64)
        _exigir(isinstance(self.reputacion, list) and len(self.reputacion) <= 10, "reputacion no válida")
        for lista in self.reputacion:
            _texto(lista, "reputacion", 40)


@dataclass
class Decision(Cabecera):
    evento_id: str = ""
    puntuacion: int = 0
    accion: str = "pasa"
    modo: str = "observacion"
    motivos: list = field(default_factory=list)

    def validar(self) -> None:
        super().validar()
        _exigir(self.tipo == "decision", "tipo incorrecto")
        _exigir(isinstance(self.evento_id, str) and bool(_ID.match(self.evento_id)), "evento_id no válido")
        _entero(self.puntuacion, "puntuacion", 0, 100)
        _exigir(self.accion in ACCIONES, "accion desconocida")
        _exigir(self.modo in MODOS, "modo desconocido")
        _exigir(isinstance(self.motivos, list) and len(self.motivos) <= 10, "motivos no válidos")
        for m in self.motivos:
            _texto(m, "motivo")


@dataclass
class Regla(Cabecera):
    """Orden de EVOLUTION a RIVER. En el paso 13 se añade la firma obligatoria."""
    regla_id: str = ""
    tipo_regla: str = "bloquear_ip"
    valor: str = ""
    caduca_s: int = 3600
    motivo: str = ""
    firma: Optional[str] = None

    def validar(self) -> None:
        super().validar()
        _exigir(self.tipo == "regla", "tipo incorrecto")
        _exigir(isinstance(self.regla_id, str) and bool(_ID.match(self.regla_id)), "regla_id no válido")
        _exigir(self.tipo_regla in TIPOS_REGLA, "tipo_regla desconocido")
        _entero(self.caduca_s, "caduca_s", 60, 7 * 86400)      # toda regla caduca, como máximo en una semana
        _texto(self.motivo, "motivo")
        if self.tipo_regla in ("bloquear_dominio", "aislar_mac"):
            self.valor = _minusculas(self.valor)
        if self.tipo_regla == "bloquear_ip":
            self.valor = _ip(self.valor, "valor")
        elif self.tipo_regla == "bloquear_dominio":
            _exigir(isinstance(self.valor, str) and bool(_DOMINIO.match(self.valor)), "valor: dominio no válido")
        elif self.tipo_regla == "aislar_mac":
            _exigir(isinstance(self.valor, str) and bool(_MAC.match(self.valor)), "valor: MAC no válida")
        else:
            _texto(self.valor, "valor", 2000)
        if self.firma is not None:
            _exigir(isinstance(self.firma, str) and re.fullmatch(r"[0-9a-f]{128}", self.firma) is not None, "firma no válida")


@dataclass
class Veredicto(Cabecera):
    decision_id: str = ""
    veredicto: str = "normal"
    quien: str = "dueno"
    nota: Optional[str] = None

    def validar(self) -> None:
        super().validar()
        _exigir(self.tipo == "veredicto", "tipo incorrecto")
        _exigir(isinstance(self.decision_id, str) and bool(_ID.match(self.decision_id)), "decision_id no válido")
        _exigir(self.veredicto in VEREDICTOS, "veredicto desconocido")
        _exigir(self.quien in QUIEN, "quien desconocido")
        _exigir((self.quien == "agente") == (self.origen == "agente"), "quien y origen no coinciden")
        if self.nota is not None:
            _texto(self.nota, "nota", 500)


CLASES = {"evento": Evento, "decision": Decision, "regla": Regla, "veredicto": Veredicto}


def crear(clase, **campos):
    """Crea y valida un mensaje: crear(Evento, sitio='casa', aparato_mac=...)."""
    tipo = next(t for t, c in CLASES.items() if c is clase)
    mensaje = clase(tipo=tipo, **campos)
    mensaje.validar()
    return mensaje


def a_bytes(mensaje) -> bytes:
    mensaje.validar()
    datos = json.dumps(asdict(mensaje), ensure_ascii=False, separators=(",", ":")).encode()
    _exigir(len(datos) <= MAX_BYTES, "mensaje demasiado grande")
    return datos


def desde_bytes(datos: bytes):
    """Reconstruye y valida un mensaje recibido. Campos de más o de menos = rechazo."""
    _exigir(isinstance(datos, (bytes, bytearray)) and 0 < len(datos) <= MAX_BYTES, "tamaño no válido")
    try:
        bruto = json.loads(datos)
    except (ValueError, UnicodeDecodeError):
        raise MensajeInvalido("no es JSON")
    _exigir(isinstance(bruto, dict), "no es un objeto")
    clase = CLASES.get(bruto.get("tipo"))
    _exigir(clase is not None, "tipo de mensaje desconocido")
    permitidos = set(clase.__dataclass_fields__)
    _exigir(set(bruto) <= permitidos, "campos desconocidos")
    faltan = permitidos - set(bruto)
    _exigir(not faltan, f"faltan campos: {', '.join(sorted(faltan))}")
    mensaje = clase(**bruto)
    mensaje.validar()
    return mensaje


def asunto(mensaje) -> str:
    return ASUNTO[mensaje.tipo]
