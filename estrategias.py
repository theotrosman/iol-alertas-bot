"""
Reglas de compra/venta + backtest con datos reales y prueba ciega.

La MISMA función decide las señales en vivo y en el backtest: lo que se prueba es exactamente
lo que después te llega por mail.

Backtest:
  - ~3 años de precios diarios de dos grupos: acciones argentinas y CEDEARs (los que se operan todos los días).
  - Cada vez que una regla se dispara se simula comprar al cierre y vender H ruedas después.
  - Se descuentan tus comisiones reales (ida y vuelta) + deslizamiento por spread.
  - Se compara contra "entrar cualquier día" en el mismo grupo.
  - Datos separados en dos partes:
        SELECCIÓN  (hasta 'corte_seleccion')  → donde se elige qué reglas sirven
        PRUEBA CIEGA (después del corte)       → datos que la selección nunca vio
    Una regla se activa solo si gana plata en las DOS partes (y no es casualidad estadística).
  - Las señales de la misma semana cuentan como una sola (si cae todo el mercado, 15 señales
    juntas no son 15 pruebas independientes).

Uso:
    .venv/bin/python estrategias.py     # corre el backtest y guarda datos/backtest.json
"""
from __future__ import annotations

import logging

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

_log = logging.getLogger(__name__)

BASE = Path(__file__).resolve().parent
DATOS = BASE / "datos"


# ------------------------------------------------------------------ indicadores
def _rsi(c: pd.Series, n: int = 14) -> pd.Series:
    d = c.diff()
    g = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    p = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + g / p.replace(0, np.nan))


def indicadores(g: pd.DataFrame) -> pd.DataFrame:
    """g: columnas o,h,l,c,v indexadas por fecha (una sola acción, ordenada)."""
    d = g.copy()
    c = d.c
    d["rsi"] = _rsi(c)
    for n in (20, 50, 200):
        d[f"sma{n}"] = c.rolling(n, min_periods=n if n < 200 else 150).mean()
    d["max60_prev"] = c.shift(1).rolling(60).max()
    d["max252"] = c.rolling(252, min_periods=150).max()
    d["vol20"] = d.v.rolling(20).mean()
    d["monto20"] = (d.c * d.v).rolling(20).mean()
    r = np.log(c).diff()
    d["volat60"] = r.rolling(60).std()
    d["ret5"] = np.log(c / c.shift(5))
    d["ret10"] = c / c.shift(10) - 1
    d["dd60"] = c / c.rolling(60).max() - 1
    # rango normal de la semana (8 de cada 10 semanas), calculado con datos hasta AYER
    sig = r.rolling(60).std().shift(1)
    d["rango_min"] = c.shift(1) * np.exp(-1.2816 * sig * np.sqrt(5))
    d["rango_max"] = c.shift(1) * np.exp(1.2816 * sig * np.sqrt(5))
    d["mom126"] = np.log(c / c.shift(126))
    d["mom252_21"] = np.log(c.shift(21) / c.shift(252))
    d["_r"] = r
    return d


def preparar(panel: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Indicadores por título + rankings dentro de su grupo + estado del mercado de su grupo."""
    partes = []
    for sim, g in panel.groupby("simbolo"):
        gg = g.set_index("fecha").sort_index()
        d = indicadores(gg[["o", "h", "l", "c", "v"]].astype(float))
        d["simbolo"], d["grupo"] = sim, gg["grupo"].iloc[-1] if "grupo" in gg else "acciones"
        partes.append(d)
    if not partes:
        return {}
    X = pd.concat(partes).rename_axis("fecha").reset_index()
    liq = X.monto20 > 0
    for col, nombre in (("mom126", "rk_mom126"), ("mom252_21", "rk_mom12"), ("ret5", "rk_ret5"),
                        ("volat60", "rk_volat")):
        X[nombre] = X[liq].groupby(["grupo", "fecha"])[col].rank(pct=True)
    # "mercado" de cada grupo: promedio simple de sus títulos
    mk = X.groupby(["grupo", "fecha"])["_r"].mean().rename("_m").reset_index()
    mk["indice"] = mk.groupby("grupo")["_m"].transform(lambda s: s.fillna(0).cumsum())
    mk["mkt_up"] = mk.indice > mk.groupby("grupo")["indice"].transform(lambda s: s.rolling(200, min_periods=120).mean())
    X = X.merge(mk[["grupo", "fecha", "mkt_up"]], on=["grupo", "fecha"], how="left")
    return {sim: g.set_index("fecha").sort_index() for sim, g in X.groupby("simbolo")}


# ------------------------------------------------------------------ reglas
# Cada regla devuelve True el día en que se DISPARA (evento), no mientras dura la condición.
def _arriba(a, b):
    return (a > b) & (a.shift(1) <= b.shift(1))


def _abajo(a, b):
    return (a < b) & (a.shift(1) >= b.shift(1))


def _cte(d, x):
    return pd.Series(x, index=d.index)


def _entra(cond: pd.Series) -> pd.Series:
    cond = cond.fillna(False).astype(bool)
    return cond & ~cond.shift(1, fill_value=False)


REGLAS_COMPRA = {
    # --- reglas "clásicas" (ya probadas antes)
    "entra_sobreventa": {"nombre": "Entró en sobreventa (RSI cruzó abajo de 30)", "rebote": True,
                         "explica": "cayó mucho y muy rápido; a veces rebota",
                         "f": lambda d: _abajo(d.rsi, _cte(d, 30))},
    "sale_sobreventa": {"nombre": "Salió de sobreventa (RSI volvió a pasar 30)", "rebote": True,
                        "explica": "venía de caer fuerte y empezó a recuperarse",
                        "f": lambda d: _arriba(d.rsi, _cte(d, 30))},
    "cruce_alcista": {"nombre": "Cruce alcista de medias (20 sobre 50)",
                      "explica": "su promedio del último mes pasó arriba del de 2,5 meses",
                      "f": lambda d: _arriba(d.sma20, d.sma50)},
    "ruptura_maximos": {"nombre": "Rompió su máximo de 3 meses con volumen",
                        "explica": "superó el precio más alto de los últimos 3 meses con mucho volumen",
                        "f": lambda d: _arriba(d.c, d.max60_prev) & (d.v > 1.5 * d.vol20)},
    # --- reglas nuevas, con fundamento conocido en finanzas
    "momentum_6m": {"nombre": "Entró al 20% con más impulso de los últimos 6 meses",
                    "explica": "es de las que más subieron en 6 meses dentro de su grupo y sigue en tendencia alcista; "
                               "las acciones con impulso suelen seguir subiendo un tiempo",
                    "f": lambda d: _entra((d.rk_mom126 >= 0.8) & (d.c > d.sma200))},
    "momentum_12m": {"nombre": "Entró al 20% con más impulso del último año",
                     "explica": "es de las que más subieron en 12 meses (sin contar el último mes) dentro de su grupo",
                     "f": lambda d: _entra((d.rk_mom12 >= 0.8) & (d.c > d.sma200))},
    "cruce_dorado": {"nombre": "Cruce dorado (media de 50 sobre la de 200)",
                     "explica": "su tendencia de mediano plazo pasó arriba de la de largo plazo",
                     "f": lambda d: _arriba(d.sma50, d.sma200)},
    "pullback_tendencia": {"nombre": "Baja hasta su promedio de 50 días dentro de una tendencia alcista",
                           "explica": "viene en tendencia alcista y retrocedió hasta su promedio de 2,5 meses, "
                                      "donde suele encontrar apoyo",
                           "f": lambda d: _abajo(d.c, d.sma50 * 1.01) & (d.sma50 > d.sma200) & (d.c > d.sma200)},
    "sobreventa_mercado_alcista": {"nombre": "Sobreventa con el mercado en alza", "rebote": True,
                                   "explica": "cayó fuerte (RSI < 30) pero su mercado está en tendencia alcista, "
                                              "así que la caída es más probable que sea pasajera",
                                   "f": lambda d: _abajo(d.rsi, _cte(d, 30)) & d.mkt_up.fillna(False).astype(bool)},
    "rebote_semanal": {"nombre": "De las que más cayeron en la semana, con mercado en alza", "rebote": True,
                       "explica": "está entre el 10% que más cayó en la semana dentro de su grupo y el mercado viene bien; "
                                  "en acciones líquidas esas caídas cortas suelen corregirse",
                       "f": lambda d: _entra((d.rk_ret5 <= 0.1) & d.mkt_up.fillna(False).astype(bool))},
    "baja_volatilidad": {"nombre": "Entre las más estables de su grupo y en tendencia alcista",
                         "explica": "es de las que menos se mueven de su grupo y está en tendencia alcista; "
                                    "las acciones tranquilas suelen rendir mejor de lo que parece",
                         "f": lambda d: _entra((d.rk_volat <= 0.2) & (d.c > d.sma200) & (d.sma50 > d.sma200))},
    # --- "bajó bastante y suele rebotar"
    "caida_fuerte_10d": {"nombre": "Cayó más de 15% en 2 semanas", "rebote": True,
                         "explica": "bajó más de 15% en las últimas 10 ruedas",
                         "f": lambda d: _entra(d.ret10 <= -0.15)},
    "caida_desde_maximo": {"nombre": "Cayó más de 20% desde su máximo de 3 meses y está sobrevendida", "rebote": True,
                           "explica": "está más de 20% abajo de su máximo de los últimos 3 meses y con RSI bajo 30",
                           "f": lambda d: _entra((d.dd60 <= -0.20) & (d.rsi < 30))},
    "toca_minimo_rango": {"nombre": "Tocó el mínimo de su rango normal", "rebote": True,
                          "explica": "bajó hasta el piso de lo que suele moverse en una semana",
                          "f": lambda d: _abajo(d.c, d.rango_min)},
    "maximo_anual": {"nombre": "Tocó un máximo de 12 meses",
                     "explica": "llegó a su precio más alto del último año; los máximos suelen atraer más compras",
                     "f": lambda d: _arriba(d.c, d.max252.shift(1)) & (d.c > d.sma200)},
}

# Reglas CANDIDATAS (pensadas para acciones argentinas): solo se miran con `python estrategias.py --solo-ver`.
# No afectan las alertas. Si alguna pasa selección + prueba ciega, se pasa a REGLAS_COMPRA y el backtest la activa sola.
REGLAS_CANDIDATAS = {
    "giro_mercado_alcista": {"nombre": "Su mercado volvió a tendencia alcista",
                             "explica": "el promedio de su grupo pasó arriba de su tendencia de 10 meses",
                             "f": lambda d: _entra(d.mkt_up.fillna(False).astype(bool))},
    "impulso_mercado_alcista": {"nombre": "De las que más subieron en 6 meses, con el mercado en alza",
                                "explica": "está entre el 20% con más impulso de su grupo y su mercado viene bien",
                                "f": lambda d: _entra((d.rk_mom126 >= 0.8) & d.mkt_up.fillna(False).astype(bool))},
    "acumulacion": {"nombre": "Subió fuerte con mucho volumen, en tendencia",
                    "explica": "subió más de 3% en el día con el doble de volumen de lo normal y está arriba de su promedio de 50",
                    "f": lambda d: (d.c / d.c.shift(1) - 1 > 0.03) & (d.v > 2 * d.vol20) & (d.c > d.sma50)},
    "ruptura_rango_mercado": {"nombre": "Rompió el techo de su rango con el mercado en alza",
                              "explica": "superó lo que suele moverse en una semana y su mercado viene bien",
                              "f": lambda d: _arriba(d.c, d.rango_max) & d.mkt_up.fillna(False).astype(bool)},
    "dip_en_tendencia": {"nombre": "Cayó fuerte dentro de una tendencia alcista", "rebote": True,
                         "explica": "RSI bajo 30 pero sigue arriba de su promedio de 200 días",
                         "f": lambda d: _abajo(d.rsi, _cte(d, 30)) & (d.c > d.sma200)},
    "sale_del_pozo": {"nombre": "Recupera su promedio de 50 después de caer más de 30%",
                      "explica": "venía más de 30% abajo de su máximo del año y volvió a pasar su promedio de 50 días",
                      "f": lambda d: _arriba(d.c, d.sma50) & (d.c / d.max252 - 1 <= -0.30)},
}

REGLAS_VENTA = {
    "toca_maximo_rango": {"nombre": "Tocó el máximo de su rango normal",
                          "explica": "subió hasta el techo de lo que suele moverse en una semana",
                          "f": lambda d: _arriba(d.c, d.rango_max)},
    "entra_sobrecompra": {"nombre": "Entró en sobrecompra (RSI cruzó arriba de 70)",
                          "explica": "subió mucho y muy rápido; a veces corrige",
                          "f": lambda d: _arriba(d.rsi, _cte(d, 70))},
    "sale_sobrecompra": {"nombre": "Salió de sobrecompra (RSI volvió abajo de 70)",
                         "explica": "venía subiendo fuerte y empezó a aflojar",
                         "f": lambda d: _abajo(d.rsi, _cte(d, 70))},
    "cruce_bajista": {"nombre": "Cruce bajista de medias (20 bajo 50)",
                      "explica": "su promedio del último mes quedó abajo del de 2,5 meses",
                      "f": lambda d: _abajo(d.sma20, d.sma50)},
    "pierde_sma200": {"nombre": "Perdió su promedio de 200 días",
                      "explica": "cerró abajo de su promedio de 10 meses: su tendencia de largo plazo se dio vuelta",
                      "f": lambda d: _abajo(d.c, d.sma200)},
    "pierde_momentum": {"nombre": "Salió del grupo con más impulso",
                        "explica": "dejó de estar entre las que más subieron en 6 meses dentro de su grupo",
                        "f": lambda d: _entra(d.rk_mom126 < 0.5) & (d.rk_mom126.shift(1) >= 0.5)},
}


# Reglas que combinan una caída/rebote con el TONO DE LAS NOTICIAS de ese día. Se prueban con el historial que
# el sistema guarda cada día (registro/noticias_historial.csv); hasta que haya suficiente historia quedan apagadas.
BASE_REBOTE = ["entra_sobreventa", "sale_sobreventa", "caida_fuerte_10d", "caida_desde_maximo"]
REGLAS_NOTICIAS = {
    "rebote_noticias_ok": {"nombre": "Bajó bastante y las noticias no son malas", "rebote": True,
                           "explica": "cayó fuerte pero las noticias de esos días no son negativas: la caída parece del mercado, no de la empresa",
                           "cond": lambda p: p > -0.35},
    "rebote_noticias_malas": {"nombre": "Bajó bastante con noticias malas", "rebote": True,
                              "explica": "cayó fuerte y las noticias de esos días son negativas",
                              "cond": lambda p: p <= -0.35},
}
MIN_DIAS_NOTICIAS = 60


def historial_noticias() -> pd.DataFrame | None:
    p = BASE / "registro" / "noticias_historial.csv"
    if not p.exists():
        return None
    h = pd.read_csv(p, parse_dates=["fecha"])
    return h if h.fecha.nunique() >= MIN_DIAS_NOTICIAS else None


def disparos(d: pd.DataFrame, reglas: dict) -> pd.DataFrame:
    out = {}
    for k, r in reglas.items():
        try:
            out[k] = r["f"](d).fillna(False).astype(bool)
        except Exception:  # noqa: BLE001 (le falta una columna, p. ej. sin historia suficiente)
            _log.debug("ignorado en estrategias.py:239", exc_info=True)
            out[k] = pd.Series(False, index=d.index)
    return pd.DataFrame(out, index=d.index)


# ------------------------------------------------------------------ backtest
def costo_total_log(cfg: dict) -> float:
    c = cfg["comisiones"]
    k = (c["comision_pct"] + c["derechos_mercado_pct"]) / 100 * (1 + c["iva_pct"] / 100)
    desl = cfg["realismo"]["deslizamiento_pct"] / 100
    return math.log((1 + k + desl) / (1 - k - desl))


def _stats(r: pd.Series, fechas: pd.Series) -> dict:
    """r ya neto. t calculado con promedios semanales (señales de la misma semana = 1 observación)."""
    if len(r) == 0:
        return {"n": 0, "semanas": 0, "media": 0.0, "gana": 0.0, "t": 0.0}
    sem = r.groupby(fechas.dt.to_period("W")).mean()
    t = float(sem.mean() / sem.std() * math.sqrt(len(sem))) if len(sem) > 2 and sem.std() > 0 else 0.0
    return {"n": int(len(r)), "semanas": int(len(sem)), "media": float(r.mean()),
            "gana": float((r > 0).mean()), "t": t}


def backtest(panel: pd.DataFrame, cfg: dict) -> dict:
    rc = cfg["realismo"]
    costo = costo_total_log(cfg)
    corte = pd.Timestamp(rc["corte_seleccion"])
    hs = rc["horizontes"]
    preparados = preparar(panel)
    filas = []
    for sim, d in preparados.items():
        if len(d) < 260:
            continue
        base = pd.DataFrame({"fecha": d.index, "simbolo": sim, "grupo": d.grupo.values,
                             "liq": (d.monto20 >= rc["monto_minimo_diario"]).values,
                             **{f"f{h}": np.log(d.c.shift(-h) / d.c).values for h in hs}})
        for k, v in disparos(d, REGLAS_COMPRA).items():
            base["C_" + k] = v.values
        for k, v in disparos(d, REGLAS_VENTA).items():
            base["V_" + k] = v.values
        filas.append(base)
    T = pd.concat(filas, ignore_index=True)
    T = T[T.liq]

    # ---- reglas con noticias (solo en los días que tienen historial de noticias)
    hist = historial_noticias()
    if hist is not None:
        T = T.merge(hist[["fecha", "simbolo", "puntaje"]], on=["fecha", "simbolo"], how="left")
        base = T[[f"C_{b}" for b in BASE_REBOTE]].any(axis=1) & T.puntaje.notna()
        for k_, r_ in REGLAS_NOTICIAS.items():
            T["C_" + k_] = base & T.puntaje.fillna(0).map(r_["cond"])
        corte_n = hist.fecha.sort_values().iloc[len(hist) // 2]

    res = {"costo_ida_vuelta_pct": round((math.exp(costo) - 1) * 100, 2), "corte_seleccion": str(corte.date()),
           "grupos": {}}
    for grupo, G in T.groupby("grupo"):
        R = {"acciones": int(G.simbolo.nunique()), "compra": {}, "venta": {}, "base": {}}
        R["periodo"] = [str(G.fecha.min().date()), str(G.dropna(subset=[f"f{max(hs)}"]).fecha.max().date())]
        for h in hs:
            Gh = G.dropna(subset=[f"f{h}"])
            R["base"][h] = {"sel": float(Gh[Gh.fecha < corte][f"f{h}"].mean()),
                            "ciega": float(Gh[Gh.fecha >= corte][f"f{h}"].mean())}
        for lado, reglas, pref in (("compra", {**REGLAS_COMPRA, **(REGLAS_NOTICIAS if hist is not None else {})}, "C_"),
                                   ("venta", REGLAS_VENTA, "V_")):
            for k in reglas:
                R[lado][k] = {}
                for h in hs:
                    sub = G[G[pref + k]].dropna(subset=[f"f{h}"])
                    c_ = corte_n if k in REGLAS_NOTICIAS else corte  # las de noticias se parten en su propio período
                    sel, cie = sub[sub.fecha < c_], sub[sub.fecha >= c_]
                    if lado == "compra":
                        ss = _stats(sel[f"f{h}"] - costo, sel.fecha)
                        sc = _stats(cie[f"f{h}"] - costo, cie.fecha)
                        ex_s = ss["media"] + costo - R["base"][h]["sel"]
                        ex_c = sc["media"] + costo - R["base"][h]["ciega"]
                        ok = (ss["n"] >= rc["min_operaciones"] and ss["media"] > 0 and ex_s > 0
                              and ss["t"] > rc["t_minimo"]
                              and sc["n"] >= rc["min_operaciones_ciega"] and sc["media"] > 0 and ex_c > 0)
                    else:  # venta: sirve si DESPUÉS a la acción le fue peor que al resto de su grupo
                        ss = _stats(sel[f"f{h}"] - R["base"][h]["sel"], sel.fecha)
                        sc = _stats(cie[f"f{h}"] - R["base"][h]["ciega"], cie.fecha)
                        ex_s, ex_c = ss["media"], sc["media"]
                        ok = (ss["n"] >= rc["min_operaciones"] and ex_s < 0 and ss["t"] < -rc["t_minimo"]
                              and sc["n"] >= rc["min_operaciones_ciega"] and ex_c < 0)
                    R[lado][k][h] = {"sel": ss, "ciega": sc, "exceso_sel": ex_s, "exceso_ciega": ex_c, "ok": bool(ok)}
                buenos = [h for h in hs if R[lado][k][h]["ok"]]
                if buenos:
                    clave = (lambda h: R[lado][k][h]["sel"]["media"]) if lado == "compra" \
                        else (lambda h: -R[lado][k][h]["exceso_sel"])
                    R[lado][k]["mejor"] = max(buenos, key=clave)
                else:
                    R[lado][k]["mejor"] = None
        res["grupos"][grupo] = R
    return res


def cargar_backtest() -> dict | None:
    p = DATOS / "backtest.json"
    if not p.exists():
        return None
    res = json.loads(p.read_text())
    if "grupos" not in res:
        return None  # formato viejo
    for R in res["grupos"].values():
        R["base"] = {int(h): v for h, v in R["base"].items()}
        for lado in ("compra", "venta"):
            for k, porh in R[lado].items():
                R[lado][k] = {(int(h) if h.isdigit() else h): v for h, v in porh.items()}
    return res


def imprimir(res: dict) -> None:
    print(f"\nCosto ida y vuelta {res['costo_ida_vuelta_pct']}% · selección hasta {res['corte_seleccion']}, "
          f"prueba ciega después")
    for grupo, R in res["grupos"].items():
        hs = sorted(R["base"])
        print(f"\n=== {grupo.upper()} ({R['acciones']} títulos, {R['periodo'][0]} → {R['periodo'][1]}) ===")
        print("Entrar cualquier día (bruto): " + ", ".join(
            f"{h}d sel {R['base'][h]['sel'] * 100:+.1f}% / ciega {R['base'][h]['ciega'] * 100:+.1f}%" for h in hs))
        print("COMPRA — neto de costos: selección | prueba ciega")
        for k, porh in R["compra"].items():
            partes = [f"{h}d {porh[h]['sel']['media'] * 100:+5.1f}% (n{porh[h]['sel']['n']},t{porh[h]['sel']['t']:+.1f}) | "
                      f"{porh[h]['ciega']['media'] * 100:+5.1f}% (n{porh[h]['ciega']['n']}){' ✅' if porh[h]['ok'] else ''}"
                      for h in hs]
            print(f"  {k:27s} " + "  ·  ".join(partes))
        print("VENTA — cómo le fue después vs. su grupo (negativo = vender sirvió): selección | ciega")
        for k, porh in R["venta"].items():
            partes = [f"{h}d {porh[h]['exceso_sel'] * 100:+5.1f}% (t{porh[h]['sel']['t']:+.1f}) | "
                      f"{porh[h]['exceso_ciega'] * 100:+5.1f}%{' ✅' if porh[h]['ok'] else ''}" for h in hs]
            print(f"  {k:27s} " + "  ·  ".join(partes))


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(BASE))
    solo_ver = "--solo-ver" in sys.argv  # prueba las candidatas y un plazo de 6 meses, SIN guardar nada
    import iol_alertas as m
    m.cargar_env(BASE / ".env")
    cfg = json.loads((BASE / "config.json").read_text())
    iol = m.IOL(m.env("IOL_USER"), m.env("IOL_PASS"))
    m.actualizar_comisiones(iol, cfg)
    panel = m.panel_completo(iol, cfg, [])
    if solo_ver:
        REGLAS_COMPRA.update(REGLAS_CANDIDATAS)
        cfg["realismo"]["horizontes"] = sorted(set(cfg["realismo"]["horizontes"]) | {120})
    res = backtest(panel, cfg)
    if not solo_ver:
        (DATOS / "backtest.json").write_text(json.dumps(res, indent=1, default=str))
    imprimir(res)
