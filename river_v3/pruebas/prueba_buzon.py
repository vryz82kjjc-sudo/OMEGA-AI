"""Pruebas de los pasos 2 y 3: formato de mensajes y buzón entre programas.

Uso: python pruebas/prueba_buzon.py
Necesita el ejecutable nats-server (en el PATH o en la variable NATS_SERVER).
Arranca su propio servidor en un puerto libre y una carpeta temporal: no toca nada tuyo.
"""
import asyncio
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from comun.bus import Bus  # noqa: E402
from comun.mensajes import (Decision, Evento, MensajeInvalido, Regla, Veredicto,  # noqa: E402
                            a_bytes, crear, desde_bytes)

resultados = []


def check(nombre, ok, detalle=""):
    resultados.append(ok)
    print(f"{'OK ' if ok else 'FALLO'} {nombre}{' · ' + detalle if detalle else ''}", flush=True)


def evento(**cambios):
    campos = dict(sitio="casa", origen="river", aparato_mac="aa:bb:cc:dd:ee:01", aparato_ip="192.168.1.20",
                  destino_ip="203.0.113.7", destino_puerto=443, bytes_salida=1200, bytes_entrada=48000,
                  duracion_s=2.5, dominio="ejemplo.com", pais="ES", asn=3352, reputacion=[])
    campos.update(cambios)
    return crear(Evento, **campos)


def rechaza(fn):
    try:
        fn()
    except MensajeInvalido:
        return True
    return False


def pruebas_formato():
    e = evento()
    ida_vuelta = desde_bytes(a_bytes(e))
    check("Formato: un evento va y vuelve idéntico", ida_vuelta == e)
    d = crear(Decision, sitio="casa", origen="river", evento_id=e.id, puntuacion=55, accion="dudoso",
              motivos=["fuera del perfil del aparato"])
    r = crear(Regla, sitio="casa", origen="evolution", regla_id=e.id, tipo_regla="bloquear_ip",
              valor="203.0.113.7", caduca_s=6 * 3600, motivo="lista ThreatFox")
    v = crear(Veredicto, sitio="casa", origen="panel", decision_id=d.id, veredicto="normal")
    check("Formato: decisión, regla y veredicto válidos", all(desde_bytes(a_bytes(m)) == m for m in (d, r, v)))
    check("Rechaza MAC mal escrita", rechaza(lambda: evento(aparato_mac="zz:zz")))
    check("Rechaza IP falsa", rechaza(lambda: evento(destino_ip="999.1.1.1")))
    check("Rechaza puntuación fuera de 0-100", rechaza(lambda: crear(
        Decision, sitio="casa", origen="river", evento_id=e.id, puntuacion=150, accion="pasa")))
    check("Rechaza regla sin caducidad o eterna", rechaza(lambda: crear(
        Regla, sitio="casa", origen="evolution", regla_id=e.id, tipo_regla="bloquear_ip",
        valor="203.0.113.7", caduca_s=10**9, motivo="x")))
    check("Rechaza acciones fuera de la lista cerrada", rechaza(lambda: crear(
        Regla, sitio="casa", origen="evolution", regla_id=e.id, tipo_regla="borrar_todo", valor="x", motivo="x")))
    check("Rechaza campos inventados al recibir", rechaza(lambda: desde_bytes(
        a_bytes(e).replace(b'"version":1', b'"version":1,"payload":"contenido"'))))
    check("Rechaza basura y mensajes enormes", rechaza(lambda: desde_bytes(b"no soy json"))
          and rechaza(lambda: desde_bytes(b"{" + b" " * 9000 + b"}")))


def puerto_libre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def arrancar_nats(binario, puerto, carpeta, token):
    proc = subprocess.Popen([binario, "-js", "-sd", carpeta, "-a", "127.0.0.1", "-p", str(puerto),
                             "--auth", token], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", puerto)) == 0:
                return proc
        time.sleep(0.1)
    raise RuntimeError("nats-server no arrancó")


async def pruebas_buzon(binario):
    carpeta = tempfile.mkdtemp(prefix="river_nats_")
    puerto, token = puerto_libre(), "token-de-prueba"
    url = f"nats://127.0.0.1:{puerto}"
    servidor = arrancar_nats(binario, puerto, carpeta, token)
    try:
        inicio = time.monotonic()
        try:
            intruso = await Bus().conectar(url, token="token-falso")
            await intruso.cerrar()
            check("Buzón: rechaza a quien no tiene el token", False)
        except PermissionError:
            check("Buzón: rechaza a quien no tiene el token, en el acto",
                  time.monotonic() - inicio < 5, f"{time.monotonic() - inicio:.1f} s")

        river = await Bus().conectar(url, token)
        enviados = [evento() for _ in range(100)]
        for e in enviados:
            await river.publicar(e)
        duplicado = await river.publicar(enviados[0])
        check("Buzón: un mensaje repetido no se duplica", duplicado is False)

        recibidos = []

        async def consumir(hasta, fallar_en=None):
            bus = await Bus().conectar(url, token)
            parar = asyncio.Event()

            async def manejar(m):
                if fallar_en is not None and len(recibidos) == fallar_en:
                    raise RuntimeError("EVOLUTION se cae a mitad")
                recibidos.append(m.id)
                if len(recibidos) >= hasta:
                    parar.set()
            try:
                await asyncio.wait_for(bus.suscribir("river.eventos", "evolution", manejar, lote=10,
                                                     espera_ack_s=1, parar=parar), timeout=20)
            except RuntimeError:
                pass
            finally:
                await bus.nc.close()

        await consumir(hasta=100, fallar_en=40)
        check("EVOLUTION se cae tras procesar 40", len(recibidos) == 40, f"{len(recibidos)} procesados")

        servidor.terminate()
        servidor.wait(timeout=10)
        await asyncio.sleep(0.5)
        servidor = arrancar_nats(binario, puerto, carpeta, token)
        comprobador = await Bus().conectar(url, token)
        info = await comprobador.js.stream_info("RIVER")
        await comprobador.cerrar()
        check("El propio buzón se reinicia sin perder lo guardado",
              info.state.messages == 100, f"{info.state.messages} mensajes en disco")

        await asyncio.sleep(1.5)            # pasa el plazo de confirmación: se reentrega lo pendiente
        await consumir(hasta=100)
        unicos = set(recibidos)
        check("Al volver, EVOLUTION recibe los 60 que faltaban",
              unicos == {e.id for e in enviados}, f"{len(unicos)}/100 distintos")
        check("Ningún mensaje se procesa dos veces", len(recibidos) == len(unicos),
              f"{len(recibidos)} procesados")

        # Un mensaje mal formado inyectado por otro programa se descarta y no atasca la cola
        await river.js.publish("river.eventos", b'{"tipo":"evento","aparato_mac":"esto no vale"}')
        ultimo = evento()
        await river.publicar(ultimo)
        bus = await Bus().conectar(url, token)
        vistos, parar = [], asyncio.Event()

        async def manejar(m):
            vistos.append(m.id)
            parar.set()
        await asyncio.wait_for(bus.suscribir("river.eventos", "evolution", manejar, parar=parar), timeout=10)
        check("Un mensaje mal formado se descarta y la cola sigue",
              vistos == [ultimo.id] and bus.descartados == 1, f"descartados={bus.descartados}")
        await bus.nc.close()
        await river.cerrar()
    finally:
        servidor.terminate()
        servidor.wait(timeout=10)
        shutil.rmtree(carpeta, ignore_errors=True)


if __name__ == "__main__":
    pruebas_formato()
    binario = os.environ.get("NATS_SERVER") or shutil.which("nats-server")
    if not binario:
        print("FALLO no encuentro nats-server: instálalo o indica su ruta en NATS_SERVER")
        resultados.append(False)
    else:
        asyncio.run(pruebas_buzon(binario))
    print(f"\n{sum(resultados)}/{len(resultados)} comprobaciones correctas")
    sys.exit(0 if all(resultados) else 1)
