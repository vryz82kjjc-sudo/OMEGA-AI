"""Programa de prueba (paso 3): RIVER publica eventos de ejemplo en el buzón.

Uso: python -m river.demo_publicador --cuantos 20
Se sustituye en el paso 8 por los eventos reales de Zeek.
"""
import argparse
import asyncio
import random

from comun.bus import Bus
from comun.mensajes import Evento, crear


async def main(cuantos: int, sitio: str) -> None:
    bus = await Bus().conectar()
    for i in range(cuantos):
        evento = crear(Evento, sitio=sitio, origen="river", aparato_mac="aa:bb:cc:00:00:01",
                       aparato_ip="192.168.1.20", destino_ip="203.0.113.%d" % random.randint(1, 254),
                       destino_puerto=443, bytes_salida=random.randint(100, 5000),
                       bytes_entrada=random.randint(100, 50000), duracion_s=1.5, dominio="ejemplo.com", pais="ES")
        await bus.publicar(evento)
        print("RIVER publica", evento.id, flush=True)
    await bus.cerrar()


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--cuantos", type=int, default=20)
    a.add_argument("--sitio", default="casa")
    args = a.parse_args()
    asyncio.run(main(args.cuantos, args.sitio))
