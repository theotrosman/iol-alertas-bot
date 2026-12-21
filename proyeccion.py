"""
Proyección del bonsái: cómo podría estar tu cuenta (y por lo tanto el árbol) dentro de 1 semana, 1 mes, 3 meses,
6 meses o 1 año, según lo que piensa el modelo. Y, cada mes, cuánto le pegó y se recalibra sola.

Cómo proyecta (cada noche, en el resumen diario)
------------------------------------------------
Para cada cosa que tenés:
  · Rendimiento "de base": mitad caución, mitad lo que rindió su grupo (acciones o CEDEARs) en el último año.
    (Lo histórico solo es muy ruidoso; lo mezclamos con la tasa sin riesgo para no prometer de más.)
  · Lo que espera el modelo (Lasso, modelo.py): cuánto le va a ganar o perder al resto del panel en los próximos
    20 días hábiles. Se suma de a poco en esos 20 días y después queda fijo (el modelo no ve más allá).
  · El efectivo rinde caución.
  · El rango (pesimista / optimista, 80% de las veces adentro) sale de la volatilidad real de tu cartera
    (correlaciones de los últimos 120 días).
Tus depósitos futuros (patron_depositos): imita cómo venís cargando plata. Ritmo neto (depósitos − retiros) con más
peso a lo reciente; con poca historia se le cree poco (el arranque suele traer más plata). Los reparte en los días del mes
en que solés depositar, en depósitos de tu tamaño típico. La plata que entra se invierte como el resto de la cuenta.

Cómo se ajusta sola (el día 1, en el resumen mensual)
-----------------------------------------------------
Compara cada proyección vencida en el mes con lo que pasó de verdad (sin contar lo que cargaste o sacaste):
  · sesgo: si en promedio fue optimista o pesimista, corrige la deriva diaria.
  · factor_vol: si lo real cayó adentro del rango menos (o más) del 80% de las veces, ensancha (o achica) el rango.
  · factor_alfa: si lo que el modelo esperaba no se cumplió, le da menos peso (o más, si acertó).
  · factor_depositos: si cargaste más (o menos) plata de la que esperaba, ajusta el ritmo de los depósitos futuros.
Los ajustes son graduales (con pocos datos casi no se mueve) y quedan en registro/proyeccion_ajuste.json.
"""
from __future__ import annotations

import json
import logging
import math
from datetime import date, timedelta
from pathlib import Path

_log = logging.getLogger(__name__)

BASE = Path(__file__).resolve().parent
REG = BASE / "registro"
SNAPS = REG / "proyecciones.json"
AJUSTE = REG / "proyeccion_ajuste.json"
PUNTOS = [1, 2, 3, 4, 5, 10, 15, 21, 42, 63, 126, 189, 252]  # ruedas hacia adelante
Z = 1.2816  # p10/p90 de una normal
AJUSTE_INICIAL = {"sesgo_diario": 0.0, "factor_vol": 1.0, "factor_alfa": 1.0, "factor_depositos": 1.0, "ultima": None,
                  "historial": []}
DEPOSITOS = REG / "depositos.csv"


# ------------------------------------------------------------------ utilidades
def _f(x):
    try:
        return float(x) if x not in (None, "") else None
    except (TypeError, ValueError):
        return None


def sumar_ruedas(d: date, n: int) -> date:
    """n días hábiles después de d (sin feriados: es una proyección)."""
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def ruedas_entre(a: date, b: date) -> int:
    n, d = 0, a
    while d < b:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


def leer_ajuste() -> dict:
    try:
        return {**AJUSTE_INICIAL, **json.loads(AJUSTE.read_text())}
    except Exception:  # noqa: BLE001
        return dict(AJUSTE_INICIAL)


def leer_snaps() -> list[dict]:
    try:
        return json.loads(SNAPS.read_text()).get("snaps", [])
    except Exception:  # noqa: BLE001
        return []


def interp(snap: dict, t: float) -> tuple[float, float, float]:
    """(p10, p50, p90) en pesos a t ruedas, interpolando en log entre los puntos guardados."""
    pts = [(0, snap["valor"], snap["valor"], snap["valor"])] + [(p[0], p[2], p[3], p[4]) for p in snap["puntos"]]
    if t >= pts[-1][0]:
        return pts[-1][1:]
    for (t0, *a), (t1, *b) in zip(pts, pts[1:]):
        if t0 <= t <= t1:
            f = (t - t0) / (t1 - t0)
            return tuple(math.exp(math.log(x) + (math.log(y) - math.log(x)) * f) for x, y in zip(a, b))
    return pts[0][1:]


# ------------------------------------------------------------------ tus depósitos futuros
def leer_depositos() -> list[tuple[date, float]]:
    import csv
    if not DEPOSITOS.exists():
        return []
    return sorted((date.fromisoformat(r["fecha"][:10]), float(r["monto"])) for r in csv.DictReader(DEPOSITOS.open()) if r.get("monto"))


def patron_depositos(movs: list[tuple[date, float]], hoy: date | None = None, factor: float = 1.0,
                     hasta: int = 252) -> dict:
    """Qué vas a depositar, imitando lo que venís haciendo. eventos: [[ruedas, fecha, monto]]."""
    hoy = hoy or date.today()
    movs = [(d, m) for d, m in movs if d <= hoy]
    vacio = {"eventos": [], "por_mes": 0.0, "tipico": None, "n": len(movs), "confianza": 0.0, "factor": factor}
    if not movs:
        return vacio
    primero = movs[0][0]
    dias = max(7, (hoy - primero).days + 1)
    w = lambda d: 0.5 ** ((hoy - d).days / 60)  # noqa: E731  vida media de 2 meses: pesa más lo reciente
    tasa = sum(m * w(d) for d, m in movs) / sum(w(primero + timedelta(days=i)) for i in range(dias))  # neto por día corrido
    semanas = dias / 7
    confianza = semanas / (semanas + 8)  # con 2 semanas le cree ~20%; con 6 meses, ~75%
    tasa = max(0.0, tasa) * confianza * factor
    pos = sorted(m for _, m in movs if m > 0)
    if tasa <= 0 or not pos:
        return {**vacio, "confianza": round(confianza, 2)}
    tipico = pos[len(pos) // 2]
    # en qué días del mes solés depositar (suavizado ±2 días, mezclado con parejo según cuántos datos hay)
    hist = [0.0] * 31
    for d, m in movs:
        if m > 0:
            for k in range(-2, 3):
                hist[(d.day - 1 + k) % 31] += m * (3 - abs(k))
    tot = sum(hist) or 1
    a = len(pos) / (len(pos) + 12)
    peso = [(1 - a) / 31 + a * h / tot for h in hist]
    eventos, acum, ant = [], 0.0, hoy
    for t in range(1, hasta + 1):
        f = sumar_ruedas(hoy, t)
        # la plata de los días corridos desde la rueda anterior (fines de semana incluidos), según el día del mes
        tu_dia = False
        for i in range(1, (f - ant).days + 1):
            dd = ant + timedelta(days=i)
            acum += tasa * peso[dd.day - 1] * 31
            tu_dia = tu_dia or peso[dd.day - 1] > 1 / 31  # un día del mes en que solés cargar plata
        ant = f
        if acum >= tipico and (tu_dia or acum >= 2 * tipico):
            eventos.append([t, str(f), round(acum, 2)])
            acum = 0.0
    return {"eventos": eventos, "por_mes": round(tasa * 30.4, 2), "tipico": round(tipico, 2), "n": len(movs),
            "confianza": round(confianza, 2), "factor": round(factor, 3)}


def depositado_hasta(snap: dict, t: float) -> float:
    return sum(e[2] for e in (snap.get("depositos") or {}).get("eventos", []) if e[0] <= t)


# ------------------------------------------------------------------ salud del bonsái (igual que la billetera)
def salud(filas: list[dict], peso_max: float | None) -> int:
    """Copia de salud() de wallet_plantilla.html: rendimiento, contra caución, diversificación, tendencia y caída."""
    dd = [f for f in filas if _f(f.get("valor_total")) is not None and _f(f.get("aportes"))]
    if not dd:
        return 50
    g = lambda f: _f(f.get("profit_cierre")) if _f(f.get("profit_cierre")) is not None else _f(f.get("profit"))  # noqa: E731
    res = []
    for a, b in zip(dd, dd[1:]):
        if _f(b.get("profit_cierre")) is not None and _f(a.get("profit_cierre")) is not None:
            res.append(_f(b["profit_cierre"]) - _f(a["profit_cierre"]))
        else:
            res.append((_f(b.get("profit")) or 0) - (_f(a.get("profit")) or 0))
    pico, acum, caida = -math.inf, 0.0, []
    for i, f in enumerate(dd):
        acum += res[i - 1] if i else 0
        pico = max(pico, acum)
        caida.append((acum - pico) / (_f(f["aportes"]) or 1) * 100)
    u = dd[-1]
    ap = _f(u["aportes"])
    cl = lambda x, a, b: max(0.0, min(100.0, (x - a) / (b - a) * 100))  # noqa: E731
    rend = cl((g(u) or 0) / ap * 100, -5, 5)
    cau = _f(u.get("caucion"))
    vs_c = cl((_f(u["valor_total"]) - cau) / ap * 100, -3, 3) if cau else 50
    div = cl(-peso_max, -80, -25) if peso_max else 50
    tend = cl(sum(res[-5:]) / ap * 100, -3, 3)
    dd0 = cl(caida[-1], -10, 0)
    return round(.3 * rend + .2 * vs_c + .2 * div + .15 * tend + .15 * dd0)


def salud_simulada(historia: list[dict], snap: dict, hasta: int = 252, n: int = 400, semilla: int = 7) -> list[list[int]]:
    """Salud del bonsái rueda por rueda en n caminos posibles (con sus subas y bajas, no la línea suave del medio,
    que daría un árbol demasiado optimista: sin caídas). Devuelve [[p10, p50, p90]] para t = 0..hasta."""
    import numpy as np

    base = [f for f in historia if f["fecha"] <= snap["fecha"] and _f(f.get("valor_total")) is not None]
    ap = snap["aportes"] or 1
    g = lambda f: _f(f.get("profit_cierre")) if _f(f.get("profit_cierre")) is not None else (_f(f.get("profit")) or 0)  # noqa: E731
    res_h = [g(b) - g(a) for a, b in zip(base, base[1:])]
    acum0 = sum(res_h)
    pico0 = max([0.0] + list(np.cumsum(res_h))) if res_h else 0.0
    ult5 = res_h[-4:]
    g_prev = g(base[-1]) if base else snap["valor"] - ap
    cau0, tna, pm = snap.get("caucion") or ap, snap.get("tna") or 0, snap.get("peso_max")
    cl = lambda x, a, b: np.clip((x - a) / (b - a) * 100, 0, 100)  # noqa: E731
    div = float(cl(-pm, -80, -25)) if pm else 50.0
    rng = np.random.default_rng(semilla)
    sig = snap.get("sigma_diaria") or .015
    m = [0.0] + [math.log(interp(snap, t)[1] / snap["valor"]) for t in range(1, hasta + 1)]
    lv = np.full(n, math.log(snap["valor"]))
    acum, pico = np.full(n, acum0), np.full(n, pico0)
    cola = [np.full(n, x) for x in ult5]
    gp = np.full(n, g_prev)
    out = [[salud(base, pm)] * 3] if base else [[50] * 3]
    dep = {e[0]: e[2] for e in (snap.get("depositos") or {}).get("eventos", [])}
    for t in range(1, hasta + 1):
        lv = lv + (m[t] - m[t - 1]) + rng.normal(0, sig, n)
        if t in dep:  # entra plata: sube la cuenta y lo depositado (no es ganancia)
            lv = np.log(np.exp(lv) + dep[t])
            ap += dep[t]
            cau0 += dep[t] / (1 + tna / 100 / 252) ** t
        V = np.exp(lv)
        gt = V - ap
        r = gt - gp
        gp = gt
        acum = acum + r
        pico = np.maximum(pico, acum)
        cola = (cola + [r])[-5:]
        cau = cau0 * (1 + tna / 100 / 252) ** t
        h = (.3 * cl(gt / ap * 100, -5, 5) + .2 * (cl((V - cau) / ap * 100, -3, 3) if cau else 50) + .2 * div
             + .15 * cl(sum(cola) / ap * 100, -3, 3) + .15 * cl((acum - pico) / ap * 100, -10, 0))
        out.append([int(round(x)) for x in np.percentile(h, [10, 50, 90])])
    return out


# ------------------------------------------------------------------ proyectar
def proyectar(valor: float, aportes: float, posiciones: list[dict], panel=None, alfas: dict | None = None,
              h: int = 20, tna: float = 0.0, ajuste: dict | None = None, hoy: date | None = None) -> dict:
    """posiciones: [{simbolo, valor, grupo?}]. alfas: {simbolo: % que el modelo espera que le gane al panel en h días}."""
    import numpy as np

    aj = {**AJUSTE_INICIAL, **(ajuste or {})}
    hoy = hoy or date.today()
    alfas = alfas or {}
    rf = math.log(1 + tna / 100 / 252) if tna else 0.0
    pos = [p for p in posiciones if p.get("valor") and p["valor"] > 0]
    tot_pos = sum(p["valor"] for p in pos)
    w_cash = max(0.0, 1 - tot_pos / valor) if valor > 0 else 1.0
    pesos = {p["simbolo"]: p["valor"] / valor for p in pos} if valor > 0 else {}

    # deriva de base por grupo y volatilidad de la cartera, con los precios del panel
    mu, sigma, fuente = {}, None, "sin precios"
    if panel is not None and len(pos):
        try:
            import pandas as pd
            P = panel.pivot_table(index="fecha", columns="simbolo", values="c").sort_index()
            R = np.log(P / P.shift(1)).iloc[-251:]
            grupo = (panel.drop_duplicates("simbolo").set_index("simbolo")["grupo"]
                     if "grupo" in panel.columns else pd.Series(dtype=str))
            for p in pos:
                g = p.get("grupo") or grupo.get(p["simbolo"], "acciones")
                cols = [c for c in R.columns if grupo.get(c, "acciones") == g] or list(R.columns)
                hist = float(R[cols].mean().median()) if len(cols) else rf
                mu[p["simbolo"]] = max(rf - .003, min(rf + .003, .5 * rf + .5 * hist))
            sims = [p["simbolo"] for p in pos if p["simbolo"] in R.columns]
            if sims:
                C = R[sims].iloc[-120:].dropna(how="all").fillna(0).cov().to_numpy()
                w = np.array([pesos[s] for s in sims])
                sigma = float(math.sqrt(max(0.0, w @ C @ w)))
                fuente = "cartera (120 días)"
        except Exception:  # noqa: BLE001
            _log.debug("proyeccion: panel", exc_info=True)
    if sigma is None:
        sigma = .02 * (1 - w_cash)
        fuente = "estimada"
    sigma = max(sigma, .001) * aj["factor_vol"]

    puntos = []
    for t in PUNTOS:
        crec = w_cash * math.exp(rf * t)
        a_cart = 0.0
        for p in pos:
            s = p["simbolo"]
            a = math.log(1 + max(-15.0, min(15.0, alfas.get(s, 0.0))) / 100) * aj["factor_alfa"]
            a_t = a * min(1.0, t / h)
            a_cart += pesos[s] * a_t
            crec += pesos[s] * math.exp(mu.get(s, rf) * t + a_t)
        m = math.log(crec) + aj["sesgo_diario"] * t
        b = Z * sigma * math.sqrt(t)
        puntos.append([t, str(sumar_ruedas(hoy, t)), round(valor * math.exp(m - b), 2), round(valor * math.exp(m), 2),
                       round(valor * math.exp(m + b), 2), round(a_cart, 5)])
    return {"fecha": str(hoy), "valor": round(valor, 2), "aportes": round(aportes, 2), "tna": tna,
            "sigma_diaria": round(sigma, 5), "volatilidad": fuente, "efectivo_pct": round(w_cash * 100, 1),
            "alfas": {s: round(a, 2) for s, a in alfas.items() if s in pesos},
            "peso_max": round(max(pesos.values()) * 100, 1) if pesos else None,
            "ajuste": {k: aj[k] for k in ("sesgo_diario", "factor_vol", "factor_alfa")}, "puntos": puntos}


def _alfas_modelo(iol, cfg: dict, simbolos: list[str], log=print) -> tuple[dict, dict]:
    """Lo que el modelo espera para cada acción que tenés (solo si ya hay un modelo entrenado: entrenar acá tarda)."""
    p = BASE / "datos" / "modelo.joblib"
    if not simbolos or iol is None or not p.exists():
        return {}, {}
    try:
        import joblib
        import modelo as M
        paq = joblib.load(p)
        pred = M.predecir_hoy(iol, paq, cfg, simbolos, {})
        met = paq.get("metricas") or {}
        info = {"fecha": paq.get("fecha"), "confiable": met.get("confiable"), "ic": met.get("ic"), "h": paq.get("h")}
        # si el modelo no es confiable, lo que espera cuenta la mitad
        mult = 1.0 if met.get("confiable") else .5
        return {s: r["pct"] * mult for s, r in pred.items()}, info
    except Exception as e:  # noqa: BLE001
        log(f"Proyección: el modelo no pudo opinar ({e})")
        return {}, {}


def nocturna(cfg: dict, r: dict, historia: list[dict], panel=None, ref=None, iol=None, guardar: bool = True,
             log=print) -> dict | None:
    """Arma la proyección de hoy y la suma a registro/proyecciones.json (una por día)."""
    valor = _f(r.get("valor_cierre")) or _f(r.get("valor_total"))
    if not valor:
        return None
    acciones = set()
    if panel is not None and "grupo" in getattr(panel, "columns", []):
        acciones = set(panel[panel.grupo == "acciones"].simbolo.unique())
    pos = [{"simbolo": p["simbolo"], "valor": p["cantidad"] * p["ultimo"]} for p in r.get("posiciones", [])]
    alfas, info = _alfas_modelo(iol, cfg, [p["simbolo"] for p in pos if not acciones or p["simbolo"] in acciones], log)
    tna = 0.0
    if ref is not None:
        tna = ref.caucion_hoy or ref.tna_en(date.today()) or 0.0
    snap = proyectar(valor, _f(r.get("aportes")) or valor, pos, panel, alfas, int((cfg.get("modelo") or {}).get("horizonte_dias", 20)),
                     float(tna), leer_ajuste())
    snap["modelo"] = info
    snap["depositos"] = patron_depositos(leer_depositos(), date.fromisoformat(snap["fecha"]), leer_ajuste()["factor_depositos"])
    u = historia[-1] if historia else {}
    snap["caucion"] = _f(u.get("caucion"))
    snap["salud_hoy"] = salud(historia, snap["peso_max"])
    sim = salud_simulada(historia, snap)
    snap["salud"] = [[t, *sim[t]] for t in [0] + PUNTOS]  # [ruedas, p10, p50, p90] de la salud del árbol
    snap["salud_21"] = sim[21][1]
    if guardar:
        snaps = [s for s in leer_snaps() if s["fecha"] != snap["fecha"]] + [snap]
        SNAPS.write_text(json.dumps({"snaps": snaps[-400:]}, ensure_ascii=False, separators=(",", ":")))
    p21 = next(p for p in snap["puntos"] if p[0] == 21)
    log(f"Proyección: en 1 mes ${p21[3] + depositado_hasta(snap, 21):,.0f} (con ${depositado_hasta(snap, 21):,.0f} que "
        f"vas a depositar) · bonsái hoy {snap['salud_hoy']}, en 1 mes {snap['salud_21']}")
    return snap


# ------------------------------------------------------------------ medir y calibrar
def pares(historia: list[dict], snaps: list[dict], desde: str | None = None, hasta: str | None = None) -> list[dict]:
    """Cada punto proyectado que ya se cumplió, con lo que pasó de verdad (sin depósitos ni retiros)."""
    filas = [f for f in historia if _f(f.get("valor_total")) is not None]
    if not filas:
        return []
    ultima = filas[-1]["fecha"]
    out = []
    for s in snaps:
        for t, fobj, p10, p50, p90, a in s["puntos"]:
            if fobj > ultima or (desde and fobj <= desde) or (hasta and fobj > hasta):
                continue
            real = [f for f in filas if s["fecha"] < f["fecha"] <= fobj]
            if not real:
                continue
            f = real[-1]
            v = _f(f.get("valor_cierre")) or _f(f["valor_total"])
            neto = v - ((_f(f.get("aportes")) or 0) - s["aportes"])  # lo que cargaste después no cuenta
            if neto <= 0:
                continue
            sig = math.log(p90 / p10) / (2 * Z) if p90 > p10 else None
            err = math.log(neto / s["valor"]) - math.log(p50 / s["valor"])
            out.append({"hecha": s["fecha"], "objetivo": fobj, "t": t, "p10": p10, "p50": p50, "p90": p90, "real": neto,
                        "err": err, "z": err / sig if sig else 0.0, "alfa": a, "adentro": p10 <= neto <= p90})
    return out


def calibrar(historia: list[dict], guardar: bool = True, hoy: date | None = None) -> dict:
    """Recalibra con lo que venció desde la última calibración. Devuelve el ajuste nuevo y las cuentas."""
    aj = leer_ajuste()
    hoy = hoy or date.today()
    ps = pares(historia, leer_snaps(), desde=aj.get("ultima"), hasta=str(hoy))
    ps = [p for p in ps if p["t"] >= 2]  # un solo día es casi puro ruido
    claves = ("sesgo_diario", "factor_vol", "factor_alfa", "factor_depositos")
    out = {"n": len(ps), "antes": {k: aj[k] for k in claves}}
    # depósitos: lo que esperaba que cargaras desde la primera proyección del período vs lo que cargaste
    snaps_p = [s_ for s_ in leer_snaps() if (not aj.get("ultima") or s_["fecha"] >= aj["ultima"]) and s_.get("depositos")]
    fac_dep = aj["factor_depositos"]
    if snaps_p:
        s0 = snaps_p[0]
        d0 = date.fromisoformat(s0["fecha"])
        esp = sum(e[2] for e in s0["depositos"]["eventos"] if e[1] <= str(hoy))
        real = sum(m for d, m in leer_depositos() if d0 < d <= hoy)
        meses = max(.25, (hoy - d0).days / 30.4)
        if esp > 0 or real > 0:
            r_ = max(.2, min(5.0, (real + 1000) / (esp + 1000)))
            fac_dep = max(.2, min(3.0, fac_dep * r_ ** (meses / (meses + 3))))
            out["depositos"] = {"esperado": esp, "real": real, "desde": s0["fecha"]}
    if not ps:
        out["despues"] = {**out["antes"], "factor_depositos": round(fac_dep, 3)}
        if guardar and out.get("depositos"):
            aj.update(out["despues"])
            aj["ultima"] = str(hoy)
            AJUSTE.write_text(json.dumps(aj, ensure_ascii=False, indent=1))
        return out
    n_eff = len({p["objetivo"] for p in ps})  # las proyecciones se pisan: cuenta días distintos
    peso = sum(p["t"] for p in ps)
    sesgo = sum(p["err"] for p in ps) / peso  # error por rueda, ponderado por plazo
    sesgo_nuevo = max(-.004, min(.004, aj["sesgo_diario"] + sesgo * n_eff / (n_eff + 30)))
    rms = math.sqrt(sum(p["z"] ** 2 for p in ps) / len(ps))
    vol_nuevo = max(.4, min(3.0, aj["factor_vol"] * max(.7, min(1.4, rms)) ** (n_eff / (n_eff + 10))))
    alfa_nuevo = aj["factor_alfa"]
    xs = [p["alfa"] for p in ps]
    mx = sum(xs) / len(xs)
    var = sum((x - mx) ** 2 for x in xs) / len(xs)
    if var > 1e-8 and n_eff >= 5:
        my = sum(p["err"] for p in ps) / len(ps)
        b = sum((p["alfa"] - mx) * (p["err"] - my) for p in ps) / len(ps) / var  # -1: el alfa fue puro ruido
        alfa_nuevo = max(0.0, min(1.5, aj["factor_alfa"] * (1 + max(-.5, min(.5, b)) * n_eff / (n_eff + 20))))
    cobertura = sum(p["adentro"] for p in ps) / len(ps)
    out.update({"n_dias": n_eff, "sesgo_mensual_pct": (math.exp(sesgo * 21) - 1) * 100, "cobertura": cobertura,
                "despues": {"sesgo_diario": round(sesgo_nuevo, 6), "factor_vol": round(vol_nuevo, 3),
                            "factor_alfa": round(alfa_nuevo, 3), "factor_depositos": round(fac_dep, 3)}})
    if guardar:
        aj.update(out["despues"])
        aj["ultima"] = str(hoy)
        aj["historial"] = (aj.get("historial") or [])[-36:] + [{
            "fecha": str(hoy), "n": len(ps), "dias": n_eff, "sesgo_mensual_pct": round(out["sesgo_mensual_pct"], 2),
            "cobertura": round(cobertura, 3), **out["despues"]}]
        AJUSTE.write_text(json.dumps(aj, ensure_ascii=False, indent=1))
    return out


def _p(x: float) -> str:
    return f"{x:+.1f}%".replace(".", ",")


def _plata(x: float) -> str:
    return f"${x:,.0f}".replace(",", ".")


def lineas_mensual(historia: list[dict], anio: int, mes: int, cal: dict | None) -> list[str]:
    """Para el resumen del mes: ¿el bonsái proyectado se cumplió? y qué se ajustó."""
    ini = date(anio, mes, 1)
    fin = date(anio + (mes == 12), mes % 12 + 1, 1) - timedelta(days=1)
    snaps = leer_snaps()
    if not snaps:
        return []
    L = ["🌳 Proyección del bonsái:"]
    filas = [f for f in historia if _f(f.get("valor_total")) is not None and f["fecha"] <= str(fin)]
    if filas:
        u = filas[-1]
        # la proyección más vieja que apuntaba a fin de mes (idealmente hecha a principios de mes)
        cand = [s for s in snaps if s["fecha"] < u["fecha"] and s["fecha"] >= str(ini - timedelta(days=10))]
        if cand:
            s = cand[0]
            t = ruedas_entre(date.fromisoformat(s["fecha"]), date.fromisoformat(u["fecha"]))
            p10, p50, p90 = interp(s, t)
            v = (_f(u.get("valor_cierre")) or _f(u["valor_total"])) - ((_f(u.get("aportes")) or 0) - s["aportes"])
            # (se compara sin los depósitos: eso mide al modelo; los depósitos se miden aparte, abajo)
            pm = s.get("peso_max")
            # (la salud real usa los depósitos que hiciste; la proyectada, no: si cargaste plata pueden diferir)
            s_proy = salud_simulada(historia, s, t)[t][1]
            s_real = salud(filas, pm)
            donde = "adentro del rango" if p10 <= v <= p90 else "por ARRIBA del rango" if v > p90 else "por DEBAJO del rango"
            L.append(f"El {date.fromisoformat(s['fecha']):%d/%m} el modelo proyectaba que al {date.fromisoformat(u['fecha']):%d/%m} "
                     f"la cuenta valdría {_plata(p50)} (entre {_plata(p10)} y {_plata(p90)}) y el bonsái tendría salud {s_proy}. "
                     f"Salió {_plata(v)} ({_p((v / p50 - 1) * 100)} contra lo proyectado, {donde}) y salud {s_real}.")
    if cal and cal.get("depositos"):
        dp = cal["depositos"]
        L.append(f"Depósitos: desde el {date.fromisoformat(dp['desde']):%d/%m} esperaba que cargaras {_plata(dp['esperado'])} "
                 f"(imitando cómo venías depositando) y cargaste {_plata(dp['real'])}.")
    if cal and cal.get("n"):
        cob = cal["cobertura"] * 100
        L.append(f"De {cal['n']} proyecciones que vencieron ({cal['n_dias']} días distintos): en promedio fue "
                 f"{'optimista' if cal['sesgo_mensual_pct'] < 0 else 'pesimista'} por {_p(abs(cal['sesgo_mensual_pct']))[1:]} al mes "
                 f"y lo real cayó adentro del rango el {cob:.0f}% de las veces (lo ideal es 80%).")
        a, d = cal["antes"], cal["despues"]
        cambios = []
        if abs(d["sesgo_diario"] - a["sesgo_diario"]) > 1e-5:
            cambios.append(f"la deriva {_p(((math.exp(d['sesgo_diario'] * 21) - 1) - (math.exp(a['sesgo_diario'] * 21) - 1)) * 100)} por mes")
        if abs(d["factor_vol"] - a["factor_vol"]) > .005:
            cambios.append(f"el rango {'más ancho' if d['factor_vol'] > a['factor_vol'] else 'más angosto'} (×{d['factor_vol']:.2f})".replace(".", ","))
        if abs(d.get("factor_depositos", 1) - a.get("factor_depositos", 1)) > .005:
            cambios.append(f"espero que deposites {'más' if d['factor_depositos'] > a['factor_depositos'] else 'menos'} "
                           f"(×{d['factor_depositos']:.2f})".replace(".", ","))
        if abs(d["factor_alfa"] - a["factor_alfa"]) > .005:
            cambios.append(f"{'más' if d['factor_alfa'] > a['factor_alfa'] else 'menos'} peso a lo que espera el modelo (×{d['factor_alfa']:.2f})".replace(".", ","))
        L.append("Me ajusté solo: " + "; ".join(cambios) + "." if cambios else "No hizo falta ajustar nada todavía (con pocos datos me muevo de a poco).")
    elif len(L) == 1:
        L.append("Todavía no venció ninguna proyección: el mes que viene te digo si el árbol va bien encaminado.")
    return L if len(L) > 1 else []


if __name__ == "__main__":  # python proyeccion.py → muestra cómo vienen las proyecciones con lo guardado
    import csv
    hist = list(csv.DictReader((REG / "diario.csv").open())) if (REG / "diario.csv").exists() else []
    ps = pares(hist, leer_snaps())
    print(f"{len(leer_snaps())} proyecciones guardadas, {len(ps)} puntos ya vencidos.")
    print(json.dumps(calibrar(hist, guardar=False), indent=1, ensure_ascii=False))
