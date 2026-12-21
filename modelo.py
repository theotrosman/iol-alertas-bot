"""
Modelo de data science para detectar oportunidades: regresión Lasso sobre un panel de acciones argentinas.

Qué hace
--------
1. Baja ~3 años de precios diarios (apertura, máximo, mínimo, cierre, volumen) de un universo
   de acciones del panel líder + tu cartera.
2. Calcula ~45 variables por acción y día (momentum, volatilidad, RSI, distancia a medias,
   caídas desde máximos, volumen, contexto de mercado, fuerza relativa, beta, rankings) y
   ~66 interacciones entre las más importantes → más de 100 variables.
3. Entrena una regresión Lasso que predice cuánto le va a ganar (o perder) cada acción al resto del panel en los próximos
   N días hábiles. Lasso elige sola qué variables sirven y apaga el resto (coeficiente 0).
4. Valida el modelo "hacia adelante" (walk-forward, sin mirar el futuro y con una purga de N
   días entre entrenamiento y prueba). Mide:
     - IC: correlación entre lo que predijo y lo que pasó.
     - Acierto: % de veces que, cuando dijo "sube más que las comisiones", subió.
     - Estrategia simulada vs. comprar todo el panel, ya con comisiones.
   Si el modelo no le gana al azar, se marca como NO confiable y no genera alertas solo.
5. Para hoy: predice cada acción y explica qué variables empujaron la predicción.

Uso:
    .venv/bin/python modelo.py --entrenar     # baja datos, entrena, valida y muestra el reporte
"""
from __future__ import annotations

import logging

import json
import math
import warnings
from datetime import datetime, timedelta
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.base import BaseEstimator, TransformerMixin
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import Lasso
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import PolynomialFeatures, StandardScaler

_log = logging.getLogger(__name__)

warnings.filterwarnings("ignore")

BASE = Path(__file__).resolve().parent
DATOS = BASE / "datos"
DATOS.mkdir(exist_ok=True)

UNIVERSO_DEFAULT = [
    "GGAL", "YPFD", "PAMP", "BMA", "BBAR", "SUPV", "ALUA", "TXAR", "CEPU", "TGSU2", "TGNO4",
    "LOMA", "CRES", "EDN", "TRAN", "COME", "VALO", "BYMA", "MIRG", "TECO2", "CVH", "HARG",
    "METR", "GCLA", "IRSA",
    # panel general (con operaciones diarias)
    "AGRO", "AUSO", "BHIP", "BOLT", "CELU", "CGPA2", "DGCU2", "FERR", "GBAN", "INVJ", "LEDE",
    "LONG", "MOLA", "MOLI", "MORI", "OEST", "SAMI", "SEMI",
]

# variables "núcleo" que además se combinan de a pares (interacciones)
NUCLEO = ["ret_5", "ret_20", "rsi_14", "z_20", "dist_sma_50", "vol_20", "vol_rel_5_20",
          "dd_60", "mkt_ret_20", "rel_20", "sma_20_50", "rango_14"]

DESCRIPCION = {
    "ret_1": "lo que se movió ayer", "ret_3": "lo que se movió en 3 días",
    "ret_5": "lo que se movió en la última semana", "ret_10": "lo que se movió en 2 semanas",
    "ret_20": "lo que se movió en el último mes", "ret_60": "lo que se movió en 3 meses",
    "ret_120": "lo que se movió en 6 meses",
    "vol_5": "qué tan movida estuvo la última semana", "vol_20": "qué tan movida estuvo el último mes",
    "vol_60": "qué tan movida estuvo en 3 meses", "vol_ratio": "si se está moviendo más que lo normal",
    "rsi_7": "RSI corto (sobrecompra/sobreventa)", "rsi_14": "RSI (sobrecompra/sobreventa)",
    "rsi_28": "RSI largo",
    "dist_sma_5": "distancia a su promedio de 1 semana", "dist_sma_10": "distancia a su promedio de 2 semanas",
    "dist_sma_20": "distancia a su promedio del mes", "dist_sma_50": "distancia a su promedio de 2,5 meses",
    "dist_sma_100": "distancia a su promedio de 5 meses", "dist_sma_200": "distancia a su promedio de 10 meses",
    "sma_5_20": "tendencia de corto plazo", "sma_20_50": "tendencia de mediano plazo",
    "sma_50_200": "tendencia de largo plazo",
    "z_20": "qué tan lejos está de su rango normal del mes",
    "dd_60": "cuánto cayó desde su máximo de 3 meses", "dd_250": "cuánto cayó desde su máximo del año",
    "up_60": "cuánto subió desde su mínimo de 3 meses", "pos_rango_20": "dónde está dentro de su rango del mes",
    "rango_14": "amplitud de las velas diarias", "gap": "salto de apertura", "cuerpo": "movimiento dentro del día",
    "vol_rel_5_20": "volumen operado de la semana vs. el mes", "vol_rel_1_20": "volumen de ayer vs. el mes",
    "skew_20": "asimetría de sus movimientos", "max_ret_20": "su mejor día del mes",
    "min_ret_20": "su peor día del mes", "racha": "días seguidos subiendo o bajando",
    "mkt_ret_5": "cómo le fue al mercado en la semana", "mkt_ret_20": "cómo le fue al mercado en el mes",
    "mkt_vol_20": "qué tan nervioso está el mercado", "rel_20": "si le ganó o perdió al mercado en el mes",
    "rel_60": "si le ganó o perdió al mercado en 3 meses", "beta_60": "cuánto amplifica los movimientos del mercado",
    "corr_60": "cuánto se mueve junto al mercado", "rank_ret_20": "su puesto vs. el resto en el mes",
    "rank_rsi_14": "su RSI comparado con el resto", "rank_vol_rel": "su volumen comparado con el resto",
}


# ------------------------------------------------------------------ datos
def bajar_historia(iol, simbolos: list[str], dias: int = 1100) -> pd.DataFrame:
    """Panel largo: fecha, simbolo, o, h, l, c, v. Usa caché diaria en datos/historia.pkl."""
    cache = DATOS / "historia.pkl"
    hoy = datetime.now().date()
    previo = None
    if cache.exists():
        previo = pd.read_pickle(cache)
        if previo.attrs.get("fecha") == str(hoy) and set(simbolos) <= set(previo.simbolo.unique()) | set(previo.attrs.get("fallidos", [])):
            return previo

    desde, hasta = hoy - timedelta(days=dias), hoy
    filas, fallidos = [], []
    for sim in simbolos:
        try:
            datos = iol.get(f"/api/v2/bcba/Titulos/{sim}/Cotizacion/seriehistorica/{desde}/{hasta}/ajustada") or []
            if not datos:  # los CEDEARs no tienen serie ajustada: uso la sin ajustar y corrijo splits abajo
                datos = iol.get(f"/api/v2/bcba/Titulos/{sim}/Cotizacion/seriehistorica/{desde}/{hasta}/sinAjustar") or []
        except Exception:  # noqa: BLE001
            _log.debug("ignorado en modelo.py:108", exc_info=True)
            fallidos.append(sim)
            continue
        for d in datos:
            if not d.get("ultimoPrecio"):
                continue
            filas.append({"fecha": pd.Timestamp(d["fechaHora"][:10]), "simbolo": sim,
                          "o": d.get("apertura") or d["ultimoPrecio"], "h": d.get("maximo") or d["ultimoPrecio"],
                          "l": d.get("minimo") or d["ultimoPrecio"], "c": d["ultimoPrecio"],
                          "v": d.get("volumenNominal") or 0.0})
    df = pd.DataFrame(filas)
    if df.empty and previo is not None:
        return previo
    df = (df.sort_values(["simbolo", "fecha"])
            .drop_duplicates(["simbolo", "fecha"], keep="last")
            .reset_index(drop=True))
    for col in "ohlc":  # limpiar ceros raros
        df.loc[df[col] <= 0, col] = np.nan
    for col in "ohl":
        df[col] = df[col].fillna(df["c"])
    df = df.dropna(subset=["c"])
    df = _corregir_splits(df)
    df.attrs["fecha"] = str(hoy)
    df.attrs["fallidos"] = fallidos
    df.to_pickle(cache)
    return df


def _corregir_splits(df: pd.DataFrame) -> pd.DataFrame:
    """Si de un día a otro el precio salta x2, x3, x5, x10… (o al revés) es un cambio de ratio/split,
    no un movimiento real: se ajusta la historia anterior para que la serie sea continua."""
    partes = []
    for sim, g in df.groupby("simbolo", sort=False):
        g = g.sort_values("fecha").copy()
        r = g.c / g.c.shift(1)
        factor = pd.Series(1.0, index=g.index)
        for i in g.index[r.gt(1.8) | r.lt(0.55)]:
            ratio = r.loc[i]
            for cand in (2, 3, 4, 5, 6, 8, 10, 15, 20, 25, 30, 40, 50, 100):
                for f in (cand, 1 / cand):
                    if abs(ratio / f - 1) < 0.15:
                        factor.loc[g.index < i] *= f
                        break
                else:
                    continue
                break
        for col in "ohlc":
            g[col] = g[col] * factor
        g["v"] = g["v"] / factor
        partes.append(g)
    return pd.concat(partes, ignore_index=True) if partes else df


# ------------------------------------------------------------------ variables
def _rsi(c: pd.Series, n: int) -> pd.Series:
    d = c.diff()
    g = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    p = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + g / p.replace(0, np.nan))


def _racha(r: pd.Series) -> pd.Series:
    s = np.sign(r.fillna(0)).to_numpy()
    out = np.zeros(len(s))
    for i in range(1, len(s)):
        out[i] = out[i - 1] + s[i] if s[i] != 0 and np.sign(out[i - 1]) in (0, s[i]) else s[i]
    return pd.Series(out, index=r.index)


def _por_accion(g: pd.DataFrame, h: int) -> pd.DataFrame:
    c, hi, lo, o, v = g.c, g.h, g.l, g.o, g.v.astype(float)
    r = np.log(c).diff()
    f = pd.DataFrame(index=g.index)
    for n in (1, 3, 5, 10, 20, 60, 120):
        f[f"ret_{n}"] = np.log(c / c.shift(n))
    for n in (5, 20, 60):
        f[f"vol_{n}"] = r.rolling(n).std()
    f["vol_ratio"] = f.vol_5 / f.vol_60
    for n in (7, 14, 28):
        f[f"rsi_{n}"] = _rsi(c, n)
    sma = {n: c.rolling(n).mean() for n in (5, 10, 20, 50, 100, 200)}
    for n, s in sma.items():
        f[f"dist_sma_{n}"] = c / s - 1
    f["sma_5_20"] = sma[5] / sma[20] - 1
    f["sma_20_50"] = sma[20] / sma[50] - 1
    f["sma_50_200"] = sma[50] / sma[200] - 1
    f["z_20"] = (c - sma[20]) / c.rolling(20).std()
    f["dd_60"] = c / c.rolling(60).max() - 1
    f["dd_250"] = c / c.rolling(250, min_periods=120).max() - 1
    f["up_60"] = c / c.rolling(60).min() - 1
    mx, mn = c.rolling(20).max(), c.rolling(20).min()
    f["pos_rango_20"] = (c - mn) / (mx - mn).replace(0, np.nan)
    f["rango_14"] = ((hi - lo) / c).rolling(14).mean()
    f["gap"] = np.log(o / c.shift(1))
    f["cuerpo"] = np.log(c / o)
    f["vol_rel_5_20"] = np.log((v.rolling(5).mean() + 1) / (v.rolling(20).mean() + 1))
    f["vol_rel_1_20"] = np.log((v + 1) / (v.rolling(20).mean() + 1))
    f["skew_20"] = r.rolling(20).skew()
    f["max_ret_20"] = r.rolling(20).max()
    f["min_ret_20"] = r.rolling(20).min()
    f["racha"] = _racha(r)
    f["_r"] = r
    f["objetivo"] = np.log(c.shift(-h) / c)  # lo que se quiere predecir: rendimiento a h días
    return f


def construir_variables(panel: pd.DataFrame, h: int) -> pd.DataFrame:
    partes = []
    for sim, g in panel.groupby("simbolo"):
        g = g.set_index("fecha").sort_index()
        f = _por_accion(g, h)
        f["simbolo"] = sim
        f["precio"] = g.c
        partes.append(f)
    X = pd.concat(partes).reset_index().rename(columns={"index": "fecha"})

    # contexto de mercado: promedio simple de todo el panel
    mkt = X.groupby("fecha")["_r"].mean().rename("_m")
    X = X.merge(mkt, on="fecha", how="left").sort_values(["simbolo", "fecha"])
    mk = mkt.sort_index()
    ctx = pd.DataFrame({"mkt_ret_5": mk.rolling(5).sum(), "mkt_ret_20": mk.rolling(20).sum(),
                        "mkt_vol_20": mk.rolling(20).std()})
    X = X.merge(ctx, left_on="fecha", right_index=True, how="left")
    X["rel_20"] = X.ret_20 - X.mkt_ret_20
    X["rel_60"] = X.ret_60 - X.groupby("simbolo")["_m"].transform(lambda s: s.rolling(60).sum())

    def _beta(g):
        cov = g._r.rolling(60).cov(g._m)
        return pd.DataFrame({"beta_60": cov / g._m.rolling(60).var(),
                             "corr_60": g._r.rolling(60).corr(g._m)}, index=g.index)
    X[["beta_60", "corr_60"]] = X.groupby("simbolo", group_keys=False).apply(_beta)

    # rankings del día entre todas las acciones (0 = peor, 1 = mejor)
    X["rank_ret_20"] = X.groupby("fecha").ret_20.rank(pct=True)
    X["rank_rsi_14"] = X.groupby("fecha").rsi_14.rank(pct=True)
    X["rank_vol_rel"] = X.groupby("fecha").vol_rel_5_20.rank(pct=True)
    X = X.replace([np.inf, -np.inf], np.nan)
    # objetivo relativo: cuánto le gana (o pierde) al promedio del panel en los próximos h días
    X["objetivo_abs"] = X.objetivo
    X["objetivo"] = X.objetivo - X.groupby("fecha").objetivo.transform("mean")
    return X.drop(columns=["_r", "_m"]).reset_index(drop=True)


def columnas(X: pd.DataFrame) -> list[str]:
    return [c for c in X.columns if c not in ("fecha", "simbolo", "precio", "objetivo", "objetivo_abs")]


# ------------------------------------------------------------------ modelo
class Recorte(BaseEstimator, TransformerMixin):
    """Recorta valores extremos (percentil 1 y 99, aprendidos solo con datos de entrenamiento)."""
    def fit(self, X, y=None):
        X = np.asarray(X, float)
        self.lo_, self.hi_ = np.nanpercentile(X, 1, axis=0), np.nanpercentile(X, 99, axis=0)
        return self

    def transform(self, X):
        return np.clip(np.asarray(X, float), self.lo_, self.hi_)


class SoloInteracciones(BaseEstimator, TransformerMixin):
    def __init__(self, n: int = 0):
        self.n = n

    def fit(self, X, y=None):
        return self

    def transform(self, X):
        return np.asarray(X)[:, self.n:]


def cortes_purgados(fechas: np.ndarray, n: int, gap: int, inicio: float = 0.4):
    """Cortes de validación en el tiempo: entrena con el pasado, prueba con el bloque siguiente,
    dejando 'gap' días en el medio para que el objetivo no se pise con la prueba."""
    unicas = np.unique(fechas)
    arr = np.searchsorted(unicas, fechas)
    bordes = np.linspace(int(len(unicas) * inicio), len(unicas), n + 1).astype(int)
    for a, b in zip(bordes[:-1], bordes[1:]):
        tr = np.where(arr < a - gap)[0]
        te = np.where((arr >= a) & (arr < b))[0]
        if len(tr) and len(te):
            yield tr, te


ALPHAS = [3e-2, 1e-2, 5e-3, 3e-3, 2e-3, 1e-3, 5e-4, 3e-4]


def _ic_medio(df: pd.DataFrame, pred: np.ndarray) -> float:
    d = df.assign(pred=pred)
    ics = [spearmanr(g.pred, g.objetivo).statistic for _, g in d.groupby("fecha")
           if len(g) >= 6 and g.pred.std() > 0]
    ics = [x for x in ics if x == x]
    return float(np.mean(ics)) if ics else 0.0


def armar_pipeline(cols: list[str], alpha: float) -> Pipeline:
    nucleo = [cols.index(c) for c in NUCLEO if c in cols]
    inter = Pipeline([("esc", StandardScaler()),
                      ("poly", PolynomialFeatures(2, interaction_only=True, include_bias=False)),
                      ("solo", SoloInteracciones(len(nucleo)))])
    return Pipeline([
        ("recorte", Recorte()),
        ("vars", ColumnTransformer([("lineales", "passthrough", list(range(len(cols)))),
                                    ("interacciones", inter, nucleo)])),
        ("esc", StandardScaler()),
        ("lasso", Lasso(alpha=alpha, max_iter=20000)),
    ])


def nombres_variables(cols: list[str]) -> list[str]:
    nuc = [c for c in NUCLEO if c in cols]
    inter = [f"{a}×{b}" for i, a in enumerate(nuc) for b in nuc[i + 1:]]
    return cols + inter


def _ajustar(X: pd.DataFrame, cols: list[str], h: int) -> Pipeline:
    """Elige alpha (cuántas variables apagar) por el IC medio en una validación interna purgada,
    usando SOLO los datos de entrenamiento que recibe. Después reentrena con todo."""
    X = X.sort_values("fecha").reset_index(drop=True)
    cortes = list(cortes_purgados(X.fecha.to_numpy(), 3, h, inicio=0.5))
    puntajes = {}
    for a in ALPHAS:
        ics = []
        for tr, te in cortes:
            p = armar_pipeline(cols, a).fit(X.iloc[tr][cols].to_numpy(), X.iloc[tr].objetivo.to_numpy())
            ics.append(_ic_medio(X.iloc[te], p.predict(X.iloc[te][cols].to_numpy())))
        puntajes[a] = float(np.mean(ics))
    mejor = max(puntajes, key=puntajes.get)
    pipe = armar_pipeline(cols, mejor)
    pipe.fit(X[cols].to_numpy(), X.objetivo.to_numpy())
    pipe.ic_interno_ = puntajes[mejor]
    return pipe


def entrenar(iol, cfg: dict, cartera: list[str], log=print) -> dict:
    mcfg = cfg["modelo"]
    h = mcfg["horizonte_dias"]
    universo = sorted(set(mcfg.get("universo") or UNIVERSO_DEFAULT) | set(cartera))
    log(f"Modelo: bajando historia de {len(universo)} acciones…")
    panel = bajar_historia(iol, universo)
    X = construir_variables(panel, h)
    cols = columnas(X)
    entren = X.dropna(subset=cols + ["objetivo"]).sort_values("fecha").reset_index(drop=True)
    log(f"Modelo: {len(entren):,} filas × {len(nombres_variables(cols))} variables, "
        f"{entren.simbolo.nunique()} acciones, {entren.fecha.min():%d/%m/%Y} → {entren.fecha.max():%d/%m/%Y}")

    # ---- validación walk-forward (fuera de muestra)
    preds = pd.Series(np.nan, index=entren.index)
    for tr, te in cortes_purgados(entren.fecha.to_numpy(), mcfg.get("bloques_validacion", 5), h, inicio=0.45):
        p = _ajustar(entren.iloc[tr], cols, h)
        preds.iloc[te] = p.predict(entren.iloc[te][cols].to_numpy())
    oos = entren.assign(pred=preds).dropna(subset=["pred"])
    oos[["fecha", "simbolo", "pred"]].to_pickle(DATOS / "oos.pkl")  # predicciones fuera de muestra
    metricas = evaluar_modelo(oos, cfg)
    log("Modelo: " + resumen_metricas(metricas))

    # ---- modelo final con todos los datos
    final = _ajustar(entren, cols, h)
    coef = final.named_steps["lasso"].coef_
    nombres = nombres_variables(cols)
    usadas = sorted(((n, c) for n, c in zip(nombres, coef) if abs(c) > 1e-10), key=lambda x: -abs(x[1]))
    paquete = {"pipe": final, "cols": cols, "nombres": nombres, "metricas": metricas,
               "fecha": str(datetime.now().date()), "h": h, "usadas": usadas,
               "alpha": float(final.named_steps["lasso"].alpha)}
    joblib.dump(paquete, DATOS / "modelo.joblib")
    (DATOS / "modelo_metricas.json").write_text(json.dumps(
        {**metricas, "fecha": paquete["fecha"], "alpha": paquete["alpha"],
         "variables_usadas": [[n, round(c * 1e4, 2)] for n, c in usadas]}, indent=2, ensure_ascii=False))
    log(f"Modelo: Lasso usó {len(usadas)} de {len(nombres)} variables (alpha={paquete['alpha']:.0e}, IC interno {final.ic_interno_:+.3f}).")
    return paquete


def evaluar_modelo(oos: pd.DataFrame, cfg: dict) -> dict:
    from iol_alertas import costo_lado  # evitar import circular al cargar
    h = cfg["modelo"]["horizonte_dias"]
    k = costo_lado(cfg)
    costo = math.log((1 + k) / (1 - k))
    margen = cfg["filtros"]["compra_ganancia_neta_min_pct"] / 100

    # IC diario (correlación de rango entre predicción y resultado, entre acciones del mismo día)
    ics = []
    for _, g in oos.groupby("fecha"):
        if len(g) >= 6 and g.pred.std() > 0:
            ics.append(spearmanr(g.pred, g.objetivo).statistic)
    ics = np.array([x for x in ics if not np.isnan(x)])
    ic = float(ics.mean()) if len(ics) else 0.0
    ic_t = float(ic / ics.std() * math.sqrt(len(ics) / h)) if len(ics) > 1 and ics.std() > 0 else 0.0

    # estrategia simulada: cada h días, comprar las que el modelo ve subir más que costo + margen
    fechas = np.sort(oos.fecha.unique())[::h]
    est, bench, n_ops, aciertos = [], [], 0, 0
    for f in fechas:
        g = oos[oos.fecha == f]
        sel = g[g.pred > costo + margen]
        bench.append(g.objetivo_abs.mean())
        if len(sel):
            est.append(sel.objetivo_abs.mean() - costo)
            n_ops += len(sel)
            aciertos += int((sel.objetivo_abs > costo).sum())
        else:
            est.append(0.0)
    est_tot = float(np.exp(np.sum(est)) - 1)
    bench_tot = float(np.exp(np.sum(bench)) - 1)
    confiable = (ic > cfg["modelo"]["ic_minimo"] and ic_t > 1.5 and n_ops >= 10
                 and est_tot > bench_tot)
    # también: el 20% que el modelo ve mejor vs. el 20% que ve peor (sin comisiones)
    q = oos.assign(qq=oos.groupby("fecha").pred.rank(pct=True))
    q = q[q.fecha.isin(fechas)]
    top, bot = q[q.qq >= 0.8].objetivo_abs.mean(), q[q.qq <= 0.2].objetivo_abs.mean()
    return {"ic": round(ic, 4), "top20_vs_bottom20": round(float((top - bot) * 100), 2), "ic_t": round(ic_t, 2), "dias_validados": int(len(ics)),
            "operaciones": n_ops, "acierto": round(aciertos / n_ops, 3) if n_ops else None,
            "estrategia": round(est_tot, 4), "comprar_todo": round(bench_tot, 4),
            "desde": str(pd.Timestamp(oos.fecha.min()).date()), "hasta": str(pd.Timestamp(oos.fecha.max()).date()),
            "confiable": bool(confiable),
            # para alertar SOLO por el modelo además tiene que haber ganado plata en la simulación
            "alerta_sola": bool(confiable and est_tot > 0)}


def resumen_metricas(m: dict) -> str:
    ac = f"{m['acierto'] * 100:.0f}%" if m["acierto"] is not None else "—"
    return (f"validación {m['desde']}→{m['hasta']}: IC={m['ic']:+.3f} (t={m['ic_t']:.1f}), "
            f"{m['operaciones']} operaciones simuladas, acierto {ac}, "
            f"estrategia {m['estrategia'] * 100:+.1f}% vs comprar todo {m['comprar_todo'] * 100:+.1f}% → "
            f"{'CONFIABLE' if m['confiable'] else 'NO confiable'}"
            f"{' (alerta solo)' if m.get('alerta_sola') else ' (solo opina, no alerta solo)' if m['confiable'] else ''}")


def cargar_o_entrenar(iol, cfg: dict, cartera: list[str], log=print) -> dict | None:
    ruta = DATOS / "modelo.joblib"
    if ruta.exists():
        paq = joblib.load(ruta)
        edad = (datetime.now().date() - datetime.fromisoformat(paq["fecha"]).date()).days
        if edad < cfg["modelo"]["reentrenar_cada_dias"]:
            return paq
    try:
        return entrenar(iol, cfg, cartera, log)
    except Exception as e:  # noqa: BLE001
        log(f"Modelo: no pude entrenar ({e}).")
        return joblib.load(ruta) if ruta.exists() else None


def predecir_hoy(iol, paq: dict, cfg: dict, simbolos: list[str], precios_actuales: dict[str, float]) -> dict:
    """{simbolo: {'pct': % esperado en h días, 'motivos': [(texto, aporte)]}}"""
    h, cols = paq["h"], paq["cols"]
    universo = sorted(set(cfg["modelo"].get("universo") or UNIVERSO_DEFAULT) | set(simbolos))
    panel = bajar_historia(iol, universo)
    # sumar el precio de este momento como "hoy" si la historia todavía no lo tiene
    hoy = pd.Timestamp(datetime.now().date())
    extra = []
    for sim, p in precios_actuales.items():
        ult = panel[panel.simbolo == sim]
        if len(ult) and ult.fecha.max() < hoy:
            extra.append({"fecha": hoy, "simbolo": sim, "o": p, "h": p, "l": p, "c": p,
                          "v": float(ult.v.iloc[-20:].mean())})
    if extra:
        panel = pd.concat([panel, pd.DataFrame(extra)], ignore_index=True)
    X = construir_variables(panel, h)
    ultimos = X.sort_values("fecha").groupby("simbolo").tail(1).set_index("simbolo")

    pipe = paq["pipe"]
    coef = pipe.named_steps["lasso"].coef_
    pre = Pipeline(pipe.steps[:-1])
    out = {}
    for sim in simbolos:
        if sim not in ultimos.index:
            continue
        fila = ultimos.loc[[sim], cols]
        if fila.isna().any(axis=None):
            fila = fila.fillna(0)
        xt = pre.transform(fila.to_numpy())[0]
        aporte = xt * coef
        pred_log = float(pipe.named_steps["lasso"].intercept_ + aporte.sum())
        orden = np.argsort(-np.abs(aporte))[:3]
        motivos = [(explicar(paq["nombres"][i], xt[i]), float(aporte[i])) for i in orden if abs(aporte[i]) > 1e-6]
        out[sim] = {"pct": (math.exp(pred_log) - 1) * 100, "motivos": motivos}
    return out


def explicar(nombre: str, valor_estandar: float) -> str:
    if "×" in nombre:
        a, b = nombre.split("×")
        return f"la combinación de {DESCRIPCION.get(a, a)} y {DESCRIPCION.get(b, b)}"
    if nombre.startswith("dd_"):  # caídas: valor bajo = cayó mucho
        nivel = "cayó muchísimo" if valor_estandar < -1.5 else "cayó bastante" if valor_estandar < -0.5 else \
                "casi no cayó" if valor_estandar > 0.5 else "caída normal"
        return f"{DESCRIPCION.get(nombre, nombre)} ({nivel})"
    nivel = "muy alto" if valor_estandar > 1.5 else "alto" if valor_estandar > 0.5 else \
            "muy bajo" if valor_estandar < -1.5 else "bajo" if valor_estandar < -0.5 else "normal"
    return f"{DESCRIPCION.get(nombre, nombre)} ({nivel})"


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(BASE))
    import iol_alertas as m
    import modelo as yo  # usar el módulo importado para que el modelo guardado se pueda volver a cargar
    entrenar, predecir_hoy, explicar = yo.entrenar, yo.predecir_hoy, yo.explicar
    m.cargar_env(BASE / ".env")
    cfg = json.loads((BASE / "config.json").read_text())
    iol = m.IOL(m.env("IOL_USER"), m.env("IOL_PASS"))
    cartera = [a["titulo"]["simbolo"] for a in iol.portafolio()]
    paq = entrenar(iol, cfg, cartera)
    print("\nVariables más importantes:")
    for n, c in paq["usadas"][:15]:
        print(f"  {c * 1e4:+8.2f}  {explicar(n, 1 if c > 0 else -1).split(' (')[0]}  [{n}]")
    print("\nPredicción para tu cartera (próximos", paq["h"], "días hábiles):")
    for sim, r in predecir_hoy(iol, paq, cfg, cartera, {}).items():
        print(f"  {sim}: {r['pct']:+.2f}%  ←", "; ".join(t for t, _ in r["motivos"]))
