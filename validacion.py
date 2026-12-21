"""
Validación honesta del piloto y Lasso sobre sus señales.

1. Dataset: cada señal de compra del pasado (CEDEARs líquidos) con lo que se sabía ESE día (indicadores, qué regla
   disparó, cómo venía el mercado) y lo que pasó después: retorno neto de comisiones a 20 ruedas.
2. Validación por ventanas (walk-forward con purga): el período se corta en bloques; cada bloque se prueba con un
   modelo entrenado SOLO con señales cuyo resultado ya se conocía antes de que empiece el bloque.
3. Tramo final intocable (el último 20%): no se usa para elegir nada; se mira una sola vez al final.
4. Se comparan:
     todas          → comprar cada señal
     sistema        → las reglas que elige hoy el sistema (mismo criterio que el backtest), walk-forward
     lasso          → solo las señales a las que el Lasso (regresión logística L1) les da más chance de ganar que el promedio
     sistema+lasso  → las del sistema que además aprueba el Lasso
   El filtro Lasso solo se recomienda si mejora al sistema en el promedio, en el peor bloque Y en el tramo intocable.

Uso:  python validacion.py [ruta a historia.pkl]   → imprime el informe y lo guarda en registro/validacion.json
"""
from __future__ import annotations

import json
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

import estrategias as E
import piloto_historia as H

BASE = Path(__file__).resolve().parent
H_ = 20            # horizonte de la etiqueta (ruedas)
BLOQUES = 5        # bloques de validación
INTOCABLE = 0.20   # última parte de la historia, guardada para el final
MIN_TRAIN = 300    # señales mínimas para entrenar

FEATURES = ["rsi", "d_sma20", "d_sma50", "d_sma200", "dd60", "ret5", "ret10", "volat60", "mom126", "mom252_21",
            "rk_mom126", "rk_mom12", "rk_ret5", "rk_volat", "mkt_up", "log_monto", "d_max252", "vol_rel"]


def dataset(panel: pd.DataFrame, cfg: dict) -> tuple[pd.DataFrame, list[str], pd.DataFrame]:
    """Señales de compra (una fila por título y día con alguna regla disparada) con features y resultado."""
    prep = E.preparar(panel)
    T = H._tabla(prep, cfg)
    costo = E.costo_total_log(cfg)
    reglas = [c for c in T.columns if c.startswith("C_")]
    S = T[T.grupo.eq("cedears") & T[reglas].any(axis=1)].copy()
    ind = pd.concat([d.assign(simbolo=s) for s, d in prep.items()]).reset_index()
    ind["d_sma20"], ind["d_sma50"], ind["d_sma200"] = (ind.c / ind.sma20 - 1, ind.c / ind.sma50 - 1, ind.c / ind.sma200 - 1)
    ind["d_max252"], ind["log_monto"] = ind.c / ind.max252 - 1, np.log1p(ind.monto20)
    ind["vol_rel"] = (ind.v / ind.vol20.replace(0, np.nan)).clip(0, 10)
    ind["mkt_up"] = ind.mkt_up.astype(float)
    S = S.merge(ind[["fecha", "simbolo", *FEATURES]], on=["fecha", "simbolo"], how="left")
    S["neto"] = np.expm1(S[f"f{H_}"] - costo)          # retorno neto de comisiones, en proporción
    S["gana"] = (S.neto > 0).astype(int)
    S["fin"] = pd.to_datetime(S[f"fin{H_}"])
    S = S.dropna(subset=[f"f{H_}", "fin"]).sort_values("fecha").reset_index(drop=True)
    S[FEATURES] = S[FEATURES].replace([np.inf, -np.inf], np.nan)
    for r in reglas:
        S[r] = S[r].astype(float)
    return S, reglas, T


def _lasso(train: pd.DataFrame, cols: list[str], semilla: int = 0):
    """Logística L1 con la fuerza elegida por validación temporal DENTRO del entrenamiento."""
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from sklearn.impute import SimpleImputer
    from sklearn.metrics import log_loss

    X, y = train[cols].replace([np.inf, -np.inf], np.nan), train.gana.values
    corte = int(len(train) * .7)
    fin_tr = train.fin.iloc[:corte]
    val = train.iloc[corte:]
    val = val[val.fecha > fin_tr.max()]  # purga: lo validado empieza después de que terminó lo entrenado
    mejor, mejor_c = 1e9, .05
    for C in (.005, .01, .02, .05, .1, .3):
        if len(val) < 50:
            break
        m = make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True), StandardScaler(),
                          LogisticRegression(penalty="l1", C=C, solver="liblinear", random_state=semilla))
        m.fit(X.iloc[:corte], y[:corte])
        ll = log_loss(val.gana, m.predict_proba(val[cols].replace([np.inf, -np.inf], np.nan))[:, 1], labels=[0, 1])
        if ll < mejor:
            mejor, mejor_c = ll, C
    m = make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True), StandardScaler(),
                      LogisticRegression(penalty="l1", C=mejor_c, solver="liblinear", random_state=semilla))
    m.fit(X, y)
    return m, mejor_c


def _metricas(x: pd.DataFrame) -> dict:
    if x.empty:
        return {"n": 0, "media_pct": None, "ganadoras_pct": None}
    return {"n": int(len(x)), "media_pct": round(float(x.neto.mean() * 100), 2),
            "ganadoras_pct": round(float(x.gana.mean() * 100), 1)}


def _evaluar(train: pd.DataFrame, test: pd.DataFrame, T: pd.DataFrame, cfg: dict, cols: list[str], reglas: list[str],
             desde: pd.Timestamp) -> tuple[dict, dict]:
    sel = H.elegir_reglas(T, desde, cfg).get("cedears", {}).get("compra", {})
    del_sistema = test[[c for c in reglas if c[2:] in sel]].any(axis=1) if sel else pd.Series(False, index=test.index)
    m, C = _lasso(train, cols)
    p = m.predict_proba(test[cols].replace([np.inf, -np.inf], np.nan))[:, 1]
    aprueba = p > train.gana.mean()
    coefs = dict(zip(cols, m[-1].coef_[0]))
    return ({"todas": _metricas(test), "sistema": _metricas(test[del_sistema]), "lasso": _metricas(test[aprueba]),
             "sistema+lasso": _metricas(test[del_sistema & aprueba])},
            {"C": C, "coefs": coefs, "reglas_sistema": sorted(sel)})


def validar(panel: pd.DataFrame, cfg: dict) -> dict:
    S, reglas, T = dataset(panel, cfg)
    cols = FEATURES + reglas
    fechas = np.array(sorted(S.fecha.unique()))
    corte_int = fechas[int(len(fechas) * (1 - INTOCABLE))]
    dev, final = S[S.fecha < corte_int], S[S.fecha >= corte_int]
    fd = np.array(sorted(dev.fecha.unique()))
    inicio = int(len(fd) * .35)                       # el primer tramo es solo para aprender
    limites = np.linspace(inicio, len(fd), BLOQUES + 1).astype(int)
    bloques, modelos = [], []
    for a, b in zip(limites[:-1], limites[1:]):
        desde, hasta = fd[a], fd[min(b, len(fd) - 1)]
        train = dev[dev.fin < desde]                   # purga: solo señales cuyo resultado ya se sabía
        test = dev[(dev.fecha >= desde) & (dev.fecha < hasta)]
        if len(train) < MIN_TRAIN or test.empty:
            continue
        met, mod = _evaluar(train, test, T, cfg, cols, reglas, pd.Timestamp(desde))
        bloques.append({"desde": str(pd.Timestamp(desde).date()), "hasta": str(pd.Timestamp(hasta).date()), **met})
        modelos.append(mod)

    def resumen(nombre):
        xs = [b[nombre]["media_pct"] or 0.0 for b in bloques]  # bloque sin señales = no operó = 0%
        return {"promedio_pct": round(float(np.mean(xs)), 2) if xs else None, "peor_bloque_pct": round(min(xs), 2) if xs else None,
                "bloques_positivos": sum(1 for x in xs if x > 0), "bloques": len(xs),
                "senales": sum(b[nombre]["n"] for b in bloques)}
    estrategias = {n: resumen(n) for n in ("todas", "sistema", "lasso", "sistema+lasso")}

    # qué features usa el Lasso de forma estable (no cero y con el mismo signo en la mayoría de los bloques)
    estab = {}
    for c in cols:
        v = np.array([m["coefs"][c] for m in modelos])
        if not len(v):
            continue
        nz = v != 0
        signo = np.sign(v[nz].sum()) if nz.any() else 0
        estab[c] = {"usada_en": f"{int(nz.sum())}/{len(v)}", "signo": "+" if signo > 0 else "-" if signo < 0 else "0",
                    "coef_medio": round(float(v.mean()), 4)}
    estables = {c: e for c, e in estab.items() if int(e["usada_en"].split("/")[0]) >= max(1, len(modelos) * .6)}

    # el tramo intocable, una sola vez, entrenando con todo lo anterior (purgado)
    train = dev[dev.fin < corte_int]
    met_final, mod_final = _evaluar(train, final, T, cfg, cols, reglas, pd.Timestamp(corte_int)) if len(train) >= MIN_TRAIN and len(final) else ({}, {})

    s, sl = estrategias["sistema"], estrategias["sistema+lasso"]
    fs, fsl = (met_final.get("sistema") or {}), (met_final.get("sistema+lasso") or {})
    mejora = (s["promedio_pct"] is not None and sl["promedio_pct"] is not None and sl["promedio_pct"] > s["promedio_pct"]
              and sl["peor_bloque_pct"] >= s["peor_bloque_pct"]
              and fs.get("media_pct") is not None and fsl.get("media_pct") is not None and fsl["media_pct"] > fs["media_pct"]
              and fsl["n"] >= 20)
    return {
        "fecha": str(pd.Timestamp.now().date()), "horizonte_ruedas": H_, "senales": int(len(S)),
        "periodo": [str(pd.Timestamp(fechas[0]).date()), str(pd.Timestamp(fechas[-1]).date())],
        "intocable_desde": str(pd.Timestamp(corte_int).date()),
        "bloques": bloques, "estrategias": estrategias, "intocable": met_final,
        "features_estables": estables, "features_todas": estab,
        "modelo_final": {"C": mod_final.get("C"), "coefs": {c: round(float(v), 4) for c, v in (mod_final.get("coefs") or {}).items() if v}},
        "lasso_mejora_al_sistema": bool(mejora),
    }


def texto(r: dict) -> str:
    L = [f"Validación del piloto ({r['senales']} señales de CEDEARs, {r['periodo'][0]} a {r['periodo'][1]}, resultado neto a {r['horizonte_ruedas']} ruedas)",
         f"Tramo intocable desde {r['intocable_desde']}.", "", "Por bloque (promedio neto por señal, % ganadoras, cuántas):"]
    for b in r["bloques"]:
        L.append(f"  {b['desde']} → {b['hasta']}: " + " | ".join(
            f"{n} {b[n]['media_pct']:+.2f}% {b[n]['ganadoras_pct']:.0f}% n={b[n]['n']}" if b[n]["n"] else f"{n} —"
            for n in ("todas", "sistema", "lasso", "sistema+lasso")))
    L += ["", "Resumen de los bloques:"]
    for n, e in r["estrategias"].items():
        L.append(f"  {n:14s} promedio {e['promedio_pct']}% · peor bloque {e['peor_bloque_pct']}% · positivos {e['bloques_positivos']}/{e['bloques']} · {e['senales']} señales")
    L += ["", "Tramo intocable (mirado una sola vez):"]
    for n, e in (r["intocable"] or {}).items():
        L.append(f"  {n:14s} " + (f"{e['media_pct']:+.2f}% · {e['ganadoras_pct']:.0f}% ganadoras · n={e['n']}" if e["n"] else "sin señales"))
    L += ["", "Lo que el Lasso usa de forma estable (≥60% de los bloques):"]
    for c, e in sorted(r["features_estables"].items(), key=lambda x: -abs(x[1]["coef_medio"])):
        L.append(f"  {c:16s} signo {e['signo']} · en {e['usada_en']} bloques · coef medio {e['coef_medio']:+.3f}")
    L += ["", "Veredicto: " + ("el filtro Lasso MEJORA al sistema (promedio, peor bloque y tramo intocable)." if r["lasso_mejora_al_sistema"]
                              else "el filtro Lasso NO mejora al sistema de forma comprobable: no se usa.")]
    return "\n".join(L)


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    ruta = Path(sys.argv[1]) if len(sys.argv) > 1 else BASE / "datos" / "historia.pkl"
    cfg = json.loads((BASE / "config.json").read_text())
    panel = pd.read_pickle(ruta)
    ced = set(cfg.get("cedears", []))
    p_liq = BASE / "datos" / "cedears_liquidos.json"
    if p_liq.exists():
        d = json.loads(p_liq.read_text())
        ced |= set(d if isinstance(d, list) else d.get("simbolos", []))
    if "grupo" not in panel:
        panel["grupo"] = np.where(panel.simbolo.isin(ced), "cedears", "acciones")
    r = validar(panel, cfg)
    (BASE / "registro").mkdir(exist_ok=True)
    (BASE / "registro" / "validacion.json").write_text(json.dumps(r, ensure_ascii=False, indent=1, default=str))
    print(texto(r))
