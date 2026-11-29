"""Buzón entre programas: NATS con JetStream.

RIVER, EVOLUTION y el panel nunca se llaman entre sí: publican y leen mensajes aquí.
Si un programa se cae, sus mensajes esperan en disco y los recibe al volver.

Garantías (comprobadas en pruebas/prueba_buzon.py):
  - Cada mensaje se valida antes de publicarlo y al recibirlo (comun.mensajes).
  - El id del mensaje evita duplicados si se publica dos veces dentro de 2 minutos.
    Pasado ese plazo, una segunda publicación SÍ se guarda: quien recibe debe tolerarlo.
  - Entrega "al menos una vez": un mensaje solo se confirma cuando el manejador termina
    sin error. Si el programa muere entre procesar y confirmar, ese mensaje se entrega
    otra vez. Por eso todo consumidor debe ser idempotente por `id` (en el paso 10, el id
    es la clave primaria del almacén). El buzón no puede garantizar "exactamente una vez".
  - Si el manejador lanza un error, la suscripción sigue: el mensaje se reintenta con
    espera creciente y, tras MAX_ENTREGAS intentos, se abandona, se cuenta en
    `abandonados` y se anota en el registro. Nunca se pierde en silencio.
  - Tras un fallo, el orden ya no está garantizado: el mensaje reintentado llega después
    de otros posteriores. Ningún consumidor debe depender del orden de llegada.
  - Lo que no cumple el formato se descarta y se cuenta, nunca bloquea la cola.
  - Una excepción que no es Exception (cierre del programa, cancelación) sí detiene la
    suscripción sin confirmar: equivale a que el programa se caiga.
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Awaitable, Callable

import nats
from nats.js.api import AckPolicy, ConsumerConfig, DeliverPolicy, RetentionPolicy, StorageType, StreamConfig
from nats.js.errors import NotFoundError

from comun.mensajes import MensajeInvalido, a_bytes, asunto, desde_bytes

STREAM = "RIVER"
ASUNTOS = ["river.>", "evolution.>"]
RETENCION_S = 30 * 86400                 # 30 días de historial en el buzón
MAX_BYTES = 2 * 1024**3                  # 2 GB como máximo en la Raspberry
DUPLICADOS_S = 120
MAX_ENTREGAS = 5
ESPERA_REINTENTO_S = (1, 5, 30, 120)     # espera antes del 2.º, 3.º, 4.º y 5.º intento

registro = logging.getLogger("river.bus")


class Bus:
    def __init__(self):
        self.nc = None
        self.js = None
        self.descartados = 0      # mal formados
        self.fallos = 0           # errores del manejador (cada intento)
        self.abandonados = 0      # mensajes que agotaron MAX_ENTREGAS

    async def conectar(self, url: str | None = None, token: str | None = None) -> "Bus":
        url = url or os.environ.get("RIVER_NATS_URL", "nats://127.0.0.1:4222")
        token = token if token is not None else os.environ.get("RIVER_NATS_TOKEN")
        nombre = os.environ.get("RIVER_PROGRAMA", "river")
        # 1) Prueba sin reintentos: un token o una dirección equivocados fallan en el acto,
        #    con un mensaje claro, en vez de reintentar para siempre llenando el registro.
        try:
            prueba = await nats.connect(url, token=token or None, name=nombre, allow_reconnect=False,
                                        connect_timeout=5, error_cb=self._silencio)
        except Exception as error:
            if "Authorization" in str(error):
                raise PermissionError("El buzón rechaza el token: revisa RIVER_NATS_TOKEN") from None
            raise ConnectionError(f"No puedo conectar con el buzón en {url}: {error}") from None
        await prueba.close()
        # 2) Conexión real: si el buzón se reinicia, se reconecta sola sin límite.
        self.nc = await nats.connect(url, token=token or None, name=nombre, max_reconnect_attempts=-1,
                                     reconnect_time_wait=2, error_cb=self._silencio)
        self.js = self.nc.jetstream()
        await self._asegurar_stream()
        return self

    async def _silencio(self, error) -> None:
        """Los cortes y reconexiones son normales: se cuentan, no se vuelcan como trazas."""
        self.errores_conexion = getattr(self, "errores_conexion", 0) + 1

    async def _asegurar_stream(self) -> None:
        config = StreamConfig(name=STREAM, subjects=ASUNTOS, retention=RetentionPolicy.LIMITS,
                              storage=StorageType.FILE, max_age=RETENCION_S, max_bytes=MAX_BYTES,
                              duplicate_window=DUPLICADOS_S, max_msg_size=16 * 1024)
        try:
            await self.js.stream_info(STREAM)
        except NotFoundError:
            await self.js.add_stream(config)

    async def publicar(self, mensaje) -> bool:
        """Publica y espera confirmación del buzón. Devuelve False si era un duplicado."""
        datos = a_bytes(mensaje)
        ack = await self.js.publish(asunto(mensaje), datos, headers={"Nats-Msg-Id": mensaje.id})
        return not ack.duplicate

    async def suscribir(self, asunto_filtro: str, durable: str,
                        manejador: Callable[[object], Awaitable[None]],
                        lote: int = 50, espera_ack_s: float = 30.0,
                        parar: asyncio.Event | None = None,
                        espera_reintento_s: tuple | None = None) -> None:
        """Lee mensajes con un consumidor duradero: recuerda por dónde iba aunque se reinicie.

        manejador(mensaje) debe terminar sin excepción para que el mensaje cuente como procesado,
        y debe ser idempotente por mensaje.id (la entrega es "al menos una vez").
        espera_reintento_s: esperas entre intentos fallidos (las pruebas las acortan).
        """
        esperas = espera_reintento_s or ESPERA_REINTENTO_S
        sub = await self.js.pull_subscribe(
            asunto_filtro, durable=durable, stream=STREAM,
            config=ConsumerConfig(ack_policy=AckPolicy.EXPLICIT, deliver_policy=DeliverPolicy.ALL,
                                  ack_wait=espera_ack_s, max_deliver=MAX_ENTREGAS))
        parar = parar or asyncio.Event()
        while not parar.is_set():
            try:
                lote_msgs = await sub.fetch(lote, timeout=1)
            except nats.errors.TimeoutError:
                continue
            for msg in lote_msgs:
                try:
                    mensaje = desde_bytes(msg.data)
                except MensajeInvalido:
                    self.descartados += 1
                    await msg.term()           # nunca se reintenta un mensaje mal formado
                    continue
                try:
                    await manejador(mensaje)
                except Exception as error:     # BaseException (cierre, cancelación) sí detiene
                    self.fallos += 1
                    intento = msg.metadata.num_delivered
                    if intento >= MAX_ENTREGAS:
                        self.abandonados += 1
                        registro.error("Abandono %s %s tras %d intentos: %r",
                                       mensaje.tipo, mensaje.id, intento, error)
                        await msg.term()
                    else:
                        espera = esperas[min(intento, len(esperas)) - 1]
                        registro.warning("Fallo %s %s (intento %d), reintento en %g s: %r",
                                         mensaje.tipo, mensaje.id, intento, espera, error)
                        await msg.nak(delay=espera)
                    continue
                await msg.ack()

    async def cerrar(self) -> None:
        if self.nc is not None:
            await self.nc.drain()
            self.nc = None
