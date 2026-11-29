# RIVER + EVOLUTION con panel

En Windows, extrae todo el ZIP y abre `INICIAR_RIVER.cmd`. La ventana muestra en directo lo que hace RIVER y debe quedar abierta. El panel se abre cuando el colector responde. También puedes ejecutar `py start_panel.py` en PowerShell o `python3 start_panel.py` en Linux. Usa Python 3.10 o posterior. Abre el panel en http://127.0.0.1:8090/ y genera una petición al servicio de prueba en http://127.0.0.1:8000/. Ctrl+C detiene los cuatro procesos.

## Qué hace

El proxy (puerto 8000) solo deja pasar las rutas definidas en `inline_gateway.py`. Envía metadatos (servicio, ruta, estado, latencia y un seudónimo del origen) mediante una cola de memoria y responde sin esperar a EVOLUTION. Nunca registra el contenido de las peticiones.

### Protección (bloquea, no solo avisa)

- **Límite por IP.** Si una IP hace más de 30 peticiones en 10 s, recibe `429 Too Many Requests` con `Retry-After` durante 5 minutos. Las demás IP siguen entrando. El panel muestra una alerta «IP bloqueada» por cada bloqueo, no una por petición.
- **Conexiones lentas (slowloris).** Cada lectura del socket tiene un plazo de 10 s. Una IP no puede tener más de 20 conexiones abiertas a la vez, y el total está limitado a 200.

### Detección (avisa en el panel)

- **Ráfaga de peticiones.** Cuenta las peticiones de cada servicio por ventanas de 10 s y aprende cuántas son habituales. Avisa si una ventana supera a la vez el doble de lo habitual, 5 desviaciones y un mínimo de 20 peticiones. Detecta ataques repartidos entre muchas IP que el límite por IP no ve. Empieza a avisar tras 5 minutos de aprendizaje.
- **Lentitud sostenida.** Aprende la latencia típica de cada servicio y estado HTTP (ventana de 256 peticiones). Avisa cuando 8 de las 10 últimas peticiones superan el p99 habitual y, además, el doble de la mediana. Un pico suelto no avisa. Un episodio largo avisa una sola vez. Empieza tras 50 peticiones.

Lo anómalo no entra en la referencia, así que un atacante no puede «enseñar» a RIVER que su ataque es normal.

## Ajustes (variables de entorno)

| Variable | Por defecto | Para qué |
|---|---|---|
| `RIVER_RATE_LIMIT` / `RIVER_RATE_WINDOW` | 30 / 10 | Peticiones permitidas por IP y ventana en segundos |
| `RIVER_BLOCK_SECONDS` | 300 | Duración del bloqueo |
| `RIVER_PROXY_HOPS` | 0 | **Obligatorio detrás de Render, Cloudflare o Nginx.** Número de proxies de confianza delante de RIVER. Con 0 se ignora `X-Forwarded-For` (no se puede falsificar). Si RIVER está detrás de un proxy y lo dejas en 0, todos los visitantes parecerán la misma IP y se bloquearían juntos. |
| `RIVER_SOCKET_TIMEOUT` | 10 | Plazo por lectura del socket |
| `RIVER_MAX_CONNECTIONS` / `RIVER_MAX_CONNECTIONS_PER_IP` | 200 / 20 | Conexiones simultáneas |
| `RIVER_BURST_MIN` | 20 | Mínimo de peticiones en 10 s para avisar de ráfaga |
| `RIVER_VERBOSE` | 0 | Con `1`, una línea por petición (solo para depurar) |
| `RIVER_LIVE_DB` | — | Ruta de una base SQLite existente |

## Registro

`INICIAR_RIVER.cmd` guarda lo mismo que muestra la ventana en `RIVER_ARRANQUE.log`. Al llegar a 5 MB rota a `RIVER_ARRANQUE.log.1`, así que nunca ocupa más de unos 10 MB. Solo registra arranque, errores, bloqueos y alertas. La primera vez que el proxy rechaza una ruta escribe `RIVER_RUTA_RECHAZADA`: si una web proxificada se ve rota (CSS, JS o imágenes), esas líneas dicen qué rutas faltan por permitir.

Privacidad: la base y el panel guardan un seudónimo del origen (HMAC con clave aleatoria en cada arranque), nunca la IP. La IP completa solo aparece en el registro cuando se bloquea, para que el administrador pueda actuar. Tenlo en cuenta en el registro de actividades de tratamiento (RGPD).

## Base de datos

En Windows la base activa está en `%LOCALAPPDATA%\RIVER\evolution_live.sqlite`. Las bases de versiones anteriores se actualizan solas al arrancar y conservan su historial. Las referencias de latencia se reaprenden con el nuevo método durante las primeras 50 peticiones. La revisión manual de alertas queda guardada en SQLite y no sirve como etiqueta automática de entrenamiento. La base conserva el historial, así que hay que vigilar su tamaño durante un piloto. Los procesos de laboratorio originales siguen disponibles por separado.

## Pruebas

- `python pruebas/prueba_detectores.py`: 10 escenarios de tráfico normal, ataques y degradaciones con datos sintéticos (unos 3 minutos, sin abrir puertos).
- `python3 pruebas/prueba_proxy.py`: prueba completa del proxy (bloqueo, slowloris, migración, panel y registro). Solo en Linux y con RIVER cerrado.
