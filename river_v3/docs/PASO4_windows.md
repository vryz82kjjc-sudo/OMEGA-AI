# Paso 4 en un PC con Windows 11 (en lugar de la Raspberry)

El PC hace de DNS de la casa: Unbound corre en Ubuntu dentro de WSL2, en modo de red *mirrored*
(Linux comparte la IP del PC), con la misma configuración de RIVER que la Raspberry.

**Estado: escrito y revisado, NO ejecutado.** El instalador no se ha podido probar en Windows (el
PC de pruebas era Linux y no tenía PowerShell). Lo que sí se ha comprobado es que las órdenes que
manda a Ubuntu funcionan en Ubuntu 24.04 y que, relanzado, no duplica nada. La primera ejecución en tu PC es la prueba de verdad:
si algo falla, se para con un mensaje claro y deja todo en `C:\RIVER\instalacion.log`.

## Instalar
1. Descarga la rama `claude/new-session-8da1kw` del repositorio (botón *Code → Download ZIP*) y descomprímela.
2. Entra en `river_v3\despliegue\windows`, clic derecho en `INSTALAR_RIVER.cmd` → **Ejecutar como administrador**.
3. Si te dice que reinicies (la primera vez que instala WSL), reinicia y vuelve a ejecutarlo.
   Si te pide abrir Ubuntu una vez para crear usuario, hazlo y vuelve a ejecutarlo.
4. Al final te dice la IP que debes **reservar** en el router y poner como **DNS** en su DHCP.

## Qué cambia en tu PC (y cómo se deshace)
| Cambio | Deshacer |
|---|---|
| WSL + Ubuntu 24.04 con Unbound | `DESINSTALAR_RIVER.cmd` quita la configuración de RIVER; Ubuntu se borra con `wsl --unregister Ubuntu-24.04` |
| `%USERPROFILE%\.wslconfig`: `networkingMode=mirrored`, `hostAddressLoopback=true` | El desinstalador restaura la copia `.wslconfig.antes-de-river` |
| Cortafuegos: entrada UDP/TCP 53 **solo desde la red de casa** | El desinstalador las quita |
| Tarea programada «RIVER - mantener WSL en marcha» (al arrancar Windows) | El desinstalador la quita |
| El PC no entra en reposo ni hiberna enchufado | `powercfg /change standby-timeout-ac 30` (minutos) |

## Riesgos que conviene saber
- Si el PC se apaga o se reinicia por una actualización, la casa se queda sin DNS hasta que vuelva
  (unos minutos). Para el piloto de 2 semanas puedes dejar un DNS secundario en el router
  (ver `PASO4_dns.md`, punto 6, con su inconveniente).
- La tarea programada usa el inicio de sesión "S4U" (sin guardar tu contraseña). Si Windows no
  deja a WSL arrancar así, el instalador lo avisa: entonces WSL solo estará en marcha mientras tengas la sesión iniciada.
- Las pruebas de RIVER usan direcciones `127.0.0.2` y `127.0.0.3`. Con la red *mirrored* podrían
  comportarse distinto que en Linux; si alguna de esas comprobaciones falla, pásame el registro.

## Después
Igual que con la Raspberry (`PASO4_dns.md`, punto 7). En Ubuntu (`wsl -d Ubuntu-24.04`):
```
cd /mnt/c/ruta/a/river_v3
python3 -m river.dns.comprobar_casa --barrido
```
En WSL no hay NetworkManager, así que «qué DNS reparte el router» saldrá SIN COMPROBAR: míralo
en el router, o en Windows con `ipconfig /all` (línea *Servidores DNS*).
