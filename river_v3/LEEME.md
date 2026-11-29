# RIVER + EVOLUTION · v3 en construcción

**Guía paso a paso para construirlo (también con Claude Code): `GUIA_CONSTRUCCION.md`.**
Plan y decisiones: documento «RIVER + EVOLUTION · Plan calibrado».

## Estado de los pasos

| Paso | Qué | Estado |
|---|---|---|
| 1 | Raspberry Pi 5 con Docker | Te toca a ti: `docs/PASO1_raspberry.md` |
| 2 | Estructura del proyecto sin romper v2 | Hecho · v2 pasa sus 36 comprobaciones |
| 3 | Buzón entre programas y formato común de mensajes | Hecho y auditado · buzón 20/20 · mensajes 23/23 |
| 4 | RIVER como DNS de la red | Código hecho · dns 36/36 · comprobar_casa 13/13 · **falta en casa**: `docs/PASO4_dns.md`, punto 7 |
| 4b | Paso 4 en un PC con Windows 11 | Instalador escrito, **sin ejecutar**: `docs/PASO4_windows.md` |
| 5 | Sensor: Zeek + JA4+ | Cuando el paso 4 cumpla su «Listo cuando» |

## Qué hay en cada carpeta

| Carpeta | Contenido |
|---|---|
| `comun/` | `mensajes.py`: los 4 tipos de mensaje (evento, decisión, regla, veredicto) y su validación · `bus.py`: el buzón NATS |
| `river/` | `dns/`: plantilla de Unbound, `configurar.py`, zona de bloqueos y `rpz.py`, `lector_dns.py`, `comprobar_casa.py` (el «Listo cuando»), `cliente.py` · `demo_publicador.py`. Aquí irán el sensor, la puntuación y el ejecutor |
| `evolution/` | Por ahora, `demo_consumidor.py`. Aquí irán el historial, los perfiles y el aprendizaje |
| `panel/` | Vacía hasta el paso 9 |
| `pruebas/` | `prueba_buzon.py` (necesita nats-server) · `prueba_mensajes.py` · `prueba_dns.py` (necesita unbound) · `prueba_comprobar_casa.py` |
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

## Paso 4 · qué está comprobado y qué no

Comprobado en un PC Linux con Unbound 1.19.2 (`pruebas/prueba_dns.py`, 36/36, estable en varias ejecuciones):
resuelve a través de RIVER; un dominio en la zona y sus subdominios dan NXDOMAIN aunque estuvieran
en caché; la zona se recarga sin reiniciar; un equipo de fuera de la red recibe REFUSED; no escucha
en otras IP; protección de *rebinding*; nombres de casa por el router; el lector entiende todas
las líneas reales, sobrevive a la rotación sin perder ni repetir y tiene topes de memoria.
Cada una de estas propiedades se rompió a propósito en la plantilla y la prueba lo detectó.

Comprobado sin ejecutar: en el código fuente de Unbound 1.17.1 (Raspberry Pi OS bookworm) y 1.22.0
(trixie) existen todas las opciones y valores de la plantilla, y el formato del registro es el mismo
(el lector acepta además las variantes FORMERR, `log-destaddr` y `log-tag-queryreply`). AppArmor: el
perfil con el permiso de RIVER pasa `apparmor_parser`. Compilar Unbound para ejecutarlo no estaba permitido aquí.

Medido: Unbound no registra los paquetes con cabecera mal formada (los rechaza antes; la prueba lo vigila).

`river/dns/comprobar_casa.py` mide en la Raspberry el «Listo cuando». Ejecutarlo aquí, sin
Raspberry, destapó dos OK falsos (un interceptor de DNS respondía NXDOMAIN a todo; 0 aparatos
contaban como "todos"); se corrigieron y tienen prueba.

Sin comprobar: resolución real en internet (el PC de pruebas interceptaba el DNS saliente; en la
Raspberry: `python3 pruebas/prueba_dns.py --internet`, 38/38), AppArmor aplicado, Unbound 1.17/1.22
ejecutándose, el formato de `nmcli` y el «Listo cuando»: `python3 -m river.dns.comprobar_casa --barrido`.

Diferencias con la guía, justificadas en `docs/PASO4_dns.md`:
- `log-queries` apagado: la línea de respuesta ya contiene la consulta.
- Archivos añadidos: `river/dns/configurar.py` (valida y genera la configuración),
  `river/dns/rpz.py` (escribe y recarga la zona; solo lo usará `river/ejecutor.py`),
  `river/dns/logrotate.conf`, `river/dns/apparmor-unbound.local`.
- **Decisión pendiente para el paso 7:** el registro de Unbound no trae las IP de las respuestas.
  Opciones: `dns.log` de Zeek (paso 5) o dnstap (requiere una librería nueva).

## Probar sin Raspberry (en un PC con Linux o macOS)

```
pip install -r requirements.txt
# descarga nats-server de github.com/nats-io/nats-server/releases
NATS_SERVER=/ruta/a/nats-server python3 pruebas/prueba_buzon.py   # o: apt install nats-server
python3 pruebas/prueba_mensajes.py
sudo apt install unbound && python3 pruebas/prueba_dns.py
python3 pruebas/prueba_comprobar_casa.py
```
