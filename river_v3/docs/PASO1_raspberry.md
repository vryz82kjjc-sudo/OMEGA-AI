# Paso 1 · Montar la Raspberry

Objetivo: una Raspberry Pi 5 con sistema de 64 bits y Docker, que arranca el buzón de RIVER con un solo comando.

## Lista de compra

| Qué | Recomendado | Nota |
|---|---|---|
| Placa | Raspberry Pi 5 de **8 GB** | La de 4 GB vale para casa; 8 GB da margen a Zeek y al historial |
| Alimentación | Fuente oficial USB-C de 27 W | Con otra fuente se reinicia sola bajo carga |
| Caja y refrigeración | Caja con ventilador (Active Cooler) | Va a estar encendida 24 h |
| Almacenamiento | **SSD NVMe** de 256 GB con placa M.2 (HAT) | Mejor que tarjeta: Zeek escribe mucho y las tarjetas se gastan. Mínimo aceptable: microSD "High Endurance" de 64 GB |
| Cable | Ethernet Cat 6, 1–2 m | La Raspberry va por cable al router, nunca por wifi |
| Para el paso 5 | Switch gestionado de 5 puertos **con "port mirroring"** (por ejemplo TP-Link TL-SG105E o Netgear GS305E) | Cómpralo ya para no parar después. Comprueba en la ficha que diga *port mirroring* |
| Para el paso 5 | Adaptador USB 3 a Ethernet gigabit | La Pi 5 tiene un solo puerto de red: este recibe la copia del espejo |

Coste aproximado: 130–150 € con la placa de 8 GB y SSD, unos 100 € con 4 GB y tarjeta, más el switch (30–40 €) y el adaptador USB. Compruébalo en la tienda: los precios cambian.

## Instalación (unos 30 minutos)

1. En tu PC, instala **Raspberry Pi Imager** (raspberrypi.com/software).
2. Elige *Raspberry Pi 5* → *Raspberry Pi OS Lite (64-bit)* → tu SSD o tarjeta.
3. En la rueda de ajustes antes de grabar:
   - Nombre del equipo: `river`
   - Usuario y una contraseña larga (apúntala)
   - Activa **SSH** con contraseña
   - No configures wifi: irá por cable
4. Graba, ponlo en la Raspberry, conéctala al router por cable y enciéndela. Espera 2 minutos.
5. Desde tu PC (PowerShell en Windows):
   ```
   ssh tu_usuario@river.local
   ```
6. Ya dentro de la Raspberry:
   ```
   sudo apt update && sudo apt full-upgrade -y
   curl -fsSL https://get.docker.com | sh
   sudo usermod -aG docker $USER
   exit
   ```
7. Vuelve a entrar con `ssh tu_usuario@river.local` y copia el proyecto (desde tu PC, en otra ventana):
   ```
   scp -r river_v3 tu_usuario@river.local:~/
   ```
8. En la Raspberry:
   ```
   cd ~/river_v3
   ./instalar.sh
   docker compose --profile demo up --build
   ```

## Listo cuando

Ves líneas `RIVER publica …` y `EVOLUTION recibe …` en la pantalla. Ctrl+C para parar la prueba; el buzón sigue funcionando en segundo plano y arranca solo si se reinicia la Raspberry.

**Todavía no toques el router.** Cambiar el DNS de la red es el paso 4, y se hace con respaldo para que internet no se corte si la Raspberry falla.

Si algo falla, copia el mensaje de error tal cual y me lo pasas.
