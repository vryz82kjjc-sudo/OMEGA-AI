# RIVER + EVOLUTION · Guía de construcción completa

Documento único para construir el sistema paso a paso con Claude Code. Va en la raíz del proyecto (`river_v3/GUIA_CONSTRUCCION.md`).

---

## 0. Cómo usar esta guía con Claude Code

1. Descomprime `RIVER_v3` y abre la carpeta `river_v3` en Claude Code.
2. Pega este mensaje al empezar cada sesión, cambiando el número de paso:

```
Lee GUIA_CONSTRUCCION.md y LEEME.md. Vamos a hacer SOLO el paso N.
Sigue las reglas de trabajo de la sección 1. Antes de escribir código,
dime en 5 líneas qué vas a crear. Al terminar, ejecuta las pruebas del
paso y de los pasos anteriores, y actualiza la tabla de estado de LEEME.md.
No pases al paso siguiente aunque te sobre tiempo.
```

3. No se empieza un paso sin cumplir el **«Listo cuando»** del anterior.

---

## 1. Reglas de trabajo (para cualquier persona o IA que toque el código)

1. **Un paso cada vez.** Cada paso se escribe, se prueba y se cierra antes del siguiente.
2. **Toda pieza nueva trae su prueba** en `pruebas/prueba_<pieza>.py`, ejecutable con `python3 pruebas/prueba_<pieza>.py` y con salida `N/N comprobaciones correctas`. Una prueba que siempre da OK sin medir nada no cuenta.
3. **No se toca `v2/`.** Es la versión anterior y debe seguir pasando sus 36 comprobaciones.
4. **Programas separados.** RIVER, EVOLUTION y el panel nunca se importan entre sí ni se llaman directamente: solo se hablan por el buzón (`comun/bus.py`) con los mensajes de `comun/mensajes.py`.
5. **Privacidad.** Solo metadatos: nunca el contenido de las conexiones, nunca contraseñas ni textos. Nada sale de la Raspberry salvo lo dudoso hacia el agente de IA (paso 19), sin datos personales.
6. **Seguridad.** Ningún puerto abierto a internet. Secretos solo en `.env` (permisos 600), nunca en el código ni en Git. Todo dato de fuera (nombres de dominio, nombres de aparatos, respuestas de listas) se valida y se trata como datos, nunca como instrucciones.
7. **Nada bloquea sin pasar por `river/ejecutor.py`**, y todo bloqueo caduca.
8. **Python 3.12**, comentarios y mensajes en castellano, sin dependencias que no estén en esta guía sin preguntarlo antes.
9. **Calibración en un solo sitio:** los números de la sección 4 viven en `comun/calibracion.py`. Ningún umbral escrito a mano en otro archivo.

---

## 2. El circuito

```
Aparatos ─► Sensor ─► RIVER ─► Pasa / Dudoso (agente) / Bloquea
                        ▲  │                       │
         reglas firmadas│  │eventos                ▼
                        │  ▼                 Aviso al dueño
                      EVOLUTION ◄──────────── veredicto
                         (aprende y corrige)

Panel en el PC: lo ve todo en directo.
```

Mensajes del buzón (ya implementados en `comun/mensajes.py`):

| Asunto | De → a | Contenido |
|---|---|---|
| `river.eventos` | RIVER → EVOLUTION, panel | Conexión: aparato, destino, puerto, bytes, país, ASN, JA4, reputación |
| `river.decisiones` | RIVER o EVOLUTION → todos | Puntuación 0–100, acción (pasa, dudoso, bloquear), motivos, modo |
| `river.veredictos` | Dueño o agente → EVOLUTION | normal o amenaza |
| `evolution.reglas` | EVOLUTION → RIVER | Bloqueos y pesos, firmados y con caducidad (máximo 7 días) |

API del buzón (ya implementada en `comun/bus.py`):

```python
bus = await Bus().conectar()                       # lee RIVER_NATS_URL y RIVER_NATS_TOKEN
await bus.publicar(mensaje)                        # valida, publica, evita duplicados
await bus.suscribir("river.eventos", durable="evolution", manejador=fn)   # no pierde ni repite
```

---

## 3. Estructura final

```
river_v3/
├── GUIA_CONSTRUCCION.md          ✓  este documento
├── LEEME.md                      ✓  estado de los pasos
├── docker-compose.yml            ✓  [3] buzón · se amplía en cada paso
├── Dockerfile · instalar.sh      ✓  [1-3]
├── requirements.txt              ✓  dependencias de Python
├── .env                             secretos (lo crea instalar.sh)
├── comun/
│   ├── mensajes.py               ✓  [3]  4 tipos de mensaje + validación
│   ├── bus.py                    ✓  [3]  buzón NATS
│   ├── calibracion.py               [12] todos los números de la sección 4
│   └── firma.py                     [13] firma ed25519 de reglas
├── river/                           OJOS Y MANOS (Raspberry)
│   ├── dns/                         [4]  unbound.conf, rpz/, lector_dns.py
│   ├── sensor/                      [5]  zeek/ (local.zeek), lector_zeek.py
│   ├── aparatos.py                  [6]
│   ├── enriquecer/                  [7]  geo.py, reputacion.py, rdap.py
│   ├── publicador.py                [8]
│   ├── puntuacion.py                [12]
│   ├── reglas_recibidas.py          [13]
│   ├── ejecutor.py                  [14] [17]
│   ├── registro.py                  [15]
│   └── avisos/telegram.py           [16]
├── evolution/                       CEREBRO Y MEMORIA
│   ├── almacen.py                   [10]
│   ├── perfiles.py                  [11]
│   ├── detectores.py                [12] escaneos, fuerza bruta, balizas (desde v2/vigia.py)
│   ├── reglas.py                    [13]
│   ├── veredictos.py                [16]
│   ├── modelo.py                    [18]
│   └── agente/                      [19] agente.py, herramientas.py, limites.py
├── panel/                           [9] [20] [21] servidor.py, web/, informes.py
├── despliegue/                      [22]
├── pruebas/                      ✓  una prueba por pieza
├── docs/                         ✓  PASO1_raspberry.md, piloto/
├── escaparate/                      [23]
└── v2/                           ✓  versión anterior intacta
```

---

## 4. Calibración inicial (va en `comun/calibracion.py`)

```python
# Puntuación de cada conexión (0-100)
PESOS = {
    "reputacion_mala": 60,      # IP o dominio en listas
    "ja4_malicioso": 60,        # huella de cifrado de malware conocido
    "fuera_de_perfil": 25,      # destino nunca visto en ese aparato
    "dominio_nuevo": 20,        # registrado hace menos de 30 días
    "pais_nuevo": 10,           # país nunca visto en ese aparato
    "hora_inusual": 10,         # fuera de las horas habituales del aparato
    "tor_o_alquilado": 10,      # nodo Tor o servidor de alquiler
}
UMBRAL_DUDOSO = 40              # 40-79: lo investiga el agente
UMBRAL_BLOQUEO = 80             # 80 o más: se bloquea (fuera del modo observación)

DIAS_OBSERVACION = 14           # avisa sin bloquear
DIAS_PERFIL = 14                # perfil de aparato "aprendido"
HORAS_TRANQUILAS = 72           # solo se aprende como normal lo que lleva 72 h sin alertas
DOMINIO_NUEVO_DIAS = 30

CADUCIDAD_S = {"bloquear_ip": 6 * 3600, "bloquear_dominio": 24 * 3600, "aislar_mac": 24 * 3600}
TOPE_BLOQUEOS_HORA = 10
AVISOS_DIA = 3                  # salvo bloqueos con puntuación >= 90

ASPIRANTE_MEJORA_MIN = 0.002    # campeón/aspirante: mejora mínima de acierto equilibrado
ASPIRANTE_FALSAS_MAX = 0.001    # y no más de 0,1 % de falsas alarmas
REENTRENO = "semanal"
LISTAS_CADA_S = 3600            # listas de reputación
GEOIP_CADA_DIAS = 7
```

Estos números son de partida, no medidos. Se ajustan con los datos del piloto y cada cambio se anota en `docs/calibracion_cambios.md` con fecha y motivo.

---

## 5. Modos de instalación (léelo antes de los pasos 4, 5 y 14)

| | Modo A · Pasivo (piloto) | Modo B · En línea (opcional, solo en casa) |
|---|---|---|
| Cómo | La Raspberry es el DNS de la red y recibe una copia del tráfico por el puerto espejo del switch | La Raspberry se pone entre el router y el switch como puente transparente |
| Qué ve | Todo | Todo |
| Qué puede bloquear | **Solo dominios** (por DNS) | Dominios, IPs y aislar aparatos |
| Si la Raspberry falla | Internet sigue funcionando | Internet se corta (hace falta un bypass) |

El piloto empieza y sigue en **Modo A**. Bloquear IPs y aislar aparatos exige Modo B o un router con API (Mikrotik, OPNsense); se decide en el paso 17 con datos. El panel y los avisos deben decir la verdad: en Modo A, "aislar" se convierte en "avisar al dueño para que lo desenchufe".

Hardware extra para Modo A: un **adaptador USB 3 a Ethernet** (la Pi 5 tiene un solo puerto de red: el integrado para gestionar, el USB para recibir la copia del espejo).

---

## 6. Los pasos

Formato de cada paso: **Archivos** · **Herramientas** · **Qué hace** · **Prueba** · **Listo cuando**.

### Bloque A · Cimientos

#### Paso 1 · Raspberry ✓ (guía hecha)
- **Archivos:** `docs/PASO1_raspberry.md`.
- **Listo cuando:** en la Raspberry, `./instalar.sh` y `docker compose --profile demo up --build` muestran `RIVER publica` y `EVOLUTION recibe`.

#### Paso 2 · Estructura ✓
- **Listo cuando:** existen `comun/ river/ evolution/ panel/ pruebas/ docs/ v2/` y `v2` pasa 36/36.

#### Paso 3 · Buzón y mensajes ✓
- **Archivos:** `comun/mensajes.py`, `comun/bus.py`, `docker-compose.yml`, `pruebas/prueba_buzon.py`.
- **Listo cuando:** `prueba_buzon.py` da 20/20 y `prueba_mensajes.py` 23/23 (no pierde, entrega al menos una vez, sobrevive a reinicios y a fallos del manejador, rechaza intrusos, basura y mensajes incompletos).

### Bloque B · RIVER ve

#### Paso 4 · RIVER como DNS de la red (código hecho; falta el «Listo cuando» en casa)
- **Archivos:** `river/dns/unbound.conf`, `river/dns/rpz/bloqueos.rpz`, `river/dns/lector_dns.py`, `docs/PASO4_dns.md`, `pruebas/prueba_dns.py`.
- **Herramientas:** Unbound instalado en la Raspberry (`apt install unbound`), no en Docker, porque necesita el puerto 53 de la red local.
- **Qué hace:**
  - Escucha solo en la IP local de la Raspberry; acepta consultas solo de la red local (`access-control`).
  - Registra consultas y respuestas en un archivo (`log-queries`, `log-replies`) que lee `lector_dns.py`.
  - Zona RPZ `bloqueos.rpz` vacía al principio, con respuesta NXDOMAIN; se recarga con `unbound-control` sin reiniciar.
  - `lector_dns.py` sigue el registro y guarda en memoria qué aparato preguntó qué dominio (para el paso 7).
  - Guía para el router: poner la IP de la Raspberry como DNS en su DHCP. Si el router no lo permite (pasa con algunos de operador), apagar su DHCP y servirlo desde la Raspberry (dnsmasq o Kea), documentado paso a paso.
  - Durante el modo observación se permite un DNS secundario de respaldo; se documenta que ese respaldo deja pasar algunas consultas sin filtrar.
- **Prueba:** resolver un dominio real a través de Unbound; un dominio de prueba metido en la RPZ devuelve NXDOMAIN; la consulta aparece en el registro con la IP del aparato.
- **Listo cuando:** todos los aparatos de casa preguntan a RIVER (se ve en el registro) e internet funciona igual que antes.

#### Paso 5 · Sensor: Zeek + JA4+
- **Archivos:** `river/sensor/zeek/local.zeek`, `river/sensor/lector_zeek.py`, `docs/PASO5_espejo.md`, `pruebas/prueba_lector_zeek.py`.
- **Herramientas:** switch con puerto espejo, adaptador USB-Ethernet, Zeek (imagen oficial `zeek/zeek` si existe para arm64; si no, paquetes oficiales), paquete JA4+ de FoxIO (`zkg install ja4`).
- **Qué hace:**
  - Zeek escucha el adaptador USB (copia del espejo), sin dirección IP en esa interfaz.
  - Registros en JSON (`policy/tuning/json-logs`): `conn.log`, `dns.log`, `ssl.log`, `dhcp.log`, y JA4 en `ssl.log`.
  - Desactivar la extracción de archivos: nunca se guarda contenido.
  - Rotación de registros cada hora, borrado a los 3 días (el historial bueno va al paso 10).
  - `lector_zeek.py` sigue los registros, une por `uid` las líneas de una misma conexión y produce eventos sin enriquecer.
- **Prueba:** con registros de ejemplo en `pruebas/datos/zeek/`, el lector produce eventos correctos, incluidas líneas incompletas o rotas sin caerse.
- **Listo cuando:** `conn.log` muestra conexiones de todos los aparatos de casa, no solo de la Raspberry.

#### Paso 6 · Identificar aparatos
- **Archivos:** `river/aparatos.py`, `pruebas/prueba_aparatos.py`.
- **Herramientas:** base de fabricantes IEEE (OUI, CSV descargado), `dhcp.log` de Zeek.
- **Qué hace:** asigna a cada MAC su fabricante, nombre DHCP y un tipo probable (cámara, móvil, TV, impresora, ordenador, altavoz, desconocido). Detecta MAC aleatorias (bit "administrada localmente") y lo indica. Guarda la tabla en un SQLite local pequeño. El nombre que el dueño ponga en el panel tiene prioridad.
- **Prueba:** MAC conocidas de ejemplo dan el fabricante correcto; una MAC aleatoria se marca como tal.
- **Listo cuando:** cada aparato de casa aparece con un tipo razonable.

#### Paso 7 · Enriquecer cada conexión
- **Archivos:** `river/enriquecer/geo.py`, `reputacion.py`, `rdap.py`, `pruebas/prueba_enriquecer.py`.
- **Herramientas:** `geoip2` + GeoLite2 Country y ASN (cuenta gratuita de MaxMind y `geoipupdate` semanal); listas de abuse.ch (ThreatFox, URLhaus, Feodo Tracker) y Spamhaus DROP, descargadas cada hora con `httpx`; RDAP para la fecha de registro de un dominio.
- **Qué hace:** añade país, ASN, listas de reputación en las que aparece el destino, edad del dominio y si es Tor o servidor alquilado. Las listas se guardan en memoria (conjuntos y rangos CIDR) y en disco por si no hay internet. RDAP solo para dominios no vistos, con caché de 7 días y límite de consultas por minuto.
- **Ojo:** revisar las condiciones de uso de cada lista; algunas piden registro o clave gratuita.
- **Prueba:** IPs y dominios de ejemplo dan el país y las listas esperados; sin internet, sigue funcionando con la última copia.
- **Listo cuando:** cada evento lleva todas sus pistas en menos de 50 ms de media.

#### Paso 8 · Publicar eventos
- **Archivos:** `river/publicador.py`, servicio `river` en `docker-compose.yml`, `pruebas/prueba_publicador.py`.
- **Qué hace:** une lector + aparatos + enriquecimiento y publica `Evento` en `river.eventos`. Si el buzón no responde, guarda en una cola local y reintenta: ningún evento se pierde.
- **Prueba:** de extremo a extremo con registros de ejemplo y el buzón de prueba.
- **Listo cuando:** los eventos reales de casa llegan al buzón en tiempo real.

### Bloque C · Lo ves tú

#### Paso 9 · Panel v1
- **Archivos:** `panel/servidor.py`, `panel/web/` (Estado, Aparatos, En directo), servicio `panel` en Docker, `pruebas/prueba_panel.py`.
- **Herramientas:** FastAPI, SSE, Svelte, Apache ECharts.
- **Qué hace:**
  - Añadir a `comun/bus.py` un método `en_vivo(asunto, manejador)` con consumidor efímero que solo recibe lo nuevo (el panel no necesita historial ni debe reservar mensajes).
  - Agrupar por segundo y aparato antes de enviar al navegador.
  - Acceso solo en la red local, en `https://river.local`, con contraseña (hash Argon2 o bcrypt en `.env`), cookie de sesión segura y protección contra peticiones desde otras webs.
- **Prueba:** sin contraseña no se ve nada; con ella, los eventos de prueba aparecen en el directo.
- **Listo cuando:** **Primer hito:** abres el panel en tu PC y ves el tráfico real de tu casa.

### Bloque D · EVOLUTION aprende

#### Paso 10 · Historial
- **Archivos:** `evolution/almacen.py`, servicio `evolution` en Docker, `pruebas/prueba_almacen.py`.
- **Herramientas:** DuckDB + Parquet por día.
- **Qué hace:** consumidor duradero `evolution-almacen`; guarda eventos, decisiones y veredictos; borra lo de más de 90 días.
- **Listo cuando:** una consulta de 7 días tarda menos de 2 s en la Raspberry.

#### Paso 11 · Perfil de cada aparato
- **Archivos:** `evolution/perfiles.py`, `pruebas/prueba_perfiles.py`.
- **Herramientas:** librería `river` de Python (Half-Space Trees, ADWIN).
- **Qué hace:** por aparato: destinos habituales (dominio y ASN), horas de actividad, bytes de salida por hora, países. ADWIN detecta cambios duraderos. Solo se consolida como normal lo que lleva `HORAS_TRANQUILAS` sin alertas abiertas, o lo que el dueño confirmó.
- **Prueba:** un aparato simulado aprende su rutina; un cambio brusco se detecta; un atacante que sube poco a poco no consigue que su tráfico pase a "normal" mientras tenga alertas abiertas.
- **Listo cuando:** cada aparato muestra "perfil X de 14 días".

#### Paso 12 · Puntuación y detectores
- **Archivos:** `comun/calibracion.py`, `river/puntuacion.py`, `evolution/detectores.py`, `pruebas/prueba_puntuacion.py`.
- **Qué hace:** puntuación en dos fases.
  - **Fase rápida, en RIVER:** señales locales (reputación, JA4, dominio nuevo, Tor). Si llega a `UMBRAL_BLOQUEO`, publica la decisión al momento.
  - **Fase de perfil, en EVOLUTION, segundos después:** suma fuera de perfil, país nuevo y hora inusual, más los detectores con memoria adaptados de `v2/vigia.py` (escaneos, fuerza bruta, balizas). Si cambia la acción, publica una nueva `Decision`.
- **Prueba:** casos de ejemplo dan la puntuación exacta de la tabla de pesos.
- **Listo cuando:** cada conexión sale como pasa, dudoso o bloquear, con sus motivos.

#### Paso 13 · Reglas firmadas
- **Archivos:** `comun/firma.py`, `evolution/reglas.py`, `river/reglas_recibidas.py`, `pruebas/prueba_firma.py`.
- **Herramientas:** `cryptography` (ed25519).
- **Qué hace:** la clave privada solo existe en EVOLUTION (archivo con permisos 600); RIVER solo tiene la pública. Se firma el JSON canónico de la regla sin el campo `firma`. RIVER rechaza reglas sin firma, con firma mala, caducadas, repetidas o con más de 10 minutos.
- **Listo cuando:** una regla falsificada o reenviada se rechaza y queda registrada.

### Bloque E · RIVER actúa

#### Paso 14 · Ejecutor en modo observación
- **Archivos:** `river/ejecutor.py`, `river/vitales.txt`, `pruebas/prueba_ejecutor.py`.
- **Qué hace:** único punto que actúa. Comprueba lista cerrada de acciones, aparatos vitales (router, DNS, TPV, caja, más los de `vitales.txt`), tope por hora y caducidad. En modo observación solo anota "habría bloqueado X por Y". Las acciones pendientes se guardan en disco para deshacerlas a su hora aunque se reinicie.
- **Prueba:** nunca actúa sobre un vital; respeta el tope; todo caduca; en observación no toca nada.
- **Listo cuando:** dos semanas de "habría hecho" sin errores.

#### Paso 15 · Registro a prueba de manipulaciones
- **Archivos:** `river/registro.py`, `pruebas/prueba_registro.py`.
- **Qué hace:** una línea JSON por acción (campos inspirados en OCSF), cada una con el hash SHA-256 de la anterior. Herramienta `verificar` que detecta cualquier línea cambiada o borrada.
- **Listo cuando:** alterar una letra del registro se detecta.

#### Paso 16 · Avisos con botones
- **Archivos:** `river/avisos/telegram.py`, `evolution/veredictos.py`, `pruebas/prueba_avisos.py`.
- **Herramientas:** bot de Telegram (BotFather), consulta por "long polling" (sin abrir puertos).
- **Qué hace:** envía el aviso solo al chat del dueño (su identificador en `.env`). Botones "Era normal" y "No lo reconozco" que publican un `Veredicto`. Máximo `AVISOS_DIA` al día, salvo puntuación de 90 o más.
- **Listo cuando:** **Segundo hito:** arranca el piloto en casa, 2 semanas en modo observación.

#### Paso 17 · Activar el bloqueo
- **Qué hace:** pasar a modo activo cuando las 2 semanas de observación estén limpias. En Modo A: bloqueo de dominios por RPZ. Decidir con datos si se monta el Modo B o un router con API.
- **Prueba:** ataques de prueba controlados en tu propia red (escaneo de puertos con nmap desde un portátil, consulta a un dominio de prueba incluido en la RPZ).
- **Listo cuando:** se bloquea lo de prueba, todo caduca solo y hay cero cortes de red.

### Bloque F · Inteligencia

#### Paso 18 · Campeón y aspirante con tráfico real
- **Archivos:** `evolution/modelo.py` (adaptado de `v2/programa/evolution.py`), `pruebas/prueba_modelo.py`.
- **Herramientas:** LightGBM.
- **Qué hace:** entrena con las características de las conexiones del historial y las etiquetas de los veredictos. Usa CICIoT2023 como ejemplos de ataques a aparatos IoT. Ojo: sus columnas no son las de Zeek; hay que mapear las comunes y documentar las que no encajan. Reentreno semanal. El aspirante sustituye al campeón solo si cumple `ASPIRANTE_MEJORA_MIN` y `ASPIRANTE_FALSAS_MAX`.
- **Listo cuando:** las falsas alarmas bajan semana a semana.

#### Paso 19 · Agente de IA para lo dudoso
- **Archivos:** `evolution/agente/agente.py`, `herramientas.py`, `limites.py`, `pruebas/prueba_agente.py`.
- **Herramientas:** API de un modelo de IA con uso de herramientas (por ejemplo Claude). Clave en `.env`.
- **Herramientas del agente:** `reputacion(destino)`, `edad_dominio(dominio)`, `perfil(mac)`, `historial(mac, horas)`, `proponer_accion(tipo, valor, caduca_s)`.
- **Qué hace:** recibe solo metadatos del caso dudoso. Devuelve JSON con veredicto (amenaza, normal o incierto), acción propuesta y explicación en castellano de 400 caracteres como máximo. Su propuesta pasa por los límites y la firma de EVOLUTION, nunca directa al ejecutor.
- **Seguridad:** los nombres de dominio y de aparato los controla el atacante; se pasan entre marcas de "datos no fiables" para que el agente no los obedezca como instrucciones. Tope de llamadas al día; si la API falla, se avisa al dueño.
- **Listo cuando:** el 95 % de los avisos técnicos se resuelve sin molestar al dueño y el coste es inferior a 5 € al mes por red.

### Bloque G · Producto

#### Paso 20 · Panel completo
- **Qué hace:** añadir Mapa (Cytoscape.js y MapLibre), Incidentes y dudosos con botones de veredicto, Bloqueos activos con botón de desbloquear (que también es un veredicto) y la pantalla de EVOLUTION (campeón contra aspirante, falsas alarmas por día). Referencia visual: la maqueta "Panel RIVER · pantallas".
- **Listo cuando:** las 7 pantallas funcionan con datos reales.

#### Paso 21 · Informe semanal
- **Archivos:** `panel/informes.py`.
- **Qué hace:** cada lunes, un resumen en lenguaje llano por email o PDF: aparatos, bloqueos, incidentes y falsas alarmas.
- **Listo cuando:** llega solo cada lunes.

#### Paso 22 · Instalación y acceso
- **Archivos:** `despliegue/` (instalador completo, Caddy, guía de Tailscale), copia de seguridad de claves.
- **Listo cuando:** **Tercer hito:** la instalación en un local cuesta 60 minutos o menos, con permiso escrito y cartel RGPD (`docs/piloto/`).

### Bloque H · Escaparate

#### Paso 23 · Resultados y candidatura
- **Qué hace:** exportar las métricas del piloto desde el historial; vídeo de 2–3 minutos; repositorio público con licencia AGPL y sin ningún dato real; candidatura a SODERCAN EIBTs.
- **Listo cuando:** la candidatura está presentada.

---

## 7. Métricas del piloto (lo que hay que demostrar)

| Métrica | Objetivo |
|---|---|
| Avisos técnicos resueltos sin molestar al dueño | 95 % o más |
| Avisos al dueño | 3 por semana o menos |
| Falsas alarmas tras la observación | Bajando cada semana; menos de 1 por semana al final |
| Ataques de prueba detectados | Todos |
| Cortes de red causados por RIVER | 0 |
| Instalación en un local | 60 minutos o menos |
| Coste mensual por red | Menos de 5 € |

Si un objetivo no se cumple, se publica igual.

---

## 8. Lista de compra completa

| Qué | Para |
|---|---|
| Raspberry Pi 5 (8 GB), fuente oficial de 27 W, caja con ventilador | Paso 1 |
| SSD NVMe 256 GB + placa M.2 (o microSD High Endurance 64 GB) | Paso 1 |
| Cable Ethernet | Paso 1 |
| Switch gestionado con *port mirroring* (por ejemplo TP-Link TL-SG105E, Netgear GS305E) | Paso 5 |
| Adaptador USB 3 a Ethernet gigabit | Paso 5 |
