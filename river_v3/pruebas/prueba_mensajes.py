"""Pruebas del formato de mensajes al recibir (comun/mensajes.py). No necesita el buzón.

Uso: python3 pruebas/prueba_mensajes.py
Cada comprobación corresponde a un fallo encontrado en la auditoría del paso 3.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from comun.mensajes import (Decision, Evento, MensajeInvalido, Regla, Veredicto,  # noqa: E402
                            a_bytes, crear, desde_bytes)

resultados = []


def check(nombre, ok, detalle=""):
    resultados.append(ok)
    print(f"{'OK ' if ok else 'FALLO'} {nombre}{' · ' + detalle if detalle else ''}", flush=True)


def motivo_rechazo(datos):
    """Devuelve el motivo del rechazo, o None si el mensaje se aceptó."""
    try:
        desde_bytes(json.dumps(datos).encode() if isinstance(datos, dict) else datos)
    except MensajeInvalido as error:
        return str(error)
    return None


def evento(**cambios):
    campos = dict(sitio="casa", origen="river", aparato_mac="aa:bb:cc:dd:ee:01", aparato_ip="192.168.1.20",
                  destino_ip="203.0.113.7", destino_puerto=443, dominio="ejemplo.com")
    campos.update(cambios)
    return crear(Evento, **campos)


def dic(mensaje):
    return json.loads(a_bytes(mensaje))


e = evento()
regla = crear(Regla, sitio="casa", origen="evolution", regla_id=e.id, tipo_regla="bloquear_dominio",
              valor="malo.example", caduca_s=3600, motivo="lista")
decision = crear(Decision, sitio="casa", origen="river", evento_id=e.id, puntuacion=55, accion="dudoso")
veredicto = crear(Veredicto, sitio="casa", origen="panel", decision_id=decision.id, veredicto="normal")

# 1) Campos ausentes: antes se rellenaban con valores por defecto (id nuevo, ts actual, 3600 s...)
for tipo, mensaje, campo in [("regla", regla, "caduca_s"), ("regla", regla, "id"), ("regla", regla, "firma"),
                             ("decisión", decision, "accion"), ("decisión", decision, "puntuacion"),
                             ("evento", e, "ts"), ("veredicto", veredicto, "veredicto")]:
    datos = dic(mensaje)
    del datos[campo]
    m = motivo_rechazo(datos)
    check(f"Rechaza {tipo} sin '{campo}'", m is not None and campo in m, m or "ACEPTADO")

# Todos los tipos siguen yendo y volviendo idénticos
check("Los 4 tipos válidos van y vuelven idénticos",
      all(desde_bytes(a_bytes(m)) == m for m in (e, regla, decision, veredicto)))

# 2) IP escrita como número
for campo, valor in [("aparato_ip", 3232235777), ("destino_ip", 1)]:
    datos = dic(e)
    datos[campo] = valor
    check(f"Rechaza {campo} como entero ({valor})", motivo_rechazo(datos) is not None)

# 3) Origen incoherente con el tipo
casos = [("regla", regla, "panel"), ("regla", regla, "river"), ("regla", regla, "agente"),
         ("evento", e, "evolution"), ("decisión", decision, "panel"), ("veredicto", veredicto, "evolution")]
for tipo, mensaje, origen in casos:
    datos = dic(mensaje)
    datos["origen"] = origen
    check(f"Rechaza {tipo} con origen '{origen}'", motivo_rechazo(datos) is not None)
datos = dic(veredicto)
datos["quien"] = "agente"
check("Rechaza veredicto 'del agente' enviado por el panel", motivo_rechazo(datos) is not None)
check("Acepta veredicto del agente desde el agente", motivo_rechazo(dict(dic(veredicto), quien="agente",
                                                                          origen="agente")) is None)
check("Acepta decisión de EVOLUTION y veredicto del dueño por Telegram (river)",
      motivo_rechazo(dict(dic(decision), origen="evolution")) is None
      and motivo_rechazo(dict(dic(veredicto), origen="river")) is None)

# 4) Mayúsculas de Zeek: se normalizan en lugar de perder el evento
datos = dict(dic(e), dominio="Example.COM", aparato_mac="AA:BB:CC:DD:EE:01")
try:
    m = desde_bytes(json.dumps(datos).encode())
    check("Normaliza dominio y MAC en mayúsculas", (m.dominio, m.aparato_mac) == ("example.com", "aa:bb:cc:dd:ee:01"))
except MensajeInvalido as error:
    check("Normaliza dominio y MAC en mayúsculas", False, str(error))
r = crear(Regla, sitio="casa", origen="evolution", regla_id=e.id, tipo_regla="aislar_mac",
          valor="AA:BB:CC:DD:EE:02", caduca_s=3600, motivo="x")
check("Normaliza la MAC de una regla", r.valor == "aa:bb:cc:dd:ee:02")

# Lo que ya funcionaba sigue funcionando
datos = dict(dic(e), extra="contenido")
check("Sigue rechazando campos inventados", motivo_rechazo(datos) is not None)
check("Sigue rechazando dominios con caracteres no válidos", motivo_rechazo(dict(dic(e), dominio="a b.com")) is not None)

print(f"\n{sum(resultados)}/{len(resultados)} comprobaciones correctas")
sys.exit(0 if all(resultados) else 1)
