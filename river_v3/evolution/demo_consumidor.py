"""Programa de prueba (paso 3): EVOLUTION lee los eventos del buzón.

Uso: python -m evolution.demo_consumidor
Si se cierra y se vuelve a abrir, sigue por donde iba sin perder ni repetir mensajes.
Se sustituye en los pasos 10 y 11 por el aprendizaje real.
"""
import asyncio

from comun.bus import Bus


async def main() -> None:
    bus = await Bus().conectar()

    async def recibir(evento):
        print("EVOLUTION recibe", evento.id, evento.aparato_mac, "->", evento.destino_ip, flush=True)

    try:
        await bus.suscribir("river.eventos", durable="evolution", manejador=recibir)
    finally:
        await bus.cerrar()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
