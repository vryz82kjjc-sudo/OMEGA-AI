# RIVER · paso 4 en un PC con Windows 11 (en lugar de la Raspberry)
#
# Uso: clic derecho en INSTALAR_RIVER.cmd -> "Ejecutar como administrador".
#      Para deshacerlo todo: DESINSTALAR_RIVER.cmd, también como administrador.
#
# Qué hace, comprobando cada paso (se para en el primer fallo y se puede volver a lanzar):
#   1. Comprueba Windows 11 22H2 o posterior, que el PC tiene red, y que el puerto 53 está libre.
#   2. Instala o actualiza WSL y Ubuntu 24.04.
#   3. Activa en WSL la red "mirrored" (Linux comparte la IP del PC) y systemd.
#   4. Instala Unbound en Ubuntu y aplica la configuración de RIVER con la IP del PC.
#   5. Abre el puerto 53 en el cortafuegos de Hyper-V SOLO para la red de casa.
#   6. Mantiene WSL siempre en marcha (tarea programada) y quita el reposo del PC.
#   7. Ejecuta las pruebas de RIVER y dice qué IP poner en el router.
#
# Todo queda anotado en C:\RIVER\instalacion.log. Si algo falla, ese archivo dice qué y por qué.
# NO cambia el router: eso lo haces tú al final, con la IP que te indica.

param([switch]$Desinstalar)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 3
$env:WSL_UTF8 = "1"                     # que wsl.exe escriba en UTF-8 y no en UTF-16

$Distro = "Ubuntu-24.04"
$Tarea = "RIVER - mantener WSL en marcha"
$ReglaUdp = "RIVER-DNS-UDP"
$ReglaTcp = "RIVER-DNS-TCP"
$WslCreador = "{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}"   # identificador fijo de WSL en el cortafuegos de Hyper-V
$Raiz = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path   # carpeta river_v3
$Registro = "C:\RIVER\instalacion.log"

New-Item -ItemType Directory -Force -Path (Split-Path $Registro) | Out-Null
Start-Transcript -Path $Registro -Append | Out-Null

function Ok($texto)    { Write-Host "OK     $texto" -ForegroundColor Green }
function Aviso($texto) { Write-Host "AVISO  $texto" -ForegroundColor Yellow }
function Paso($texto)  { Write-Host "`n== $texto" -ForegroundColor Cyan }
function Fallo($texto) {
    Write-Host "FALLO  $texto" -ForegroundColor Red
    Write-Host "`nNada se ha dejado a medias que impida volver a lanzar el instalador." -ForegroundColor Red
    Write-Host "Registro completo: $Registro" -ForegroundColor Red
    Stop-Transcript | Out-Null
    Read-Host "Pulsa Intro para cerrar"
    exit 1
}

# Ejecuta una orden dentro de Ubuntu como root. Devuelve la salida; si falla, para el instalador.
# En Windows PowerShell 5.1, con ErrorActionPreference=Stop, cualquier línea que un programa externo
# escriba por stderr detiene el script. Por eso stderr se une a stdout dentro de Linux y aquí se relaja.
function EnLinux([string]$orden, [switch]$PuedeFallar) {
    $ErrorActionPreference = "Continue"
    $salida = & wsl.exe -d $Distro -u root -- bash -c "{ $orden ; } 2>&1"
    $codigo = $LASTEXITCODE
    $texto = ($salida | Out-String).Trim()
    if ($codigo -ne 0 -and -not $PuedeFallar) { Fallo "En Ubuntu falló: $orden`n$texto" }
    return $texto
}

function Distros() {
    $ErrorActionPreference = "Continue"
    return @((& wsl.exe --list --quiet 2>$null) | ForEach-Object { ($_ -replace "`0", "").Trim() } | Where-Object { $_ })
}

# Escribe clave=valor en una sección de un archivo INI (como .wslconfig) sin tocar lo demás.
function PonerIni([string]$ruta, [string]$seccion, [string]$clave, [string]$valor) {
    $lineas = @()
    if (Test-Path $ruta) {
        $lineas = @(Get-Content $ruta -Encoding UTF8)
        if (($lineas -join "") -match "[^\x00-\x7F]") { Fallo "$ruta tiene caracteres no ASCII: añade a mano [$seccion] $clave=$valor y vuelve a lanzar." }
    }
    $resultado = New-Object System.Collections.Generic.List[string]
    $enSeccion = $false; $hecho = $false; $vistaSeccion = $false
    foreach ($l in $lineas) {
        if ($l -match '^\s*\[(.+)\]\s*$') {
            if ($enSeccion -and -not $hecho) { $resultado.Add("$clave=$valor"); $hecho = $true }
            $enSeccion = ($Matches[1] -eq $seccion)
            if ($enSeccion) { $vistaSeccion = $true }
            $resultado.Add($l); continue
        }
        if ($enSeccion -and $l -match "^\s*$([regex]::Escape($clave))\s*=") {
            if (-not $hecho) { $resultado.Add("$clave=$valor"); $hecho = $true }
            continue
        }
        $resultado.Add($l)
    }
    if (-not $hecho) {
        if (-not $vistaSeccion) { $resultado.Add("[$seccion]") }
        elseif (-not $enSeccion) { $resultado.Add("[$seccion]") }
        $resultado.Add("$clave=$valor")
    }
    Set-Content -Path $ruta -Value $resultado -Encoding ASCII
}

# ---------------------------------------------------------------------------------------------
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Fallo "Hay que ejecutarlo como administrador (clic derecho -> Ejecutar como administrador)."
}

if ($Desinstalar) {
    Paso "Deshaciendo RIVER en este PC"
    if (Get-ScheduledTask -TaskName $Tarea -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $Tarea -Confirm:$false; Ok "Tarea programada quitada"
    }
    foreach ($r in $ReglaUdp, $ReglaTcp) {
        if ((Get-Command Get-NetFirewallHyperVRule -ErrorAction SilentlyContinue) -and (Get-NetFirewallHyperVRule -Name $r -ErrorAction SilentlyContinue)) {
            Remove-NetFirewallHyperVRule -Name $r; Ok "Regla de Hyper-V $r quitada"
        }
        if (Get-NetFirewallRule -Name $r -ErrorAction SilentlyContinue) { Remove-NetFirewallRule -Name $r; Ok "Regla de Windows $r quitada" }
    }
    if ((Distros) -contains $Distro) {
        EnLinux "rm -f /etc/unbound/unbound.conf.d/river.conf /etc/logrotate.d/river-dns; systemctl restart unbound || true" | Out-Null
        Ok "Configuración de RIVER quitada de Unbound"
    }
    $copia = "$env:USERPROFILE\.wslconfig.antes-de-river"
    if (Test-Path $copia) { Copy-Item $copia "$env:USERPROFILE\.wslconfig" -Force; Ok ".wslconfig restaurado" }
    Aviso "Vuelve a poner en el router el DNS que tenía antes. El reposo del PC no se ha tocado."
    Stop-Transcript | Out-Null
    Read-Host "Pulsa Intro para cerrar"; exit 0
}

# ---------------------------------------------------------------------------------------------
Paso "1. Comprobaciones previas"
$build = [Environment]::OSVersion.Version.Build
if ($build -lt 22621) { Fallo "Windows build $build: la red 'mirrored' de WSL necesita Windows 11 22H2 (build 22621) o posterior." }
Ok "Windows build $build"

if (-not (Test-Path (Join-Path $Raiz "river\dns\configurar.py"))) { Fallo "No encuentro river_v3 en $Raiz" }
Ok "Proyecto en $Raiz"

$red = Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq "Up" } | Select-Object -First 1
if (-not $red) { Fallo "No encuentro una conexión de red con puerta de enlace." }
$candidatas = @($red.IPv4Address | Where-Object { $_.IPAddress -notlike "169.254.*" })
if ($candidatas.Count -eq 0) { Fallo "La conexión $($red.InterfaceAlias) no tiene IPv4." }
$ipPc = $candidatas[0]
$ip = $ipPc.IPAddress; $prefijo = $ipPc.PrefixLength; $router = $red.IPv4DefaultGateway.NextHop
Ok "Red: $($red.InterfaceAlias) · IP del PC $ip/$prefijo · router $router"
if ($red.NetAdapter.InterfaceDescription -match "Wi-?Fi|Wireless|802\.11") {
    Aviso "El PC está por wifi. Funciona, pero por cable es más fiable para el DNS de toda la casa."
}
$dhcp = (Get-NetIPInterface -InterfaceIndex $red.InterfaceIndex -AddressFamily IPv4).Dhcp
if ($dhcp -eq "Enabled") { Aviso "La IP $ip la da el router por DHCP: resérvala en el router para que no cambie (te lo recuerdo al final)." }
$sufijo = (Get-DnsClient -InterfaceIndex $red.InterfaceIndex).ConnectionSpecificSuffix

$ocupado = @(Get-NetUDPEndpoint -LocalPort 53 -ErrorAction SilentlyContinue) + @(Get-NetTCPConnection -LocalPort 53 -State Listen -ErrorAction SilentlyContinue)
$ocupado = @($ocupado | Where-Object { $_ })
if ($ocupado.Count -gt 0) {
    $quien = ($ocupado | ForEach-Object { "$($_.LocalAddress) por " + (Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName } | Sort-Object -Unique) -join ", "
    $propio = (Distros) -contains $Distro -and (EnLinux "systemctl is-active unbound" -PuedeFallar) -eq "active"
    if (-not $propio) { Fallo "El puerto 53 ya lo usa otro programa de Windows ($quien). Suele ser 'Conexión compartida a Internet' o Docker Desktop." }
    Ok "El puerto 53 lo usa ya el Unbound de RIVER (instalación anterior)"
} else { Ok "Puerto 53 libre" }

# ---------------------------------------------------------------------------------------------
Paso "2. WSL y Ubuntu"
function Nativo([scriptblock]$bloque) { $ErrorActionPreference = "Continue"; & $bloque }
Nativo { & wsl.exe --status *> $null }
if ($LASTEXITCODE -ne 0) {
    & wsl.exe --install --no-distribution
    Aviso "WSL se acaba de instalar. REINICIA el PC y vuelve a ejecutar INSTALAR_RIVER.cmd."
    Stop-Transcript | Out-Null; Read-Host "Pulsa Intro para cerrar"; exit 0
}
& wsl.exe --update | Out-Null
$version = ((Nativo { & wsl.exe --version 2>$null }) | Select-Object -First 1) -replace "`0", ""
if ($version -match "(\d+)\.(\d+)\.(\d+)") {
    if ([int]$Matches[1] -lt 2) { Fallo "WSL $($Matches[0]) es demasiado antiguo para la red 'mirrored' (hace falta 2.0 o posterior)." }
    Ok "WSL $($Matches[0])"
} else { Aviso "No puedo leer la versión de WSL ('$version'); sigo." }

if ((Distros) -notcontains $Distro) {
    & wsl.exe --install -d $Distro --no-launch
    if ($LASTEXITCODE -ne 0) { Fallo "No se pudo instalar $Distro." }
    # Según la versión de WSL, --no-launch instala sin registrar: se registra sin preguntas, como root
    if ((Distros) -notcontains $Distro -and (Get-Command ubuntu2404.exe -ErrorAction SilentlyContinue)) {
        & ubuntu2404.exe install --root
    }
}
$prueba = EnLinux "echo hola" -PuedeFallar
if ($prueba -ne "hola") {
    Fallo "Ubuntu está instalado pero no arranca sin preguntar. Abre 'Ubuntu 24.04' una vez desde el menú Inicio, crea usuario y contraseña, ciérralo y vuelve a ejecutar el instalador. ($prueba)"
}
Ok "$Distro responde"

# ---------------------------------------------------------------------------------------------
Paso "3. Red 'mirrored' y systemd"
$wslconfig = "$env:USERPROFILE\.wslconfig"
if ((Test-Path $wslconfig) -and -not (Test-Path "$wslconfig.antes-de-river")) { Copy-Item $wslconfig "$wslconfig.antes-de-river" }
PonerIni $wslconfig "wsl2" "networkingMode" "mirrored"
# Sin esto, Windows no llega a un servicio de WSL por su propia IP de red: el propio PC, que
# recibirá su IP como DNS desde el router, se quedaría sin DNS.
PonerIni $wslconfig "experimental" "hostAddressLoopback" "true"
EnLinux "touch /etc/wsl.conf; grep -q '^systemd=true' /etc/wsl.conf || printf '\n[boot]\nsystemd=true\n' >> /etc/wsl.conf" | Out-Null
& wsl.exe --shutdown
Start-Sleep -Seconds 8
$pid1 = EnLinux "ps -p 1 -o comm="
if ($pid1 -ne "systemd") { Fallo "systemd no arrancó en Ubuntu (proceso 1 = '$pid1')." }
Ok "systemd en marcha"
$ipsLinux = EnLinux "ip -4 -o addr show | awk '{print `$4}'"
if ($ipsLinux -notmatch [regex]::Escape("$ip/")) { Fallo "La red 'mirrored' no está activa: Ubuntu no ve la IP $ip del PC. IPs vistas: $ipsLinux" }
Ok "Ubuntu comparte la IP $ip del PC"

# ---------------------------------------------------------------------------------------------
Paso "4. Unbound con la configuración de RIVER"
EnLinux "export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq unbound python3 iproute2 iputils-ping dnsutils logrotate >/dev/null" | Out-Null
Ok "Unbound instalado"
EnLinux "systemctl enable unbound >/dev/null 2>&1; systemctl restart unbound; test -s /var/lib/unbound/root.key" | Out-Null
Ok "Clave de DNSSEC creada"
$raizLinux = EnLinux "wslpath -a '$Raiz'"
# Sin comillas dobles dentro: PowerShell 5.1 las rompe al pasarlas a programas externos.
$redCidr = EnLinux "python3 -c 'import ipaddress,sys; print(ipaddress.ip_interface(sys.argv[1]).network)' $ip/$prefijo"
$extra = ""
if ($sufijo -and $sufijo -match '^[A-Za-z0-9.-]+$') { $extra = " --zona-local $sufijo --router $router" }
$salida = EnLinux "cd '$raizLinux' && python3 -m river.dns.configurar --ip $ip --red $redCidr$extra" -PuedeFallar
Write-Host $salida
if ($salida -notmatch "Escrito ") { Fallo "configurar.py no aplicó la configuración." }
EnLinux "cp '$raizLinux/river/dns/logrotate.conf' /etc/logrotate.d/river-dns && systemctl restart unbound && systemctl is-active unbound" | Out-Null
Ok "Unbound en marcha con RIVER: escucha en $ip, responde a $redCidr"

$r = Resolve-DnsName -Name example.com -Server $ip -DnsOnly -Type A -ErrorAction SilentlyContinue
if (-not $r) { Fallo "Windows no consigue resolver example.com preguntando a $ip. Si Ubuntu sí lo consigue (dig @$ip example.com), falta hostAddressLoopback=true en $wslconfig." }
Ok "Windows resuelve example.com preguntando a RIVER ($ip)"

# ---------------------------------------------------------------------------------------------
Paso "5. Cortafuegos: puerto 53 solo para la red de casa"
$hayHyperV = [bool](Get-Command New-NetFirewallHyperVRule -ErrorAction SilentlyContinue)
foreach ($par in @(@($ReglaUdp, "UDP"), @($ReglaTcp, "TCP"))) {
    try {
        if ($hayHyperV) {
            if (-not (Get-NetFirewallHyperVRule -Name $par[0] -ErrorAction SilentlyContinue)) {
                New-NetFirewallHyperVRule -Name $par[0] -DisplayName "RIVER DNS ($($par[1]) 53, red local)" -Direction Inbound `
                    -VMCreatorId $WslCreador -Protocol $par[1] -LocalPorts 53 -RemoteAddresses $redCidr -Action Allow | Out-Null
            }
            Ok "Regla de Hyper-V $($par[0]) (desde $redCidr)"
        } else {
            if (-not (Get-NetFirewallRule -Name $par[0] -ErrorAction SilentlyContinue)) {
                New-NetFirewallRule -Name $par[0] -DisplayName "RIVER DNS ($($par[1]) 53, red local)" -Direction Inbound `
                    -Protocol $par[1] -LocalPort 53 -RemoteAddress $redCidr -Action Allow -Profile Any | Out-Null
            }
            Ok "Regla de Windows $($par[0]) (desde $redCidr; este Windows no tiene cortafuegos de Hyper-V)"
        }
    } catch { Fallo "No pude crear la regla del cortafuegos $($par[0]): $($_.Exception.Message)" }
}

# ---------------------------------------------------------------------------------------------
Paso "6. Siempre en marcha"
$accion = New-ScheduledTaskAction -Execute "wsl.exe" -Argument "-d $Distro -u root --exec /bin/sleep infinity"
$disparos = @((New-ScheduledTaskTrigger -AtStartup), (New-ScheduledTaskTrigger -AtLogOn))
$quien = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U -RunLevel Highest
$ajustes = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
Register-ScheduledTask -TaskName $Tarea -Action $accion -Trigger $disparos -Principal $quien -Settings $ajustes -Force | Out-Null
Start-ScheduledTask -TaskName $Tarea
Start-Sleep -Seconds 5
if ((Get-ScheduledTask -TaskName $Tarea).State -ne "Running") {
    Aviso "La tarea '$Tarea' no quedó en marcha. Ubuntu se apagará al cerrar todas sus ventanas; revisa el Programador de tareas."
} else { Ok "Tarea '$Tarea' en marcha (arranca con Windows, aunque nadie inicie sesión)" }
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
Ok "El PC no entrará en reposo ni hibernará enchufado"

# ---------------------------------------------------------------------------------------------
Paso "7. Pruebas de RIVER"
$prueba = EnLinux "cd '$raizLinux' && python3 pruebas/prueba_dns.py --internet" -PuedeFallar
Write-Host $prueba
if ($prueba -notmatch "(\d+)/\1 comprobaciones correctas") { Fallo "La prueba del paso 4 no ha salido entera (arriba se ve qué falló)." }
Ok "Prueba del paso 4 completa"

Paso "Hecho. Lo que te toca en el router"
Write-Host @"
  1. Reserva la IP $ip para este PC (en la lista de aparatos: 'reservar IP' o 'IP fija').
  2. En DHCP / LAN -> Servidor DNS, pon:  $ip
  3. Si hay IPv6, que el router no anuncie su propio DNS por IPv6 (docs/PASO4_dns.md, punto 6).
  4. Reconecta los aparatos al wifi (o espera un día) y, en Ubuntu, ejecuta:
       cd $raizLinux && python3 -m river.dns.comprobar_casa --barrido
     y pásame la salida junto con $Registro.
"@
Stop-Transcript | Out-Null
Read-Host "Pulsa Intro para cerrar"
