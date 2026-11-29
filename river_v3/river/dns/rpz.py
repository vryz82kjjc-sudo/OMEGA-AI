"""Zona de bloqueos de Unbound (RPZ): leer, reescribir de forma atómica y recargar.

Pieza de bajo nivel. Regla de trabajo 7: SOLO river/ejecutor.py (paso 14) la usa, porque es
el único sitio que comprueba aparatos vitales, topes y caducidades. Aquí solo se garantiza
que la zona escrita es válida y que Unbound la aplica sin reiniciarse.

Cada dominio bloquea también sus subdominios (malo.example y *.malo.example).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from comun.mensajes import es_dominio  # noqa: E402

ZONA = "bloqueos"
MAX_DOMINIOS = 100_000
_LINEA = re.compile(r"^(\S+)\.bloqueos\.\s+IN\s+CNAME\s+\.$")


class ZonaInvalida(ValueError):
    pass


def normalizar(dominio: str) -> str:
    """Minúsculas, sin punto final. Rechaza nombres no válidos y dominios de primer nivel:
    bloquear "com" dejaría sin internet a toda la casa."""
    d = dominio.lower().rstrip(".") if isinstance(dominio, str) else dominio
    if not es_dominio(d) or d.startswith("*") or "." not in d:
        raise ZonaInvalida(f"dominio no bloqueable: {dominio!r}")
    if d == ZONA or d.endswith("." + ZONA) or d.endswith(".arpa"):
        raise ZonaInvalida(f"dominio reservado: {dominio!r}")
    return d


def leer(ruta: Path) -> set[str]:
    """Dominios bloqueados en el archivo (los comodines se deducen, no se devuelven)."""
    dominios = set()
    for linea in Path(ruta).read_text(encoding="utf-8").splitlines():
        m = _LINEA.match(linea.strip())
        if m and not m.group(1).startswith("*."):
            dominios.add(m.group(1))
    return dominios


def texto_zona(dominios, serie: int | None = None) -> str:
    dominios = sorted({normalizar(d) for d in dominios})
    if len(dominios) > MAX_DOMINIOS:
        raise ZonaInvalida(f"más de {MAX_DOMINIOS} dominios")
    serie = serie if serie is not None else int(time.time())
    lineas = ["; RIVER · zona de bloqueos (RPZ). Generada por river/dns/rpz.py: no editar a mano.",
              "$TTL 60", "$ORIGIN bloqueos.",
              f"@ IN SOA localhost. nadie.localhost. {serie} 3600 600 86400 60", "@ IN NS localhost."]
    for d in dominios:
        lineas += [f"{d}.bloqueos. IN CNAME .", f"*.{d}.bloqueos. IN CNAME ."]
    return "\n".join(lineas) + "\n"


def escribir(ruta: Path, dominios) -> None:
    """Reescribe la zona entera de forma atómica (Unbound nunca lee un archivo a medias)."""
    ruta = Path(ruta)
    texto = texto_zona(dominios)
    fd, tmp = tempfile.mkstemp(dir=ruta.parent, prefix=".bloqueos-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(texto)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, ruta)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def recargar(config: Path | None = None, timeout_s: float = 10) -> None:
    """Pide a Unbound que relea la zona sin reiniciarse. Lanza RuntimeError si no lo hace."""
    binario = shutil.which("unbound-control")
    if binario is None:
        raise RuntimeError("falta unbound-control")
    orden = [binario] + (["-c", str(config)] if config else []) + ["auth_zone_reload", ZONA]
    r = subprocess.run(orden, capture_output=True, text=True, timeout=timeout_s)
    if r.returncode != 0 or r.stdout.strip() != "ok":
        raise RuntimeError(f"Unbound no recargó la zona: {(r.stderr or r.stdout).strip()}")
