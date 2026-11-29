# RIVER + EVOLUTION · v3 en construcción

**Guía paso a paso para construirlo (también con Claude Code): `GUIA_CONSTRUCCION.md`.**
Plan y decisiones: documento «RIVER + EVOLUTION · Plan calibrado».

## Estado de los pasos

| Paso | Qué | Estado |
|---|---|---|
| 1 | Raspberry Pi 5 con Docker | Te toca a ti: `docs/PASO1_raspberry.md` |
| 2 | Estructura del proyecto sin romper v2 | Hecho · v2 pasa sus 36 comprobaciones |
| 3 | Buzón entre programas y formato común de mensajes | Hecho y auditado · buzón 20/20 · mensajes 23/23 |
| 4 | RIVER como DNS de la red | Siguiente |

## Qué hay en cada carpeta

| Carpeta | Contenido |
|---|---|
| `comun/` | `mensajes.py`: los 4 tipos de mensaje (evento, decisión, regla, veredicto) y su validación · `bus.py`: el buzón NATS |
| `river/` | Por ahora, `demo_publicador.py`. Aquí irán el sensor, la puntuación y el ejecutor |
| `evolution/` | Por ahora, `demo_consumidor.py`. Aquí irán el historial, los perfiles y el aprendizaje |
| `panel/` | Vacía hasta el paso 9 |
| `pruebas/` | `prueba_buzon.py` (necesita nats-server) · `prueba_mensajes.py` (no lo necesita) |
| `v2/` | La versión anterior intacta, con su lanzador y sus pruebas |
| `docs/` | Guías paso a paso |

## Garantías del buzón (comprobadas en `pruebas/prueba_buzon.py` y `pruebas/prueba_mensajes.py`)

- Solo entra quien tiene el token, y un token equivocado falla en el acto con un mensaje claro.
- Si EVOLUTION se cae a mitad, al volver recibe lo que faltaba sin perder nada.
- Entrega **al menos una vez**, no "exactamente una vez": si un programa muere después de
  procesar un mensaje y antes de confirmarlo, ese mensaje le llega otra vez. Todo consumidor
  debe ser idempotente por `id` (en el paso 10, el `id` es la clave primaria del almacén).
- Si el manejador falla, la suscripción sigue: se reintenta (1, 5, 30 y 120 s) y, tras 5
  intentos, el mensaje se abandona, se cuenta (`bus.abandonados`) y se anota en el registro.
- Tras un reintento el orden de llegada no está garantizado.
- Si el propio buzón se reinicia, lo guardado sigue en disco.
- Un mensaje publicado dos veces **dentro de 2 minutos** se guarda una sola vez.
- Un mensaje mal formado, con campos de más **o de menos**, se descarta sin atascar la cola.
  Ningún campo ausente se rellena con un valor por defecto.
- Cada tipo solo admite ciertos orígenes (una regla solo puede venir de `evolution`). Es
  coherencia, no autenticación: hasta el paso 13 (firma), quien tenga el token puede
  hacerse pasar por EVOLUTION.
- Dominios y MAC se pasan a minúsculas; las IP deben venir como texto.
- Toda regla caduca (máximo una semana) y solo admite acciones de una lista cerrada.

## Auditoría del paso 3 (29-11-2026)

Fallos encontrados y corregidos, cada uno con su prueba (las pruebas nuevas fallan con el
código anterior y pasan con el actual):

1. `desde_bytes` rellenaba campos ausentes (una regla sin `caduca_s` valía 3600 s; sin `id`
   recibía uno nuevo, lo que anulaba el control de duplicados).
2. Las IP escritas como número (`3232235777`) se aceptaban.
3. Cualquier programa podía emitir reglas (`origen="panel"`).
4. Un error del manejador detenía toda la suscripción, y tras 5 intentos el mensaje se perdía
   sin dejar rastro. La garantía "no repite" era falsa (ver arriba).
5. Dominios y MAC en mayúsculas se rechazaban: se habrían perdido eventos reales de Zeek.

Pendiente, sin corregir: el token de NATS va en la línea de órdenes de `docker-compose.yml`
y se ve con `docker inspect`. Se resolverá con un archivo de configuración en el paso 22.

Verificado en un contenedor Linux con Python 3.13 (no 3.12) y nats-server 2.10.7; aún no en
la Raspberry. v2 sigue pasando 36/36 (proxy 26/26, detectores 10/10).

## Probar sin Raspberry (en un PC con Linux o macOS)

```
pip install -r requirements.txt
# descarga nats-server de github.com/nats-io/nats-server/releases
NATS_SERVER=/ruta/a/nats-server python3 pruebas/prueba_buzon.py   # o: apt install nats-server
python3 pruebas/prueba_mensajes.py
```
