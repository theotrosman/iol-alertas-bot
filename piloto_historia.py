"""
Entrenamiento del piloto con datos pasados (walk-forward: nunca usa el futuro).

Cada mes del pasado el piloto elige las reglas de compra y venta mirando SOLO lo que ya había pasado hasta ese día
(como hace el sistema en vivo con su backtest), y opera el mes siguiente, que no vio. Opera con las mismas reglas que
en vivo (piloto.decidir: topes, máximo de órdenes, nunca vende en pérdida, nunca caución): decide con el cierre de un
día y ejecuta a la apertura del siguiente, con comisiones y deslizamiento.

Lo que "aprende":
  - qué reglas, operadas de verdad día por día, terminan perdiendo → el piloto en vivo arranca sin usarlas;
  - con qué objetivo de ganancia (take profit) le fue mejor: se elige mirando la primera mitad del período y solo se
    adopta si también gana en la segunda mitad (si no, queda el de tu config).
"""
from __future__ import annotations

import logging

import json
from datetime import date

import numpy as np
import pandas as pd

import estrategias as E
import piloto as P

_log = logging.getLogger(__name__)

OBJETIVOS = (10, 15, 25)


def _tabla(preparados: dict, cfg: dict) -> pd.DataFrame:
    """Por título y día: retorno a h ruedas, si era líquido y qué reglas se dispararon (igual que el backtest)."""
    rc = cfg["realismo"]
    filas = []
    for sim, d in preparados.items():
        if len(d) < 260:
            continue
        b = pd.DataFrame({"fecha": d.index, "simbolo": sim, "grupo": d.grupo.values,
                          "liq": (d.monto20 >= rc["monto_minimo_diario"]).values,
                          **{f"f{h}": np.log(d.c.shift(-h) / d.c).values for h in rc["horizontes"]},
                          **{f"fin{h}": pd.Series(d.index, index=d.index).shift(-h).values for h in rc["horizontes"]}})
        for k, v in E.disparos(d, E.REGLAS_COMPRA).items():
            b["C_" + k] = v.values
        for k, v in E.disparos(d, E.REGLAS_VENTA).items():
            b["V_" + k] = v.values
        filas.append(b)
    T = pd.concat(filas, ignore_index=True)
    return T[T.liq]


def elegir_reglas(T: pd.DataFrame, hasta: pd.Timestamp, cfg: dict) -> dict:
    """Las reglas que, con lo que se sabía antes de `hasta`, pasaban los filtros del backtest.
    Solo cuenta operaciones que ya habían terminado (su plazo se cumplió antes de `hasta`)."""
    rc = cfg["realismo"]
    costo = E.costo_total_log(cfg)
    out = {}
    for grupo, G in T.groupby("grupo"):
        R = {"compra": {}, "venta": {}}
        for h in rc["horizontes"]:
            Gh = G[G[f"fin{h}"] < hasta].dropna(subset=[f"f{h}"])
            if Gh.empty:
                continue
            base = Gh[f"f{h}"].mean()
            for k in E.REGLAS_COMPRA:
                sub = Gh[Gh["C_" + k]]
                s = E._stats(sub[f"f{h}"] - costo, sub.fecha)
                if s["n"] >= rc["min_operaciones"] and s["media"] > 0 and s["media"] + costo - base > 0 and s["t"] > rc["t_minimo"]:
                    if s["media"] > R["compra"].get(k, (0, -9))[1]:
                        R["compra"][k] = (h, s["media"])
            for k in E.REGLAS_VENTA:
                sub = Gh[Gh["V_" + k]]
                s = E._stats(sub[f"f{h}"] - base, sub.fecha)
                if s["n"] >= rc["min_operaciones"] and s["media"] < 0 and s["t"] < -rc["t_minimo"]:
                    R["venta"][k] = h
        out[grupo] = R
    return out


def repasar(panel: pd.DataFrame, cfg: dict, k: float, capital: float = 1_000_000, take_profit: float | None = None,
            desde: pd.Timestamp | None = None, preparados: dict | None = None, T: pd.DataFrame | None = None,
            ref=None, mep=None) -> dict:
    """Opera el pasado día por día. mep: función fecha→dólar MEP (para medir ganancias en dólares). Devuelve resultado, operaciones, curva y cómo le fue a cada regla."""
    rc = cfg["realismo"]
    op = P.opciones(cfg)
    desl = rc["deslizamiento_pct"] / 100
    tp = take_profit if take_profit is not None else cfg["reglas"]["resultado_posicion"]["take_profit_pct"]
    vmin = cfg["filtros"]["venta_ganancia_neta_min_pct"]
    preparados = preparados if preparados is not None else E.preparar(panel)
    T = T if T is not None else _tabla(preparados, cfg)
    fechas = sorted(T.fecha.unique())
    if len(fechas) < 300:
        return {"error": "poca historia"}
    abiertos = {s: d.o for s, d in preparados.items()}
    cierres = {s: d.c for s, d in preparados.items()}
    inicio = desde or pd.Timestamp(fechas[260])
    T = T.set_index(["fecha", "simbolo"]).sort_index()
    efectivo, pos, ops, curva = float(capital), {}, [], []
    reglas, mes = {}, None
    ctrl = {"modo": "simulado", "pausado": False, "no_comprar": [], "no_vender": []}
    dias = [f for f in fechas if f >= inicio]
    for i, f in enumerate(dias[:-1]):
        sig = dias[i + 1]
        if (f.year, f.month) != mes:  # re-elegir reglas una vez por mes, con lo que se sabía hasta hoy
            mes = (f.year, f.month)
            reglas = elegir_reglas(T.reset_index(), f, cfg)
        try:
            hoy = T.loc[f]
        except KeyError:
            continue
        senales = []
        # ventas (decididas con el cierre de hoy, se ejecutan a la apertura de mañana)
        for s_, p in list(pos.items()):
            o_ = abiertos[s_].get(sig)
            if o_ is None or np.isnan(o_):
                continue
            px = o_ * (1 - desl)
            neta = (px * (1 - k)) / (p["ppc"] * (1 + k)) * 100 - 100
            if op.get("ganancia_en_usd") and mep and p.get("ppc_usd"):  # comprado con dólares: tiene que ganar también en dólares
                neta = min(neta, (px / mep(sig) * (1 - k)) / (p["ppc_usd"] * (1 + k)) * 100 - 100)
            c_ = cierres[s_].get(f)
            if c_:
                p["pico"] = max(p.get("pico", -1e9), (c_ * (1 - k)) / (p["ppc"] * (1 + k)) * 100 - 100)
            motivo, cuantas = None, None
            if s_ in hoy.index:
                fila = hoy.loc[s_]
                if any(bool(fila.get("V_" + r)) for r in reglas.get(fila.grupo, {}).get("venta", {})) and neta >= vmin:
                    motivo = "señal de venta"
            if motivo is None and op.get("escalonado"):
                t_ = P.tramo(p, neta, op)
                if t_:
                    cuantas, motivo = t_
            elif motivo is None and c_ and (c_ * (1 - k)) / (p["ppc"] * (1 + k)) * 100 - 100 >= tp and neta > 0:
                motivo = "take_profit"
            if motivo is None and p["ruedas"] >= p["h"] and neta > 0 and (op.get("plazo_con_tramos") or not p.get("tramos")):
                motivo = "plazo_cumplido"
            corte = False
            if motivo is None and neta < 0 and (  # posición trabada: se corta para liberar la plata (apagado por defecto)
                    (op.get("salida_trabada_ruedas") and p["ruedas"] >= int(op["salida_trabada_ruedas"])
                     and neta <= -float(op.get("salida_trabada_desde_pct") or 0))
                    or (op.get("stop_perdida_pct") and neta <= -float(op["stop_perdida_pct"]))):
                motivo, corte = "corte_trabada", True
            if motivo:
                senales.append({"tipo": "VENTA", "simbolo": s_, "regla": motivo, "precio_ejec": px, "neta": neta, "fuerza": neta,
                                **({"cantidad": cuantas} if cuantas else {}), **({"corte": True} if corte else {})})
        # compras
        for s_, fila in hoy.iterrows():
            rs = reglas.get(fila.grupo, {}).get("compra", {})
            disp = [(r, h, m) for r, (h, m) in rs.items() if bool(fila.get("C_" + r))]
            if not disp:
                continue
            r, h, m = max(disp, key=lambda x: x[2])
            o_, c_ = abiertos[s_].get(sig), cierres[s_].get(f)
            if o_ is None or np.isnan(o_) or not c_ or (o_ / c_ - 1) * 100 > rc["max_desvio_desde_senal_pct"]:
                continue  # abrió muy arriba: llegó tarde (igual que en vivo)
            senales.append({"tipo": "COMPRA", "simbolo": s_, "regla": r, "precio_ejec": o_ * (1 + desl),
                            "fuerza": m * 100, "horizonte": h, "rebote": bool(E.REGLAS_COMPRA[r].get("rebote"))})
        valor = {s_: p["cantidad"] * float(cierres[s_].get(f, p["ppc"])) for s_, p in pos.items()}
        total = efectivo + sum(valor.values())
        posiciones = {s_: {**p, "valor": valor[s_]} for s_, p in pos.items()}
        for o in P.decidir(senales, posiciones, efectivo, total, ctrl, op, k, set(), 0, 0, {}, str(f.date())):
            if o["lado"] == "venta":
                p = pos[o["simbolo"]]
                cant = min(o["cantidad"], p["cantidad"])
                efectivo += cant * o["precio"] * (1 - k)
                ops.append({"simbolo": o["simbolo"], "regla": p["regla"], "desde": p["fecha"], "hasta": str(sig.date()),
                            "resultado_pct": round(o["neta"], 2), "motivo": o["motivo"],
                            "plata": cant * (o["precio"] * (1 - k) - p["ppc"] * (1 + k))})
                p["cantidad"] -= cant
                if str(o["motivo"]).startswith("tramo_"):
                    p["tramos"] = p.get("tramos", 0) + 1
                if p["cantidad"] <= 0:
                    pos.pop(o["simbolo"])
            else:
                efectivo -= o["monto"]
                p = pos.get(o["simbolo"])
                cant = o["cantidad"] + (p["cantidad"] if p else 0)
                ppc = ((p["cantidad"] * p["ppc"] if p else 0) + o["cantidad"] * o["precio"]) / cant
                ppc_usd = None
                if mep:
                    pu = o["precio"] / mep(sig)
                    ppc_usd = ((p["cantidad"] * p.get("ppc_usd", pu) if p else 0) + o["cantidad"] * pu) / cant
                pos[o["simbolo"]] = {"cantidad": cant, "ppc": ppc, "regla": o["regla"], "h": o.get("horizonte") or 40,
                                     "ruedas": 0, "fecha": str(sig.date()), "tramos": 0, "ppc_usd": ppc_usd}
        for p in pos.values():
            p["ruedas"] += 1
        curva.append((str(sig.date()), efectivo + sum(p["cantidad"] * float(cierres[s_].get(sig, p["ppc"])) * (1 - k)
                                                      for s_, p in pos.items())))
    if not curva:
        return {"error": "sin días para operar"}
    final = curva[-1][1]
    serie = pd.Series([v for _, v in curva])
    caida = float(((serie / serie.cummax()) - 1).min() * 100)
    cau = None
    if ref is not None:
        try:
            cau = ref.caucion_acumulada(date.fromisoformat(curva[0][0]), date.fromisoformat(curva[-1][0]))
        except Exception:  # noqa: BLE001
            _log.debug("ignorado en piloto_historia.py:194", exc_info=True)
            cau = None
    por_regla = {}
    for x in ops:
        por_regla.setdefault(x["regla"], []).append(x["resultado_pct"])
    abiertas_perdiendo = [s_ for s_, p in pos.items()
                          if float(cierres[s_].iloc[-1]) * (1 - k) < p["ppc"] * (1 + k)]
    return {
        "desde": curva[0][0], "hasta": curva[-1][0], "capital": capital, "final": round(final),
        "resultado_pct": round((final / capital - 1) * 100, 2),
        "caucion_pct": round(cau, 2) if cau is not None else None,
        "peor_caida_pct": round(caida, 2), "take_profit": tp,
        "operaciones": len(ops), "ganadoras": sum(1 for x in ops if x["resultado_pct"] > 0),
        "promedio_pct": round(float(np.mean([x["resultado_pct"] for x in ops])), 2) if ops else None,
        "abiertas_al_final": len(pos), "abiertas_perdiendo": abiertas_perdiendo,
        "por_regla": {r: {"n": len(v), "promedio_pct": round(float(np.mean(v)), 2), "ganadoras": sum(1 for x in v if x > 0)}
                      for r, v in por_regla.items()},
        "curva": curva[::5] + [curva[-1]],
        "ultimas": ops[-8:],
    }


# formas de vender que se comparan cada semana (la base es "todo al objetivo de ganancia de tu config")
ESCALONADOS = {
    "mitad +10%, resto +20%": {"tramos": [[10, 0.5], [20, 1.0]], "trailing_pts": 999},
    "mitad +10%, resto hasta que se da vuelta": {"tramos": [[10, 0.5]], "trailing_pts": 3},
    "1/3 +5%, mitad +10%, resto hasta que se da vuelta": {"tramos": [[5, 0.34], [10, 0.5]], "trailing_pts": 5},
}


# parámetros que el entrenamiento ajusta solo, uno por vez (valores candidatos y cuánto tiene que mejorar para cambiar:
# así no salta de un valor a otro por ruido). El tope por sector pide más porque preferís estar diversificado.
AJUSTABLES = [
    ("tope_titulo_pct", (10, 15, 20), 3.0),
    ("una_accion_hasta_pct", (0, 20, 30), 3.0),
    ("max_sector_pct", (30, 40, 50, 1000), 5.0),
    ("venta_min_pct", (3, 5, 7), 3.0),
    ("promediar_tope_pct", (15, 20), 3.0),
    ("max_trabado_pct", (50, 1000), 3.0),
    ("tamano_confianza", (0, 1), 3.0),
]


def _mitades(r: dict, mitad_txt: str) -> tuple[float, float]:
    v_mitad = next((v for d, v in r["curva"] if d >= mitad_txt), r["final"])
    return (v_mitad / r["capital"] - 1) * 100, (r["final"] / v_mitad - 1) * 100


def entrenar(panel: pd.DataFrame, cfg: dict, k: float, ref=None) -> dict:
    """Ajusta el piloto con el pasado (sin mirar el futuro): primero la forma de vender, después cada parámetro de
    AJUSTABLES, uno por vez. Puntaje de cada opción = su PEOR mitad del período (tiene que andar en los dos momentos).
    Un parámetro solo cambia si mejora ese puntaje por un margen claro; si no, queda el que estaba."""
    preparados = E.preparar(panel)
    T = _tabla(preparados, cfg)
    fechas = sorted(T.fecha.unique())
    inicio = pd.Timestamp(fechas[260])
    mitad_txt = str(pd.Timestamp(fechas[260 + (len(fechas) - 260) // 2]).date())
    tp_cfg = cfg["reglas"]["resultado_posicion"]["take_profit_pct"]
    op0 = P.opciones(cfg)
    ajustes = {nombre: op0[nombre] for nombre, _, _ in AJUSTABLES}
    cache = {}

    def probar(venta: dict, aj: dict) -> dict:
        clave = json.dumps([venta, aj], sort_keys=True)
        if clave not in cache:
            extra = {**aj, **({"escalonado": True, "tramos": venta["tramos"], "trailing_pts": venta["trailing_pts"]}
                              if venta["tipo"] == "escalonado" else {"escalonado": False})}
            c = {**cfg, "piloto": {**(cfg.get("piloto") or {}), **extra}}
            r = repasar(panel, c, k, take_profit=venta.get("take_profit", tp_cfg), preparados=preparados, T=T,
                        desde=inicio, ref=ref, capital=float(op0.get("capital_entrenamiento") or 1_000_000))
            if "error" not in r:
                p1, p2 = _mitades(r, mitad_txt)
                r = {**r, "primera": p1, "segunda": p2, "puntaje": min(p1, p2)}
            cache[clave] = r
        return cache[clave]

    # 1) forma de vender
    ventas = {f"todo a +{tp}%": {"tipo": "objetivo", "take_profit": tp} for tp in sorted(set(OBJETIVOS) | {tp_cfg})}
    ventas.update({f"por partes: {n}": {"tipo": "escalonado", **e_} for n, e_ in ESCALONADOS.items()})
    prueba = {}
    for nombre, venta in ventas.items():
        r = probar(venta, ajustes)
        if "error" in r:
            return r
        prueba[nombre] = r
    elegido = max(prueba, key=lambda t: prueba[t]["puntaje"])
    venta = ventas[elegido]

    # 2) cada parámetro, uno por vez, con la forma de vender elegida
    cambios = {}
    for nombre, opciones_, margen in AJUSTABLES:
        actual = probar(venta, ajustes)
        mejor_v, mejor_r = ajustes[nombre], actual
        for v in opciones_:
            r = probar(venta, {**ajustes, nombre: v})
            if "error" not in r and r["puntaje"] > mejor_r["puntaje"] + (margen if v != ajustes[nombre] else 0):
                mejor_v, mejor_r = v, r
        if mejor_v != ajustes[nombre]:
            cambios[nombre] = {"antes": ajustes[nombre], "ahora": mejor_v,
                               "puntaje_antes": round(actual["puntaje"], 1), "puntaje_ahora": round(mejor_r["puntaje"], 1)}
            ajustes[nombre] = mejor_v
    r = probar(venta, ajustes)
    # lo normal por semana (para el control en vivo): la curva viene cada 5 ruedas
    vs = [v for _, v in r["curva"][:-1]]
    sem = [(b / a - 1) * 100 for a, b in zip(vs, vs[1:]) if a]
    esp = sum(sem) / len(sem) if sem else None
    desv = (sum((x - esp) ** 2 for x in sem) / max(1, len(sem) - 1)) ** 0.5 if sem else None
    minimo = int(op0["min_cerradas_para_juzgar"])
    pierden = {g: v["promedio_pct"] for g, v in r["por_regla"].items()
               if g not in ("pedido", "plazo_cumplido", "take_profit") and v["n"] >= minimo and v["promedio_pct"] < 0}
    return {**{k_: v_ for k_, v_ in r.items() if k_ not in ("primera", "segunda", "puntaje")},
            "fecha": date.today().isoformat(), "venta_elegida": {"nombre": elegido, **venta},
            "take_profit_elegido": venta.get("take_profit"), "ajustes": ajustes, "cambios": cambios,
            "esperado_semana_pct": round(esp, 3) if esp is not None else None,
            "desvio_semana_pct": round(desv, 3) if desv is not None else None,
            "estrategias_probadas": {t: {"total": round(v["resultado_pct"], 2), "primera_mitad": round(v["primera"], 2),
                                         "segunda_mitad": round(v["segunda"], 2)} for t, v in prueba.items()},
            "reglas_que_pierden": pierden}


NOMBRES = {"max_sector_pct": "tope por sector", "venta_min_pct": "ganancia mínima por venta",
           "promediar_tope_pct": "tope al promediar a la baja", "max_trabado_pct": "freno por plata trabada",
           "tamano_confianza": "tamaño según confianza"}


def texto_cambios(e: dict) -> str | None:
    """'Ajustes nuevos: tope por sector 30% → 40%; …' (o None si el entrenamiento no cambió nada)."""
    def v(x, n=""):
        if n == "tamano_confianza":
            return "prendido" if x else "apagado"
        return "sin tope" if x >= 1000 else f"{x}%"
    if not e or not e.get("cambios"):
        return None
    return "Ajustes nuevos: " + "; ".join(f"{NOMBRES.get(n, n)} {v(c['antes'], n)} → {v(c['ahora'], n)}"
                                         for n, c in e["cambios"].items()) + "."


def texto(e: dict) -> list[str]:
    """Resumen corto, en castellano, para Telegram."""
    if not e or "error" in e:
        return []
    def p(x):
        return (f"{x:+.1f}%").replace(".", ",")
    L = [f"🧠 Entrenado con el pasado ({e['desde'][:7]} a {e['hasta'][:7]}, sin mirar el futuro): con "
         f"{P.plata(e['capital'])} habría terminado en {P.plata(e['final'])} ({p(e['resultado_pct'])})"
         + (f", contra {p(e['caucion_pct'])} de la caución" if e.get("caucion_pct") is not None else "") + "."]
    if e["operaciones"]:
        L.append(f"{e['operaciones']} operaciones cerradas, {e['ganadoras']} ganadoras, promedio {p(e['promedio_pct'])} neto · "
                 f"peor caída en el camino {p(e['peor_caida_pct'])}.")
    if e.get("abiertas_perdiendo"):
        L.append(f"Al final quedaban {len(e['abiertas_perdiendo'])} posiciones abajo esperando (no vende en pérdida): "
                 + ", ".join(e["abiertas_perdiendo"][:6]) + ".")
    if e.get("venta_elegida"):
        L.append(f"Forma de vender que mejor anduvo: {e['venta_elegida']['nombre']} "
                 f"(probó {len(e.get('estrategias_probadas') or {})} y se queda con la que gana en las dos mitades del pasado).")
    linea = texto_cambios(e)
    if linea:
        L.append(linea)
    if e.get("reglas_que_pierden"):
        L.append("Reglas que no usa porque operadas día por día perdían: " + ", ".join(e["reglas_que_pierden"]) + ".")
    return L
