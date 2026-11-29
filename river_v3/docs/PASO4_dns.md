# Paso 4 · RIVER como DNS de la red

Objetivo: que todos los aparatos de casa pregunten los nombres (`google.com`, `netflix.com`...)
a la Raspberry. Así RIVER ve qué aparato habla con qué dominio y, más adelante (paso 17),
podrá bloquear dominios.

**Qué se ha probado y dónde.** `pruebas/prueba_dns.py` (36 comprobaciones) se ha ejecutado en un
PC Linux con Unbound 1.19.2. Para Unbound 1.17.1 (Raspberry Pi OS bookworm) y 1.22.0 (trixie) se
ha comprobado en su código fuente que existen todas las opciones de la plantilla y que el formato
del registro es el mismo; no se han ejecutado. El perfil de AppArmor con el permiso de RIVER pasa
`apparmor_parser`, pero no se ha podido ver aplicado. Solo en tu casa se puede probar la resolución
real en internet (`--internet`) y que todos los aparatos pregunten a la Raspberry (punto 7).

Tiempo: 30-45 minutos. Riesgo: si algo sale mal, se deshace en 2 minutos (punto 9).

---

## 1. Antes de empezar

1. **IP fija para la Raspberry.** En el router, en la lista de aparatos conectados, busca la
   Raspberry y elige *reservar IP* (o *IP estática* / *asignación fija*). Apunta esa IP.
   Si la IP cambia, el DNS de toda la casa deja de funcionar.
2. **Tu red.** En la Raspberry:
   ```
   ip -4 addr show eth0          # verás algo como: inet 192.168.1.2/24
   ip route | grep default       # verás: default via 192.168.1.1  ← la IP del router
   ```
   En este ejemplo: IP `192.168.1.2`, red `192.168.1.0/24`, router `192.168.1.1`.
3. **Nombre local del router** (opcional, pero recomendable). Muchos routers dan nombre a los
   aparatos de casa: `fritz.box`, `home`, `lan`, `localdomain`. Lo ves con:
   ```
   grep -E '^(search|domain)' /etc/resolv.conf
   ```
   Si no aparece nada, omite `--zona-local` y `--router` más abajo.
4. **Nadie más usa el puerto 53** en la Raspberry:
   ```
   sudo ss -lunp 'sport = :53'   # no debe salir nada
   ```

## 2. Instalar y configurar Unbound

```
sudo apt install unbound
cd ~/river_v3
sudo python3 -m river.dns.configurar --ip 192.168.1.2 --red 192.168.1.0/24 \
     --zona-local fritz.box --router 192.168.1.1
```

`configurar.py` comprueba que la IP y la red sean privadas y coherentes, escribe
`/etc/unbound/unbound.conf.d/river.conf`, crea la zona de bloqueos vacía en
`/etc/unbound/river/bloqueos.rpz` y la carpeta del registro, y valida todo con
`unbound-checkconf`. Si la validación falla, borra la configuración que acaba de escribir: nunca deja
un Unbound que no arranca.

Para ver lo que va a escribir sin tocar nada, añade `--solo-mostrar`.

Si dice `auto-trust-anchor-file: "/var/lib/unbound/root.key" does not exist`, Unbound aún no ha
arrancado nunca (es quien crea esa clave de DNSSEC): ejecuta `sudo systemctl restart unbound` y repite.

### Qué hace esta configuración
- **Solo escucha en la IP de la Raspberry** (y en `127.0.0.1`, para la propia Raspberry; no se
  alcanza desde la red) y **solo responde a la red de casa**. Unbound permite
  por defecto a toda la red `127.0.0.0/8`; se anula explícitamente (la prueba lo comprueba).
- **Resuelve por sí mismo** preguntando a los servidores raíz, con DNSSEC. Ningún DNS de terceros
  (operador, Google) ve el historial completo de la casa.
- **Protección contra *DNS rebinding*:** un dominio de internet no puede responder con una IP de
  casa (así se evita que una web ataque al router desde el navegador). Los nombres de
  `--zona-local` sí pueden, porque los resuelve el router.
- **Firefox:** responde "no existe" a `use-application-dns.net`. Es la señal estándar de Mozilla
  para que Firefox no use su propio DNS cifrado y siga preguntando a RIVER. No es un bloqueo.
- **Registro:** una línea por respuesta, con la IP del aparato, el dominio, el tipo y el resultado.
  `log-queries` se deja apagado porque la línea de respuesta ya incluye la consulta (se escribe
  la mitad en disco). Consecuencia: una consulta que Unbound no llega a responder no se registra.
  Tampoco se registran los paquetes con cabecera mal formada: Unbound los rechaza antes de
  escribir nada (medido; `daemon/worker.c`). Los verá Zeek en el paso 5.
- **Zona de bloqueos (RPZ), vacía.** La reescribe solo `river/ejecutor.py` (paso 14) mediante
  `river/dns/rpz.py`, y se recarga sin reiniciar. Bloquear `malo.com` bloquea también sus
  subdominios. `rpz.py` se niega a bloquear dominios de primer nivel como `com`.

## 3. AppArmor (solo si está activo)

```
sudo aa-status 2>/dev/null | grep unbound
```
Si aparece `/usr/sbin/unbound` en modo *enforce*, dale permiso para escribir su registro:
```
sudo cp river/dns/apparmor-unbound.local /etc/apparmor.d/local/usr.sbin.unbound
sudo apparmor_parser -r /etc/apparmor.d/usr.sbin.unbound
```
(No comprobado: el PC de pruebas no tenía AppArmor activo.)

## 4. Rotación del registro

```
sudo cp river/dns/logrotate.conf /etc/logrotate.d/river-dns
```
Rota cada día (o al llegar a 100 MB) y guarda 3 días. El registro dice qué aparato visitó qué
dominio: es un dato personal. Permisos `0640`, dueño `unbound`, grupo `adm`; nunca sale de la Raspberry.
Para leerlo sin `sudo`, añade tu usuario al grupo `adm`: `sudo usermod -aG adm $USER` (cierra sesión y vuelve a entrar).

## 5. Arrancar y comprobar en la propia Raspberry

```
sudo systemctl restart unbound
systemctl status unbound --no-pager          # debe decir: active (running)
python3 pruebas/prueba_dns.py --internet     # debe dar 38/38
dig @192.168.1.2 example.com +short          # una IP
dig @192.168.1.2 use-application-dns.net     # status: NXDOMAIN
```
Si no tienes `dig`: `sudo apt install dnsutils`.

## 6. Que los aparatos pregunten a la Raspberry

### Opción normal: cambiar el DNS que reparte el router
En la configuración del router, busca **DHCP** o **LAN** → **Servidor DNS** (a veces *DNS
primario*). Pon la IP de la Raspberry (`192.168.1.2`) y guarda.

- **DNS secundario.** Durante las 2 semanas de observación puedes dejar un secundario de respaldo
  (el propio router o `9.9.9.9`), por si la Raspberry falla. Ten en cuenta que muchos sistemas no
  usan el secundario solo cuando falla el primario: lo alternan o prueban los dos a la vez.
  Con secundario, parte de las consultas no pasa por RIVER: no se ve y, en el paso 17, no se
  bloquearía. **Antes del paso 17 hay que quitarlo.**
- **IPv6.** Si tu operador da IPv6, el router puede anunciar *su propio* DNS IPv6 (RDNSS o DHCPv6),
  y los aparatos lo usarán saltándose RIVER. Busca en el router *IPv6 → DNS* y pon la IPv6 de la
  Raspberry (`ip -6 addr show eth0`, la que empieza por `fd` o `2`) o desactiva el anuncio de DNS por IPv6.
  Si pones la IPv6 de la Raspberry, vuelve a ejecutar `configurar.py` añadiendo esa IPv6 con
  `--ip` y su red con `--red` (por ejemplo `--ip fd00::2 --red fd00::/64`).
- Para que los aparatos se enteren: desconéctalos y vuélvelos a conectar al wifi, o reinícialos.
  Los que no se toquen cambiarán solos al renovar la concesión (normalmente en menos de 24 h).

### Si el router no deja cambiar el DNS (pasa con algunos routers de operador)
Hay que apagar el DHCP del router y servirlo desde la Raspberry con `dnsmasq`.

**Aviso.** Con esto, si la Raspberry se apaga, los aparatos que se conecten de nuevo no
obtendrán dirección y no tendrán internet. Los ya conectados siguen funcionando hasta que caduque
su concesión (12 h con esta configuración). Esto rompe la promesa del Modo A ("si la
Raspberry falla, internet sigue"). Úsalo solo si no hay otra opción, y apunta cómo volver a
encender el DHCP del router.

```
sudo apt install dnsmasq      # puede avisar de que no arranca (el puerto 53 es de Unbound): normal hasta crear el archivo
sudo tee /etc/dnsmasq.d/river-dhcp.conf >/dev/null <<'FIN'
# Solo DHCP: el DNS lo da Unbound (port=0 apaga el DNS de dnsmasq)
port=0
interface=eth0
bind-interfaces
dhcp-authoritative
dhcp-range=192.168.1.100,192.168.1.200,255.255.255.0,12h
dhcp-option=option:router,192.168.1.1
dhcp-option=option:dns-server,192.168.1.2
dhcp-leasefile=/var/lib/misc/river-dhcp.leases
FIN
sudo dnsmasq --test --conf-file=/etc/dnsmasq.d/river-dhcp.conf   # debe decir: syntax check OK
```
Ajusta el rango para que no incluya la IP de la Raspberry ni otras IP fijas. Después, **en este
orden**: apaga el DHCP del router y, en la Raspberry, `sudo systemctl restart dnsmasq`.
Nunca dejes dos servidores DHCP encendidos en la misma red.

## 7. Listo cuando

Tras un día con el router ya cambiado:
```
python3 -m river.dns.comprobar_casa --barrido
```
Mide, sin cambiar nada, y da OK, AVISO, FALLO o SIN COMPROBAR (lo no medido nunca cuenta como OK):
- Unbound en marcha; resuelve internet por la IP de la Raspberry; DNSSEC valida (bit AD).
- La señal de Firefox, solo si antes se demostró que quien responde es RIVER.
- Qué DNS reparte **de verdad** el router por DHCP (lo que recibió la propia Raspberry) y si
  alguien anuncia otro DNS por IPv6. Necesita NetworkManager (Raspberry Pi OS lo trae); con IP
  fija en la Raspberry sale SIN COMPROBAR y hay que mirarlo en el router.
- Qué aparatos ve la Raspberry en la red (por MAC, juntando IPv4 e IPv6) que **no** han preguntado
  a RIVER en 24 h. `--barrido` hace ping a cada IP de tu red para descubrir los callados.
- Fallos de resolución por debajo del 5 %.

El paso 4 está listo cuando el veredicto es **CUMPLIDO en lo medible** (o REVISAR con avisos
entendidos, como un Chromecast con DNS propio) y además:
- [ ] Cada aparato de la lista de conectados del router ha aparecido en `python3 -m river.dns.lector_dns`.
- [ ] Un día de uso normal sin quejas: webs, apps, streaming, impresora (`impresora.fritz.box`, si la usas).

Para verlo en directo: `python3 -m river.dns.lector_dns --seguir --cada 10`.

**Aparatos que no aparecen.** Algunos aparatos ignoran el DNS del router y usan uno propio
(Chromecast y algunas teles usan `8.8.8.8`; las VPN y el iCloud Private Relay de Apple cifran el
suyo). No es un fallo de la configuración: esos aparatos se saltan RIVER. En el paso 5, Zeek verá
ese tráfico (puertos 53 y 853 hacia fuera), y en el paso 17 se decidirá qué hacer con ellos.

## 8. Limitación para el paso 7 (decisión pendiente)

El registro de Unbound **no incluye las IP de las respuestas**: dice "el aparato X preguntó por
`netflix.com`", pero no "`netflix.com` es la `52.x.x.x`". Para unir cada conexión con su dominio en el paso 7
hay dos caminos:
1. **El `dns.log` de Zeek (paso 5)**, que sí incluye las respuestas, siempre que el puerto espejo copie
   el tráfico entre los aparatos y la Raspberry. Sin dependencias nuevas.
2. **dnstap de Unbound** (el paquete de Debian lo trae compilado): Unbound envía cada respuesta
   completa a un socket. Necesita una librería de protobuf en Python (dependencia nueva, hay que aprobarla).

Se decide en el paso 5, cuando se vea qué copia el espejo.

## 9. Deshacer

1. En el router, vuelve a poner el DNS que tenía (o "automático"). Si encendiste `dnsmasq`:
   vuelve a encender el DHCP del router y haz `sudo systemctl disable --now dnsmasq`.
2. En la Raspberry:
   ```
   sudo rm /etc/unbound/unbound.conf.d/river.conf
   sudo systemctl restart unbound
   ```
