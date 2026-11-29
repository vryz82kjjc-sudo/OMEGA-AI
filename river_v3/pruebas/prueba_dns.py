"""Prueba del paso 4: Unbound como DNS de RIVER, la zona de bloqueos y el lector del registro.

Uso: python3 pruebas/prueba_dns.py              (necesita unbound: sudo apt install unbound)
     python3 pruebas/prueba_dns.py --internet   (además resuelve un dominio real; en la Raspberry)

Arranca dos Unbound propios en puertos libres y una carpeta temporal, sin tocar el DNS del
sistema: uno con la configuración real de RIVER (generada por river/dns/configurar.py) y otro
que hace de "internet" y de "router", con nombres de prueba. 127.0.0.1 hace de aparato de
casa; 127.0.0.2, de equipo de fuera de la red.
"""
import random
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from river.dns import configurar, lector_dns, rpz  # noqa: E402
from river.dns.cliente import NOERROR, NXDOMAIN, REFUSED, consultar  # noqa: E402

resultados = []
sin_comprobar = []


def check(nombre, ok, detalle=""):
    resultados.append(bool(ok))
    print(f"{'OK ' if ok else 'FALLO'} {nombre}{' · ' + detalle if detalle else ''}", flush=True)




def puerto_libre():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def arrancar(conf, puerto, registro_err):
    proc = subprocess.Popen(["unbound", "-d", "-c", str(conf)], stdout=registro_err, stderr=registro_err)
    for _ in range(100):
        if consultar("arranque.prueba", puerto, espera=0.2) is not None:
            return proc
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    proc.kill()
    raise RuntimeError(f"Unbound no arrancó con {conf}")


def comun(carpeta, nombre):
    return (f'    username: ""\n    chroot: ""\n    directory: "{carpeta}"\n'
            f'    pidfile: "{carpeta}/{nombre}.pid"\n    do-daemonize: no\n')


# ---------- 1. El generador de configuración rechaza lo que no debe ----------
def pruebas_configurar(carpeta):
    def rechaza(**kw):
        base = dict(ips=["192.168.1.2"], redes=["192.168.1.0/24"])
        base.update(kw)
        try:
            configurar.generar(**base)
        except configurar.ConfiguracionInvalida:
            return True
        return False

    check("Configurar: rechaza una IP pública", rechaza(ips=["8.8.8.8"], redes=["8.8.8.0/24"]))
    check("Configurar: rechaza una IP fuera de la red", rechaza(ips=["192.168.2.2"]))
    check("Configurar: rechaza una red demasiado amplia (10.0.0.0/8)", rechaza(ips=["10.0.0.2"], redes=["10.0.0.0/8"]))
    check("Configurar: rechaza texto que intenta colar directivas",
          rechaza(zona_local='x"\n    include: "/etc/shadow', router="192.168.1.1")
          and rechaza(redes=['192.168.1.0/24\naccess-control: 0.0.0.0/0 allow'])
          and rechaza(registro='/tmp/x"\n  include: /etc/shadow'))
    check("Configurar: rechaza un router fuera de la red", rechaza(zona_local="fritz.box", router="10.9.9.9"))

    # La configuración de producción (con zona local e inversa) la acepta Unbound
    prod = configurar.generar(["192.168.1.2"], ["192.168.1.0/24"], zona_local="fritz.box", router="192.168.1.1",
                              registro=f"{carpeta}/prod.log", rpz=f"{carpeta}/bloqueos.rpz")
    envoltorio = Path(carpeta, "prod-envoltorio.conf")
    Path(carpeta, "bloqueos.rpz").write_text(Path(configurar.ZONA_VACIA).read_text())
    Path(carpeta, "prod.conf").write_text(prod)
    envoltorio.write_text(f'server:\n{comun(carpeta, "prod")}include: "{carpeta}/prod.conf"\n')
    try:
        configurar.comprobar(envoltorio)
        check("Configurar: la configuración de producción pasa unbound-checkconf", True)
    except configurar.ConfiguracionInvalida as error:
        check("Configurar: la configuración de producción pasa unbound-checkconf", False, str(error))
    check("Configurar: reenvía la zona local y la inversa al router",
          'name: "fritz.box."' in prod and 'name: "1.168.192.in-addr.arpa."' in prod
          and "interface: 0.0.0.0" not in prod)


# ---------- 2. La zona de bloqueos ----------
def pruebas_rpz_formato():
    def rechaza(d):
        try:
            rpz.normalizar(d)
        except rpz.ZonaInvalida:
            return True
        return False
    check("RPZ: rechaza bloquear un dominio de primer nivel ('com')", rechaza("com"))
    check("RPZ: rechaza comodines, espacios, saltos de línea y la propia zona",
          all(rechaza(d) for d in ["*.malo.com", "a b.com", "malo.com\nx CNAME .", "x.bloqueos", "", 42]))
    check("RPZ: normaliza mayúsculas y punto final", rpz.normalizar("Malo.Example.") == "malo.example")


def main():
    if not shutil.which("unbound") or not shutil.which("unbound-control"):
        print("FALLO falta unbound: sudo apt install unbound")
        return 1
    internet = "--internet" in sys.argv
    carpeta = tempfile.mkdtemp(prefix="river_dns_")
    pruebas_configurar(carpeta)
    pruebas_rpz_formato()

    # "Internet" y "router" de mentira
    p_arriba, p_river = puerto_libre(), puerto_libre()
    Path(carpeta, "arriba.conf").write_text(
        f"server:\n{comun(carpeta, 'arriba')}    interface: 127.0.0.1\n    port: {p_arriba}\n"
        "    use-syslog: no\n    access-control: 127.0.0.0/8 allow\n"
        '    local-zone: "prueba." static\n'
        '    local-data: "arranque.prueba. A 192.0.2.1"\n'
        '    local-data: "real.prueba. A 192.0.2.10"\n'
        '    local-data: "malo.prueba. A 192.0.2.66"\n'
        '    local-data: "sub.malo.prueba. A 192.0.2.67"\n'
        '    local-data: "tras-rotar.prueba. A 192.0.2.11"\n'
        '    local-data: "rebind.prueba. A 192.168.1.1"\n'
        '    local-zone: "casa.lan." static\n'
        '    local-data: "impresora.casa.lan. A 192.168.1.50"\n')

    registro = Path(carpeta, "river-dns.log")
    zona = Path(carpeta, "bloqueos.rpz")
    zona.write_text((Path(configurar.ZONA_VACIA)).read_text())
    control = Path(carpeta, "control.sock")
    extra = (f"\nserver:\n{comun(carpeta, 'river')}    do-not-query-localhost: no\n\n"
             f'forward-zone:\n    name: "prueba."\n    forward-addr: 127.0.0.1@{p_arriba}\n\n'
             f"remote-control:\n    control-enable: yes\n    control-interface: {control}\n"
             "    control-use-cert: no\n")
    conf_river = Path(carpeta, "river.conf")
    conf_river.write_text(configurar.generar(["127.0.0.1"], ["127.0.0.1/32"], puerto=p_river,
                                             registro=registro, rpz=zona, zona_local="casa.lan",
                                             router="127.0.0.1", puerto_router=p_arriba, extra=extra))
    try:
        configurar.comprobar(conf_river)
        check("Unbound acepta la configuración generada", True)
    except configurar.ConfiguracionInvalida as error:
        check("Unbound acepta la configuración generada", False, str(error))
        return 1

    err = open(Path(carpeta, "arriba.err"), "wb")
    err_river = open(Path(carpeta, "river.err"), "wb")
    procesos = []
    try:
        procesos.append(arrancar(Path(carpeta, "arriba.conf"), p_arriba, err))
        try:
            river = arrancar(conf_river, p_river, err_river)
        except RuntimeError:
            err_river.flush()
            textos = [Path(carpeta, "river.err").read_text(errors="replace")]
            if registro.exists():                   # Unbound escribe sus errores en su registro
                textos.append(registro.read_text(errors="replace"))
            ultima = [l for t in textos for l in t.splitlines() if "error" in l][-1:]
            check("Unbound arranca con la configuración de RIVER", False, " ".join(ultima))
            return 1
        procesos.append(river)
        seguidor, memoria = lector_dns.Seguidor(registro), lector_dns.Memoria()

        r = consultar("real.prueba", p_river)
        check("Resuelve un dominio a través de RIVER", r == (NOERROR, ["192.0.2.10"]), str(r))
        r = consultar("malo.prueba", p_river)
        check("Con la zona vacía, nada se bloquea", r == (NOERROR, ["192.0.2.66"]), str(r))

        rpz.escribir(zona, {"malo.prueba"})
        rpz.recargar(conf_river)
        r1, r2 = consultar("malo.prueba", p_river), consultar("sub.malo.prueba", p_river)
        check("Un dominio metido en la zona devuelve NXDOMAIN, aunque estuviera en caché",
              r1 == (NXDOMAIN, []), str(r1))
        check("También bloquea sus subdominios", r2 == (NXDOMAIN, []), str(r2))
        check("La zona se recarga sin reiniciar Unbound", river.poll() is None)
        check("rpz.leer devuelve lo bloqueado", rpz.leer(zona) == {"malo.prueba"})
        rpz.escribir(zona, set())
        rpz.recargar(conf_river)
        r = consultar("malo.prueba", p_river)
        check("Al vaciar la zona, el dominio vuelve a resolverse", r == (NOERROR, ["192.0.2.66"]), str(r))

        r = consultar("real.prueba", p_river, origen="127.0.0.2")
        check("Un equipo de fuera de la red recibe REFUSED", r is not None and r[0] == REFUSED, str(r))
        r = consultar("real.prueba", p_river, destino="127.0.0.3", espera=1)
        check("No escucha en otras IP de la máquina", r is None, str(r))
        r = consultar("use-application-dns.net", p_river)
        check("Firefox recibe la señal para no saltarse RIVER con DoH", r == (NXDOMAIN, []), str(r))
        r = consultar("impresora.casa.lan", p_river)
        check("Los nombres de casa se resuelven a través del router", r == (NOERROR, ["192.168.1.50"]), str(r))
        r = consultar("rebind.prueba", p_river)
        check("Un dominio de fuera no puede responder con una IP de casa (rebinding)",
              r is not None and "192.168.1.1" not in r[1], str(r))

        # Consulta mal formada (cabecera sin pregunta): Unbound responde FORMERR y lo registra
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
            sk.settimeout(2)
            sk.sendto(struct.pack(">HHHHHH", 99, 0x0100, 0, 0, 0, 0) + b"\x00\x00\x01\x00\x01", ("127.0.0.1", p_river))
            try:
                rc = sk.recv(512)[3] & 15
            except socket.timeout:
                rc = None
        check("Una consulta mal formada recibe FORMERR", rc == 1, f"rcode={rc}")

        if internet:
            r = consultar("example.com", p_river, espera=5, pedir_dnssec=True)
            check("Internet: resuelve example.com de verdad", r is not None and r[0] == NOERROR and r[1], str(r))
            check("Internet: la respuesta viene validada por DNSSEC (bit AD)", r is not None and r.validada, str(r))
        else:
            sin_comprobar.append("resolución real en internet (usa --internet en la Raspberry)")

        # ---------- 3. Registro y lector ----------
        time.sleep(0.3)
        lineas = seguidor.leer()
        for l in lineas:
            memoria.anotar(l)
        casa = memoria.dominios_de("127.0.0.1")
        check("El registro muestra la IP del aparato y el dominio",
              "real.prueba" in casa and casa["real.prueba"].veces == 1, f"{len(lineas)} líneas")
        check("El lector marca el dominio bloqueado",
              casa.get("malo.prueba") is not None and casa["malo.prueba"].bloqueado == 1
              and casa["malo.prueba"].veces == 3 and casa.get("sub.malo.prueba", lector_dns.Dato()).bloqueado == 1)
        fuera = memoria.aparatos.get("127.0.0.2")
        check("El intento desde fuera de la red queda registrado como REFUSED",
              fuera is not None and fuera.respuestas.get("REFUSED") == 1,
              str(dict(fuera.respuestas)) if fuera else "no aparece")
        # Limitación medida: Unbound rechaza la cabecera mal formada antes de registrar nada
        # (daemon/worker.c, worker_check_request). Si una versión futura la registra, esto avisa.
        check("Limitación medida: una consulta mal formada no aparece en el registro",
              all("FORMERR" not in l for l in lineas), "la verá Zeek en el paso 5")
        check("El lector entiende todas las líneas reales de Unbound", memoria.lineas_raras == 0,
              f"{memoria.lineas_raras} no reconocidas {list(memoria.muestras_raras)}")

        # Rotación: logrotate mueve el archivo y pide a Unbound que abra uno nuevo
        consultar("real.prueba", p_river)
        registro.rename(registro.with_suffix(".log.1"))
        consultar("real.prueba", p_river)           # aún va al archivo viejo
        subprocess.run(["unbound-control", "-c", str(conf_river), "log_reopen"], check=True,
                       capture_output=True, timeout=10)
        consultar("tras-rotar.prueba", p_river)     # ya va al archivo nuevo
        time.sleep(0.3)
        for l in seguidor.leer():
            memoria.anotar(l)
        casa = memoria.dominios_de("127.0.0.1")
        check("Tras rotar el registro no se pierde ni se repite ninguna consulta",
              casa["real.prueba"].veces == 3 and casa.get("tras-rotar.prueba", lector_dns.Dato()).veces == 1,
              f"real.prueba={casa['real.prueba'].veces} tras-rotar={getattr(casa.get('tras-rotar.prueba'), 'veces', 0)}")
    finally:
        for p in procesos:
            p.terminate()
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
        err.close()
        err_river.close()

    # ---------- 4. El lector ante datos hostiles ----------
    m = lector_dns.Memoria()
    hostiles = ["basura", "", "[1795964483] unbound[1:0] info: 999.1.1.1 x.com. A IN NOERROR 0.1 0 45",
                "[1795964483] unbound[1:0] info: 10.0.0.5 x.com. A IN NOERROR 0.1 0 45 extra",
                "x" * 100_000, "[1795964483] unbound[1:0] info: 10.0.0.5 x.com A IN NOERROR"]
    for l in hostiles:
        m.anotar(l)
    check("El lector cuenta las líneas basura sin caerse ni inventar aparatos",
          m.lineas_raras == len(hostiles) and not m.aparatos, f"raras={m.lineas_raras}")
    m.anotar("[1795964483] unbound[1:0] info: 10.0.0.5 x.n0mbre_r4r0-con-guion. A IN NOERROR 0.1 0 45")
    m.anotar("[1795964483] unbound[1:0] info: 10.0.0.5 a\\032b.com. A IN NOERROR 0.1 0 45")
    m.anotar("[1795964483] unbound[1:0] info: 10.0.0.5 evil\x1b[31m.com. A IN NOERROR 0.1 0 45")
    check("Un nombre que no es un dominio válido se cuenta como raro (posible túnel DNS) y no se guarda",
          m.aparatos["10.0.0.5"].nombres_raros == 2 and list(m.dominios_de("10.0.0.5")) == ["x.n0mbre_r4r0-con-guion"])

    m = lector_dns.Memoria()
    for i in range(20_000):                           # avalancha de subdominios aleatorios
        m.anotar(f"[1795964483] unbound[1:0] info: 10.0.0.9 {random.getrandbits(64):x}.tunel.example. TXT IN NXDOMAIN 0.01 0 60")
    check("Una avalancha de nombres no agota la memoria (tope por aparato)",
          len(m.dominios_de("10.0.0.9")) == lector_dns.MAX_DOMINIOS_POR_APARATO
          and m.olvidados == 20_000 - lector_dns.MAX_DOMINIOS_POR_APARATO
          and m.aparatos["10.0.0.9"].consultas == 20_000)
    m = lector_dns.Memoria(max_aparatos=10)
    for i in range(50):
        m.anotar(f"[1795964483] unbound[1:0] info: 10.0.1.{i} a.example. A IN NOERROR 0.01 0 60")
    check("Muchos aparatos falsos no agotan la memoria (tope de aparatos)",
          len(m.aparatos) == 10 and "10.0.1.49" in m.aparatos)

    # Formatos de Unbound 1.17.1 y 1.22.0, copiados de sus cadenas de formato (msgreply.c)
    m = lector_dns.Memoria()
    for l in ["[1795964483] unbound[1:0] info: 10.0.0.8 - - - FORMERR - - - ",
              "[1795964483] unbound[1:0] info: 10.0.0.8 - - - FORMERR - - - on udp 192.168.1.2 53",
              "[1795964483] unbound[1:0] info: 10.0.0.8 b.example. AAAA IN NOERROR 0.000100 0 45 on tcp 192.168.1.2 53",
              "[1795964483] unbound[1:0] reply: 10.0.0.8 b.example. A IN NOERROR 0.000100 1 45"]:
        m.anotar(l)
    a = m.aparatos.get("10.0.0.8")
    check("Entiende los formatos de Unbound 1.17 y 1.22 (FORMERR, log-destaddr, log-tag-queryreply)",
          m.lineas_raras == 0 and a is not None and a.consultas == 4 and a.nombres_raros == 2
          and m.dominios_de("10.0.0.8")["b.example"].veces == 2, f"raras={m.lineas_raras}")

    # Línea partida en dos escrituras
    ruta = Path(carpeta, "partida.log")
    ruta.write_bytes(b"[1795964483] unbound[1:0] info: 10.0.0.7 a.exam")
    s, m = lector_dns.Seguidor(ruta), lector_dns.Memoria()
    for l in s.leer():
        m.anotar(l)
    with open(ruta, "ab") as f:
        f.write(b"ple. A IN NOERROR 0.01 0 60\n")
    for l in s.leer():
        m.anotar(l)
    check("Una línea escrita en dos veces se lee entera, una sola vez",
          m.dominios_de("10.0.0.7").get("a.example", lector_dns.Dato()).veces == 1 and m.lineas_raras == 0)

    shutil.rmtree(carpeta, ignore_errors=True)
    print(f"\n{sum(resultados)}/{len(resultados)} comprobaciones correctas")
    for cosa in sin_comprobar:
        print(f"SIN COMPROBAR (no cuenta como correcta): {cosa}")
    return 0 if all(resultados) else 1


if __name__ == "__main__":
    sys.exit(main())
