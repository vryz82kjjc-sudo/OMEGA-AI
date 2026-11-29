# RIVER + EVOLUTION · v3 en construcción

**Guía paso a paso para construirlo (también con Claude Code): `GUIA_CONSTRUCCION.md`.**
Plan y decisiones: documento «RIVER + EVOLUTION · Plan calibrado».

## Estado de los pasos

| Paso | Qué | Estado |
|---|---|---|
| 1 | Raspberry Pi 5 con Docker | Te toca a ti: `docs/PASO1_raspberry.md` |
| 2 | Estructura del proyecto sin romper v2 | Hecho · v2 pasa sus 36 comprobaciones |
| 3 | Buzón entre programas y formato común de mensajes | Hecho · 16/16 comprobaciones |
| 4 | RIVER como DNS de la red | Siguiente |

## Qué hay en cada carpeta

| Carpeta | Contenido |
|---|---|
| `comun/` | `mensajes.py`: los 4 tipos de mensaje (evento, decisión, regla, veredicto) y su validación · `bus.py`: el buzón NATS |
| `river/` | Por ahora, `demo_publicador.py`. Aquí irán el sensor, la puntuación y el ejecutor |
| `evolution/` | Por ahora, `demo_consumidor.py`. Aquí irán el historial, los perfiles y el aprendizaje |
| `panel/` | Vacía hasta el paso 9 |
| `pruebas/` | `prueba_buzon.py` |
| `v2/` | La versión anterior intacta, con su lanzador y sus pruebas |
| `docs/` | Guías paso a paso |

## Garantías del buzón (comprobadas en `pruebas/prueba_buzon.py`)

- Solo entra quien tiene el token, y un token equivocado falla en el acto con un mensaje claro.
- Si EVOLUTION se cae a mitad, al volver recibe lo que faltaba: ni pierde ni repite mensajes.
- Si el propio buzón se reinicia, lo guardado sigue en disco.
- Un mensaje publicado dos veces se guarda una sola vez.
- Un mensaje mal formado se descarta sin atascar la cola.
- Toda regla caduca (máximo una semana) y solo admite acciones de una lista cerrada.

## Probar sin Raspberry (en un PC con Linux o macOS)

```
pip install -r requirements.txt
# descarga nats-server de github.com/nats-io/nats-server/releases
NATS_SERVER=/ruta/a/nats-server python3 pruebas/prueba_buzon.py
```
