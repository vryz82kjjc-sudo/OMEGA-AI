"""Prueba los detectores de EVOLUTION con tráfico sintético reproducible.

Uso: python pruebas/prueba_detectores.py
No abre puertos ni toca la base real: trabaja en una base temporal.
"""
import math
import os
import random
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import live_cycle  # noqa: E402
import observatory  # noqa: E402

FOLDER = tempfile.mkdtemp(prefix="river_prueba_")


def scenario(name, gaps, latencies, seed):
    db = os.path.join(FOLDER, f"{seed}.sqlite")
    observatory.initialize(db)
    live_cycle.DB = db
    stamp = 1_000_000.0
    for i, (gap, latency) in enumerate(zip(gaps, latencies)):
        stamp += gap
        live_cycle.learn({"id": f"{seed:08x}{i:056x}", "kind": "http.request", "stamp": stamp,
                          "status": 200, "latency_ms": round(latency, 3), "route": "/"})
    with sqlite3.connect(db) as con:
        alerts = dict(con.execute("SELECT metric, COUNT(*) FROM alerts GROUP BY metric").fetchall())
    return {"escenario": name, "peticiones": len(gaps), "horas": round(sum(gaps) / 3600, 1),
            "rafaga": alerts.get("rate_10s", 0), "latencia": alerts.get("latency_ms", 0)}


def poisson(rng, rate, n):
    return [rng.expovariate(rate) for _ in range(n)]


def lognormal(rng, median, sigma, n):
    return [rng.lognormvariate(math.log(median), sigma) for _ in range(n)]


def correlated(rng, median, sigma, n, rho=0.8):
    # Latencias con rachas (un servidor que va lento unos segundos), más realista que i.i.d.
    value, out = 0.0, []
    for _ in range(n):
        value = rho * value + math.sqrt(1 - rho * rho) * rng.gauss(0, sigma)
        out.append(median * math.exp(value))
    return out


def main():
    rng = random.Random(7)
    results, checks = [], []

    def run(name, gaps, latencies, expect):
        r = scenario(name, gaps, latencies, len(results) + 1)
        ok = expect(r)
        results.append(r)
        checks.append(ok)
        print(f"{'OK ' if ok else 'FALLO'} {r['escenario']:<52} {r['peticiones']:>6} pet. {r['horas']:>5} h"
              f"  ráfaga={r['rafaga']:<3} latencia={r['latencia']}", flush=True)

    quiet = lambda r: r["rafaga"] == 0 and r["latencia"] == 0
    n = 6000
    run("Normal: 1 cada 2 s, latencia con cola larga", poisson(rng, 0.5, n), lognormal(rng, 80, 0.5, n), quiet)
    # Servicio muy irregular: a ratos va x3 más lento durante ~20 s. Avisar de eso es correcto,
    # pero con mesura: como máximo un aviso por hora.
    hourly = lambda r: r["rafaga"] == 0 and r["latencia"] <= r["horas"]
    run("Irregular: rachas reales de lentitud x3 (≤1 aviso/h)", poisson(rng, 0.5, n), correlated(rng, 80, 0.6, n), hourly)
    run("Normal: tráfico alto (5 por s)", poisson(rng, 5, 20000), lognormal(rng, 40, 0.4, 20000), quiet)
    ramp = [rng.expovariate(0.1 + 1.9 * i / n) for i in range(n)]
    run("Normal: tráfico que sube poco a poco x20 (mañana)", ramp, lognormal(rng, 80, 0.5, n), quiet)
    gaps = poisson(rng, 0.5, 3000) + [3600.0] + poisson(rng, 0.5, 3000)
    run("Normal: una hora de silencio y vuelve el tráfico", gaps, lognormal(rng, 80, 0.5, 6001), quiet)

    attack = lambda r: r["rafaga"] >= 1 and r["latencia"] == 0
    gaps = poisson(rng, 0.5, 3000) + [0.02] * 200 + poisson(rng, 0.5, 2000)
    run("Ataque: ráfaga de 200 peticiones a 50 por s", gaps, lognormal(rng, 80, 0.5, 5200), attack)
    gaps = poisson(rng, 0.5, 3000) + poisson(rng, 4, 400) + poisson(rng, 0.5, 2000)
    run("Ataque lento: 4 por s durante 100 s (8x lo normal)", gaps, lognormal(rng, 80, 0.5, 5400), attack)
    gaps = poisson(rng, 5, 20000) + [0.005] * 1000 + poisson(rng, 5, 5000)
    run("Ataque sobre tráfico alto: 1000 a 200 por s", gaps, lognormal(rng, 40, 0.4, 26000), attack)

    degraded = lambda r: r["latencia"] == 1
    lat = lognormal(rng, 80, 0.5, 3000) + lognormal(rng, 300, 0.3, 100) + lognormal(rng, 80, 0.5, 2000)
    run("Degradación: latencia x4 durante 100 peticiones", poisson(rng, 0.5, 5100), lat, degraded)
    lat = lognormal(rng, 80, 0.5, 3000) + lognormal(rng, 300, 0.3, 3000)
    run("Degradación que se queda (no debe avisar en bucle)", poisson(rng, 0.5, 6000), lat, degraded)

    print(f"\n{sum(checks)}/{len(checks)} escenarios correctos")
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
