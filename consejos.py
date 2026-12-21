"""
Consejos en lenguaje simple, a partir de cómo venís operando. Sin números difíciles: frases cortas
que se entienden de una. Se eligen como máximo 3 por día, priorizando lo más importante.

Son observaciones sobre tus hábitos (operar seguido, vender rápido, concentrar, etc.), no
recomendaciones de qué comprar o vender.
"""
from __future__ import annotations

import logging

from collections import Counter
from datetime import date

_log = logging.getLogger(__name__)


def mercado_hoy(iol) -> dict:
    """Variación del día: acciones líderes (promedio), dólar MEP y S&P 500 (en dólares, vía SPY)."""
    out = {}
    try:
        t = iol.get("/api/v2/Cotizaciones/acciones/merval/argentina").get("titulos", [])
        vs = [x["variacionPorcentual"] for x in t if x.get("variacionPorcentual") is not None]
        if vs:
            out["lideres"] = sum(vs) / len(vs)
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en consejos.py:22", exc_info=True)
        pass
    try:
        a = iol.get("/api/v2/bcba/Titulos/AL30/Cotizacion")
        d = iol.get("/api/v2/bcba/Titulos/AL30D/Cotizacion")
        if a.get("cierreAnterior") and d.get("cierreAnterior"):
            hoy_ = a["ultimoPrecio"] / d["ultimoPrecio"]
            ayer = a["cierreAnterior"] / d["cierreAnterior"]
            out["dolar"] = (hoy_ / ayer - 1) * 100
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en consejos.py:31", exc_info=True)
        pass
    try:
        s = iol.get("/api/v2/bcba/Titulos/SPY/Cotizacion")
        if s.get("variacion") is not None:
            spy_pesos = s["variacion"]
            out["sp500"] = ((1 + spy_pesos / 100) / (1 + out.get("dolar", 0) / 100) - 1) * 100
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en consejos.py:38", exc_info=True)
        pass
    return out


def texto_mercado(m: dict) -> str:
    def f(x):
        flecha = "▲" if x > 0.05 else "▼" if x < -0.05 else "="
        return f"{flecha} {abs(x):.1f}%".replace(".", ",")
    partes = []
    if "lideres" in m:
        partes.append(f"Acciones líderes {f(m['lideres'])}")
    if "dolar" in m:
        partes.append(f"Dólar MEP {f(m['dolar'])}")
    if "sp500" in m:
        partes.append(f"S&P 500 {f(m['sp500'])}")
    return " · ".join(partes)


def generar(r: dict, cfg: dict, spreads: dict[str, float], mercado: dict) -> list[str]:
    """Devuelve hasta 3 consejos, en orden de importancia."""
    hoy = date.today()
    ops = r["ops"]
    ventas = r["ventas"]
    semana = [o for o in ops if (hoy - o["fecha"].date()).days < 7]
    hoy_ops = [o for o in ops if o["fecha"].date() == hoy]
    lim = cfg.get("freno", {}).get("max_operaciones_dia", 3)
    c: list[tuple[int, str]] = []  # (prioridad, frase)

    # --- te mandás mucho con una acción
    por_accion = Counter(o["simbolo"] for o in semana)
    tenes = {p["simbolo"] for p in r["posiciones"]}
    for sim, n in por_accion.most_common(1):
        if n >= 3 and sim in tenes:
            c.append((1, f"Te estás mandando mucho con {sim}: entraste y saliste varias veces esta semana. "
                         "Conviene operar con más calma: definí un plan para esa acción y sostenelo unos días."))
        elif n >= 3:  # ya no la tenés: el consejo es sobre el hábito, para la próxima
            c.append((1, f"Esta semana compraste y vendiste {sim} varias veces (ya no la tenés). La próxima vez que "
                         "entres a una acción, definí de antemano cuándo salir y sostenelo unos días."))

    # --- operar mucho en general
    if len(hoy_ops) >= lim:
        c.append((2, "Hoy operaste bastante. Cada compra y cada venta tiene un costo, y operar seguido hace que "
                     "tengas que ganar más solo para quedar igual. Mañana probá con menos movimientos."))
    elif len(semana) >= lim * 3:
        c.append((3, "Esta semana operaste mucho. Ir más despacio suele rendir más que estar entrando y saliendo."))

    # --- vender muy rápido
    rapidas = [v for v in ventas if v["dias"] < 5 and (hoy - v["fecha"].date()).days < 7]
    if rapidas:
        sims = ", ".join(sorted({v["simbolo"] for v in rapidas}))
        c.append((2, f"Vendiste {sims} a los pocos días de comprar. A veces vale la pena darle tiempo a una acción "
                     "antes de salir: los movimientos de corto plazo son bastante azarosos."))

    # --- vender en pérdida (sin drama)
    perdidas_hoy = [v for v in ventas if v["fecha"].date() == hoy and v["resultado"] < 0]
    if perdidas_hoy:
        c.append((4, f"Vendiste {perdidas_hoy[0]['simbolo']} perdiendo. Pasa y es normal; lo importante es que, en "
                     "general, lo que ganás sea más grande que lo que perdés."))

    # --- concentración
    total = sum(p["valor"] for p in r["posiciones"]) + r.get("efectivo", 0)
    for p in r["posiciones"]:
        lim = cfg.get("concentracion_max_pct", 40) / 100
        if total and p["valor"] / total > lim:
            c.append((3, f"Tenés {p['valor'] / total * 100:.0f}% de la cuenta en {p['simbolo']}. Si a esa acción le va mal, te pega "
                         "fuerte; repartir entre varias te cuida."))
            break

    # --- acciones que se operan poco (puntas muy separadas)
    for sim, sp in spreads.items():
        if sp is not None and sp > 3:
            c.append((3, f"{sim} se opera poco: lo que te pagan si vendés es bastante menos de lo que muestra IOL. "
                         "Con acciones así conviene entrar y salir pocas veces y con órdenes a precio límite."))
            break

    # --- balances
    for b in r.get("balances", []):
        sim = b.split(" ")[0]
        c.append((2, f"{sim} presenta resultados pronto. Esos días el precio se puede mover fuerte para cualquier "
                     "lado: si estabas pensando en comprar o vender, tenelo en cuenta."))
        break

    # --- contra la caución
    vs = r.get("vs", {})
    if vs.get("caucion") and r["valor_total"] < vs["caucion"]:
        c.append((3, "Por ahora, dejar la plata en caución te hubiera rendido más que operar. No es para "
                     "desanimarse: vale preguntarse antes de cada operación si de verdad suma."))

    # --- ganó por el mercado
    if r["ventas"] and mercado.get("lideres", 0) > 2 and any(v["fecha"].date() == hoy and v["resultado"] > 0 for v in ventas):
        c.append((5, "Hoy subió casi todo el mercado: parte de la ganancia es mérito del día, no solo de la elección."))

    # --- todo tranquilo
    if not c:
        if not hoy_ops:
            c.append((9, "Hoy no operaste. Muchas veces no hacer nada es la mejor decisión."))
        else:
            c.append((9, "Venís bien. Mantener la calma y no sobreoperar es lo que más ayuda a largo plazo."))

    vistos, out = set(), []
    for _, frase in sorted(c, key=lambda x: x[0]):
        if frase not in vistos:
            vistos.add(frase)
            out.append(frase)
    return out[:3]
