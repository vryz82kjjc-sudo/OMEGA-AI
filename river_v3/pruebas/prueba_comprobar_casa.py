"""Prueba de river/dns/comprobar_casa.py: la lógica que decide si la casa pregunta a RIVER.

Uso: python3 pruebas/prueba_comprobar_casa.py      (sin red ni privilegios)

Origen de los datos de ejemplo:
  - `ip neigh` e `ip route`: salida real de iproute2 en Ubuntu 24.04 (con el espacio final).
  - `nmcli -t`: formato terso documentado de NetworkManager; NO se ha podido ejecutar aquí
    (no hay NetworkManager en el PC de pruebas). En la Raspberry, si el formato difiere,
    la comprobación saldrá SIN COMPROBAR o FALLO, nunca un OK falso.
"""
import ipaddress
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from river.dns import comprobar_casa as cc  # noqa: E402
from river.dns import configurar  # noqa: E402

resultados = []


def check(nombre, ok, detalle=""):
    resultados.append(bool(ok))
    print(f"{'OK ' if ok else 'FALLO'} {nombre}{' · ' + detalle if detalle else ''}", flush=True)


# Configuración: lee lo que escribió configurar.py (la de verdad, no un texto inventado)
texto = configurar.generar(["192.168.1.2", "fd00::2"], ["192.168.1.0/24", "fd00::/64"],
                           zona_local="fritz.box", router="192.168.1.1")
ips, redes = cc.leer_config(texto)
check("Lee las IP de RIVER de su configuración (sin 127.0.0.1)",
      ips == [ipaddress.ip_address("192.168.1.2"), ipaddress.ip_address("fd00::2")], str(ips))
check("Lee las redes permitidas (sin loopback)",
      redes == [ipaddress.ip_network("192.168.1.0/24"), ipaddress.ip_network("fd00::/64")], str(redes))

NEIGH = ("192.168.1.1 dev eth0 lladdr 02:fc:00:00:00:05 REACHABLE \n"
         "192.168.1.20 dev eth0 lladdr aa:bb:cc:00:00:20 STALE \n"
         "192.168.1.30 dev eth0 lladdr AA:BB:CC:00:00:30 DELAY \n"
         "192.168.1.40 dev eth0  FAILED \n"
         "192.168.1.41 dev eth0  INCOMPLETE \n"
         "fe80::a8bb:ccff:fe00:20 dev eth0 lladdr aa:bb:cc:00:00:20 router STALE \n"
         "fd00::30 dev eth0 lladdr aa:bb:cc:00:00:30 REACHABLE \n"
         "basura total\n")
v = cc.leer_vecinos(NEIGH)
check("Lee la tabla de vecinos real y descarta FAILED, INCOMPLETE y basura",
      set(v) == {"192.168.1.1", "192.168.1.20", "192.168.1.30", "fe80::a8bb:ccff:fe00:20", "fd00::30"}
      and v["192.168.1.30"] == "aa:bb:cc:00:00:30", str(sorted(v)))

# Aparato .20 preguntó por IPv4; el .30 solo tiene IPv6 en el registro; el router no cuenta
faltan = cc.aparatos_sin_dns(v, clientes={"192.168.1.20", "fd00::30"}, excluir={"192.168.1.1", "192.168.1.2"})
check("Un aparato que pregunta por IPv6 cuenta como que pregunta (se agrupa por MAC)", faltan == {}, str(faltan))
faltan = cc.aparatos_sin_dns(v, clientes={"192.168.1.20"}, excluir={"192.168.1.1"})
check("Detecta el aparato que la Raspberry ve pero que no pregunta a RIVER",
      faltan == {"aa:bb:cc:00:00:30": ["192.168.1.30", "fd00::30"]}, str(faltan))
check("El router no se cuenta como aparato que falta",
      "02:fc:00:00:00:05" not in cc.aparatos_sin_dns(v, set(), {"192.168.1.1"}))

NM = ("GENERAL.DEVICE:eth0\nDHCP4.OPTION[1]:broadcast_address = 192.168.1.255\n"
      "DHCP4.OPTION[7]:domain_name_servers = 192.168.1.2 9.9.9.9\n"
      "IP4.ADDRESS[1]:192.168.1.2/24\nIP4.DNS[1]:192.168.1.2\nIP4.DNS[2]:9.9.9.9\n"
      "IP6.DNS[1]:fd00::1\nIP6.DNS[2]:no-es-ip\n")
d = cc.leer_nmcli(NM)
check("Lee de nmcli el DNS que reparte el router por DHCP y el anunciado por IPv6",
      d == {"dhcp4": ["192.168.1.2", "9.9.9.9"], "ip4": ["192.168.1.2", "9.9.9.9"], "ip6": ["fd00::1"]}, str(d))

pi = [ipaddress.ip_address("192.168.1.2")]
casos = [(["192.168.1.2"], cc.OK), (["192.168.1.2", "9.9.9.9"], cc.AVISO), (["192.168.1.1"], cc.FALLO),
         ([], cc.SIN)]
check("DHCP: solo RIVER = OK; con secundario = AVISO; sin RIVER = FALLO; IP fija = SIN COMPROBAR",
      all(cc.veredicto_dhcp(dns, pi).estado == e for dns, e in casos),
      str([cc.veredicto_dhcp(dns, pi).estado for dns, _ in casos]))
check("IPv6: un DNS ajeno anunciado es FALLO; ninguno o el de RIVER es OK",
      cc.veredicto_ipv6(["fd00::1"], pi).estado == cc.FALLO
      and cc.veredicto_ipv6([], pi).estado == cc.OK
      and cc.veredicto_ipv6(["fd00::2"], [ipaddress.ip_address("fd00::2")]).estado == cc.OK)

# Falsos OK encontrados al ejecutar la herramienta en un PC sin Raspberry
from river.dns.cliente import Respuesta  # noqa: E402
r = cc.veredicto_aparatos({"192.168.1.1": "02:fc:00:00:00:05"}, set(), {"192.168.1.1"})
check("Sin más aparatos que el router: SIN COMPROBAR, nunca OK", r.estado == cc.SIN, r.estado)
check("Con aparatos vistos y todos preguntando: OK",
      cc.veredicto_aparatos(v, {"192.168.1.20", "fd00::30"}, {"192.168.1.1"}).estado == cc.OK)
check("Un NXDOMAIN de cualquiera no demuestra la señal de Firefox si no se probó que responde RIVER",
      cc.veredicto_senal_firefox(Respuesta(3), es_river=False).estado == cc.SIN
      and cc.veredicto_senal_firefox(Respuesta(3), es_river=True).estado == cc.OK
      and cc.veredicto_senal_firefox(Respuesta(0, ["1.2.3.4"]), es_river=True).estado == cc.FALLO)

check("El barrido se niega a recorrer una red de más de 1024 direcciones",
      cc.barrer([ipaddress.ip_network("10.20.0.0/16")]) == 0)

print(f"\n{sum(resultados)}/{len(resultados)} comprobaciones correctas")
sys.exit(0 if all(resultados) else 1)
