"""
Gráficos de ciencia de datos: muestran CÓMO decide el sistema y POR QUÉ se activan (o no) sus reglas.

Usa solo precios de mercado (públicos), nunca datos de tu cuenta. Lee la historia diaria que el sistema
guarda en datos/historia.pkl (se crea sola la primera vez que corre iol_alertas.py con tus claves de IOL)
y corre el MISMO backtest que usa el sistema en vivo (estrategias.py).

Uso:
    python ciencia_datos.py                 # genera docs/graficos/*.png
    python ciencia_datos.py --ejemplo NVDA  # elige el título del gráfico de ejemplo
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import estrategias as E  # noqa: E402
import modelo as M  # noqa: E402

BASE = Path(__file__).resolve().parent
SALIDA = BASE / "docs" / "graficos"

# paleta (validada para daltonismo): azul, naranja, aqua; tinta y grises para lo demás
AZUL, NARANJA, AQUA = "#2a78d6", "#eb6834", "#1baf7a"
TINTA, TINTA2, GRIS, GRILLA, FONDO = "#0b0b0b", "#52514e", "#b4b3ad", "#e6e5e0", "#fcfcfb"
NOMBRE_GRUPO = {"acciones": "Acciones argentinas", "cedears": "CEDEARs"}

plt.rcParams.update({
    "figure.facecolor": FONDO, "axes.facecolor": FONDO, "savefig.facecolor": FONDO,
    "axes.edgecolor": GRIS, "axes.labelcolor": TINTA2, "xtick.color": TINTA2, "ytick.color": TINTA2,
    "text.color": TINTA, "axes.grid": True, "grid.color": GRILLA, "grid.linewidth": 0.8,
    "axes.spines.top": False, "axes.spines.right": False, "font.size": 10.5,
    "axes.titlesize": 13, "axes.titleweight": "bold", "axes.titlelocation": "left",
})


def _pct(x, _=None):
    return f"{x:+.0f}%" if abs(x) >= 1 or x == 0 else f"{x:+.1f}%"


def _guardar(fig, nombre: str) -> Path:
    SALIDA.mkdir(parents=True, exist_ok=True)
    p = SALIDA / nombre
    fig.savefig(p, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print("  ✓", p.relative_to(BASE))
    return p


def cargar_panel() -> pd.DataFrame:
    p = BASE / "datos" / "historia.pkl"
    if not p.exists():
        raise SystemExit("No encontré datos/historia.pkl. Corré una vez `python iol_alertas.py --forzar --prueba` "
                         "con tus claves de IOL en .env para que baje la historia de precios.")
    panel = pd.read_pickle(p)
    cfg = json.loads((BASE / "config.json").read_text())
    acciones = set(cfg["modelo"].get("universo") or M.UNIVERSO_DEFAULT)
    panel["grupo"] = np.where(panel.simbolo.isin(acciones), "acciones", "cedears")
    return panel


def operaciones(panel: pd.DataFrame, cfg: dict) -> tuple[pd.DataFrame, dict]:
    """Tabla con una fila por día y título: retornos futuros y qué reglas se dispararon (igual que el backtest)."""
    rc = cfg["realismo"]
    filas = []
    prep = E.preparar(panel)
    for sim, d in prep.items():
        if len(d) < 260:
            continue
        b = pd.DataFrame({"fecha": d.index, "simbolo": sim, "grupo": d.grupo.values,
                          "liq": (d.monto20 >= rc["monto_minimo_diario"]).values,
                          **{f"f{h}": np.log(d.c.shift(-h) / d.c).values for h in rc["horizontes"]}})
        for k, v in E.disparos(d, E.REGLAS_COMPRA).items():
            b["C_" + k] = v.values
        filas.append(b)
    T = pd.concat(filas, ignore_index=True)
    return T[T.liq], prep


# ------------------------------------------------------------------ 1. selección vs prueba ciega
def g_seleccion_vs_ciega(res: dict, h: int) -> None:
    fig, ax = plt.subplots(figsize=(9, 6.2))
    lim = 0
    etiquetas = []
    for color, (grupo, R) in zip((AZUL, NARANJA), res["grupos"].items()):
        xs, ys = [], []
        for k, porh in R["compra"].items():
            v = porh.get(h)
            if not v or v["sel"]["n"] < 5 or v["ciega"]["n"] < 5:
                continue
            x, y = v["exceso_sel"] * 100, v["exceso_ciega"] * 100
            xs.append(x), ys.append(y)
            if porh.get("mejor"):
                etiquetas.append((y, x, E.REGLAS_COMPRA[k]["nombre"].split(" (")[0]))
        lim = max(lim, *map(abs, xs + ys))
        ax.scatter(xs, ys, s=60, color=color, edgecolor=FONDO, linewidth=2, zorder=3,
                   label=NOMBRE_GRUPO.get(grupo, grupo))
    lim *= 1.15
    ax.add_patch(plt.Rectangle((0, 0), lim, lim, color=AQUA, alpha=0.08, zorder=0))
    ax.text(lim * 0.97, lim * 0.95, "le gana al mercado\nen las DOS partes", ha="right", va="top",
            fontsize=9, color=TINTA2)
    ax.axhline(0, color=GRIS, lw=1), ax.axvline(0, color=GRIS, lw=1)
    ax.set_xlim(-lim, lim), ax.set_ylim(-lim, lim)
    for i, (y, x, txt) in enumerate(sorted(etiquetas, reverse=True)):
        ty = lim * 0.62 - i * lim * 0.08
        ax.annotate(txt, (x, y), xytext=(lim * 0.22, ty), fontsize=8.5, color=TINTA,
                    va="center", arrowprops={"arrowstyle": "-", "color": TINTA2, "lw": 0.7, "relpos": (0, 0.5)})
    ax.xaxis.set_major_formatter(_pct), ax.yaxis.set_major_formatter(_pct)
    ax.set_xlabel(f"Ventaja sobre 'entrar cualquier día' — SELECCIÓN (hasta {res['corte_seleccion']})")
    ax.set_ylabel("Ventaja — PRUEBA CIEGA (datos que la selección nunca vio)")
    ax.set_title(f"Cada punto es una regla de compra (a {h} ruedas)")
    ax.legend(frameon=False, loc="lower right")
    fig.text(0.01, -0.02, "Una regla solo se activa si queda arriba a la derecha, con suficientes operaciones "
             "y t > 1,5 en selección\n(por eso algunos puntos del cuadrante no se activan). Las que tienen nombre son las activas.", fontsize=8.5, color=TINTA2)
    _guardar(fig, "1_seleccion_vs_prueba_ciega.png")


# ------------------------------------------------------------------ 2. retorno neto por regla
def g_retorno_por_regla(res: dict, cfg: dict, grupo: str) -> None:
    R = res["grupos"][grupo]
    mejores = [porh["mejor"] for porh in R["compra"].values() if porh.get("mejor")]
    h = max(set(mejores), key=mejores.count) if mejores else 40
    filas = []
    for k, porh in R["compra"].items():
        v = porh[h]
        if v["ciega"]["n"] < 5:
            continue
        filas.append((E.REGLAS_COMPRA[k]["nombre"].split(" (")[0], (math.exp(v["ciega"]["media"]) - 1) * 100,
                      v["ciega"]["n"], bool(porh.get("mejor")), h))
    filas.sort(key=lambda f: f[1])
    fig, ax = plt.subplots(figsize=(9, 0.42 * len(filas) + 1.6))
    y = np.arange(len(filas))
    ax.barh(y, [f[1] for f in filas], height=0.62, color=[AZUL if f[3] else GRIS for f in filas])
    for i, f in enumerate(filas):
        ax.text(f[1] + (0.3 if f[1] >= 0 else -0.3), i, f"{f[1]:+.1f}%  ({f[2]} op.)",
                va="center", ha="left" if f[1] >= 0 else "right", fontsize=8.5, color=TINTA2)
    ax.set_yticks(y, [f[0] for f in filas], fontsize=9)
    ax.axvline(0, color=TINTA2, lw=1)
    base = (math.exp(R["base"][h]["ciega"] - E.costo_total_log(cfg)) - 1) * 100
    ax.axvline(base, color=NARANJA, lw=2, ls="--")
    ax.text(base, len(filas) - 0.4, f" entrar cualquier día (neto): {base:+.1f}%", color=TINTA2, fontsize=8.5)
    ax.xaxis.set_major_formatter(_pct)
    ax.grid(axis="y", visible=False)
    lo = min(f[1] for f in filas)
    hi = max(f[1] for f in filas)
    ax.set_xlim(min(lo, 0) - 4, max(hi, base) + 6)
    ax.xaxis.set_major_locator(plt.MultipleLocator(2))
    ax.set_title(f"{NOMBRE_GRUPO[grupo]}: ganancia NETA promedio por operación\n(prueba ciega, vendiendo a {h} ruedas)")
    fig.text(0.01, -0.03, f"Neto de comisiones + deslizamiento ({res['costo_ida_vuelta_pct']}% ida y vuelta). "
             "Azul = regla activa; gris = no pasó los filtros.", fontsize=8.5, color=TINTA2)
    _guardar(fig, f"2_retorno_por_regla_{grupo}.png")


# ------------------------------------------------------------------ 3. distribución de resultados
def g_distribucion(T: pd.DataFrame, res: dict, cfg: dict, grupo: str) -> None:
    R = res["grupos"][grupo]
    activas = {k: porh["mejor"] for k, porh in R["compra"].items() if porh.get("mejor")}
    if not activas:
        return
    costo = E.costo_total_log(cfg)
    corte = pd.Timestamp(res["corte_seleccion"])
    G = T[(T.grupo == grupo)]
    h = max(set(activas.values()), key=list(activas.values()).count)
    G = G.dropna(subset=[f"f{h}"])
    senal = G[G[[f"C_{k}" for k in activas]].any(axis=1)]
    r_sen = (np.exp(senal[f"f{h}"] - costo) - 1) * 100
    r_base = (np.exp(G[f"f{h}"] - costo) - 1) * 100
    fig, ax = plt.subplots(figsize=(9, 5))
    bins = np.linspace(-50, 80, 53)
    ax.hist(r_base.clip(-50, 80), bins=bins, density=True, color=GRIS, alpha=0.55,
            label=f"Entrar cualquier día ({len(r_base):,} casos)".replace(",", "."))
    ax.text(79, 0.001, "≥80%", ha="center", va="bottom", fontsize=7.5, color=TINTA2)
    ax.hist(r_sen.clip(-50, 80), bins=bins, density=True, histtype="step", lw=2.2, color=AZUL,
            label=f"Entrar con una regla activa ({len(r_sen)} señales)")
    for serie, color in ((r_base, TINTA2), (r_sen, AZUL)):
        ax.axvline(serie.median(), color=color, lw=1.5, ls="--")
    ax.text(r_sen.median(), ax.get_ylim()[1] * 0.6, f"  mediana {r_sen.median():+.1f}%", color=AZUL, fontsize=9)
    ax.text(r_base.median(), ax.get_ylim()[1] * 0.52, f"  mediana {r_base.median():+.1f}%", color=TINTA2,
            fontsize=9)
    ax.xaxis.set_major_formatter(_pct)
    ax.set_yticks([])
    ax.set_xlabel(f"Resultado neto vendiendo {h} ruedas después")
    ax.set_title(f"{NOMBRE_GRUPO[grupo]}: qué pasó después de cada señal (todo el período)")
    ax.legend(frameon=False, loc="upper right")
    gana_s, gana_b = (r_sen > 0).mean() * 100, (r_base > 0).mean() * 100
    fig.text(0.01, -0.03, f"Ganaron plata: {gana_s:.0f}% de las señales vs {gana_b:.0f}% de los días al azar. "
             f"Corte selección/prueba ciega: {corte.date()}.", fontsize=8.5, color=TINTA2)
    _guardar(fig, f"3_distribucion_{grupo}.png")


# ------------------------------------------------------------------ 4. curva acumulada en el tiempo
def g_acumulado(T: pd.DataFrame, res: dict, cfg: dict, grupo: str) -> None:
    """Promedio semanal de las señales (una semana = una observación), acumulado, contra el mercado."""
    R = res["grupos"][grupo]
    activas = [k for k, porh in R["compra"].items() if porh.get("mejor")]
    if not activas:
        return
    h = 20
    costo = E.costo_total_log(cfg)
    G = T[T.grupo == grupo].dropna(subset=[f"f{h}"]).copy()
    G["sem"] = G.fecha.dt.to_period("W").dt.start_time
    base = G.groupby("sem")[f"f{h}"].mean()
    sen = G[G[[f"C_{k}" for k in activas]].any(axis=1)].groupby("sem")[f"f{h}"].mean() - costo
    # cada señal se mantiene h ruedas (~h/5 semanas): repartir el retorno en ese plazo para no sobrecontar
    paso = h / 5
    curva_s = (sen / paso).reindex(base.index, fill_value=0).cumsum()
    curva_b = (base / paso).cumsum()
    fig, ax = plt.subplots(figsize=(9.5, 5))
    ax.plot(curva_b.index, (np.exp(curva_b) - 1) * 100, color=GRIS, lw=2, label="Entrar cualquier día")
    ax.plot(curva_s.index, (np.exp(curva_s) - 1) * 100, color=AZUL, lw=2,
            label="Solo cuando hay señal activa (neto de costos)")
    corte = pd.Timestamp(res["corte_seleccion"])
    ax.axvspan(corte, curva_b.index.max(), color=AQUA, alpha=0.08)
    ax.text(corte, ax.get_ylim()[1] * 0.95, "  prueba ciega", color=TINTA2, fontsize=9, va="top")
    ax.yaxis.set_major_formatter(_pct)
    ax.set_title(f"{NOMBRE_GRUPO[grupo]}: resultado acumulado de las reglas activas\n"
                 "(ganan más por operación, pero están invertidas pocas semanas)")
    ax.legend(frameon=False, loc="upper left")
    fig.text(0.01, -0.03, f"Simulación simple: cada semana con señales se invierte una parte igual y se vende a {h} "
             "ruedas;\nlas semanas sin señal la plata queda quieta (sin caución). "
             "La línea gris está siempre invertida. Sirve para ver la forma, no promete rendimientos futuros.", fontsize=8.5, color=TINTA2)
    _guardar(fig, f"4_acumulado_{grupo}.png")


# ------------------------------------------------------------------ 5. una acción: cómo se ve una señal
def g_ejemplo(prep: dict, res: dict, simbolo: str | None) -> None:
    activas = {k for R in res["grupos"].values() for k, porh in R["compra"].items() if porh.get("mejor")}
    activas = activas or {"entra_sobreventa", "sale_sobreventa"}
    if not simbolo:  # el CEDEAR con más señales activas en el último año
        def cuenta(d):
            u = d[d.index >= d.index.max() - pd.Timedelta(days=365)]
            return int(E.disparos(u, {k: E.REGLAS_COMPRA[k] for k in activas}).any(axis=1).sum())
        cand = {s: cuenta(d) for s, d in prep.items() if d.grupo.iloc[-1] == "cedears"}
        simbolo = max(cand, key=cand.get)
    d = prep[simbolo]
    d = d[d.index >= d.index.max() - pd.Timedelta(days=400)]
    disp = E.disparos(d, {k: E.REGLAS_COMPRA[k] for k in activas}).any(axis=1)
    vend = E.disparos(d, E.REGLAS_VENTA)[["entra_sobrecompra"]].any(axis=1)
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(10, 6.6), sharex=True, gridspec_kw={"height_ratios": [3, 1.3]})
    a1.fill_between(d.index, d.rango_min, d.rango_max, color=AZUL, alpha=0.08, lw=0,
                    label="Rango normal de la semana (8 de 10)")
    a1.plot(d.index, d.c, color=TINTA, lw=1.6, label="Precio")
    a1.plot(d.index, d.sma50, color=NARANJA, lw=1.4, label="Promedio 50 ruedas")
    a1.plot(d.index, d.sma200, color=TINTA2, lw=1.2, ls="--", label="Promedio 200 ruedas")
    a1.scatter(d.index[disp], d.c[disp], marker="^", s=90, color=AQUA, edgecolor=FONDO, lw=1.5, zorder=4,
               label="Señal de compra activa")
    a1.scatter(d.index[vend], d.c[vend], marker="v", s=70, color=NARANJA, edgecolor=FONDO, lw=1.5, zorder=4,
               label="Sobrecompra (aviso de venta)")
    a1.set_title(f"{simbolo}: así se ven las señales en el último año")
    a1.legend(frameon=False, fontsize=8.5, ncol=2, loc="upper left")
    a1.set_ylabel("Precio en pesos")
    a2.plot(d.index, d.rsi, color=AZUL, lw=1.3)
    a2.axhspan(0, 30, color=AQUA, alpha=0.12), a2.axhspan(70, 100, color=NARANJA, alpha=0.12)
    a2.set_ylim(0, 100), a2.set_yticks([30, 70])
    a2.set_ylabel("RSI 14")
    a2.text(d.index[2], 15, "sobreventa", fontsize=8, color=TINTA2)
    a2.text(d.index[2], 82, "sobrecompra", fontsize=8, color=TINTA2)
    fig.tight_layout()
    _guardar(fig, "5_ejemplo_senales.png")


# ------------------------------------------------------------------ 6. costos: por qué casi nada pasa
def g_costos(T: pd.DataFrame, res: dict, cfg: dict) -> None:
    corte = pd.Timestamp(res["corte_seleccion"])
    h = 40
    fig, ax = plt.subplots(figsize=(9, 5))
    costos = np.linspace(0, 4, 41)
    for color, grupo in zip((AZUL, NARANJA), ("acciones", "cedears")):
        G = T[(T.grupo == grupo) & (T.fecha >= corte)].dropna(subset=[f"f{h}"])
        if G.empty:
            continue
        cols = [c for c in G.columns if c.startswith("C_")]
        bruto = [G[G[c]][f"f{h}"].mean() for c in cols if G[c].sum() >= 15]
        pasan = [sum(b - math.log(1 + c / 100) > 0 for b in bruto) for c in costos]
        ax.plot(costos, pasan, color=color, lw=2, label=NOMBRE_GRUPO[grupo])
    real = res["costo_ida_vuelta_pct"]
    ax.axvline(real, color=TINTA2, ls="--", lw=1.3)
    ax.text(real, ax.get_ylim()[1] * 0.95, f"  costo configurado: {real}%", color=TINTA2, fontsize=9, va="top")
    ax.set_xlabel("Costo de ida y vuelta (comisión + derechos + IVA + spread)")
    ax.set_ylabel("Reglas con ganancia neta positiva")
    ax.xaxis.set_major_formatter(lambda x, _: f"{x:.1f}%")
    ax.set_title(f"Las comisiones se comen las reglas (prueba ciega, {h} ruedas)")
    ax.legend(frameon=False)
    _guardar(fig, "6_costos_vs_reglas.png")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ejemplo", help="título para el gráfico de ejemplo (por defecto, el CEDEAR con más señales)")
    a = ap.parse_args()
    cfg = json.loads((BASE / "config.json").read_text())
    panel = cargar_panel()
    print(f"Historia: {panel.simbolo.nunique()} títulos, {panel.fecha.min().date()} → {panel.fecha.max().date()}")
    res = E.backtest(panel, cfg)
    T, prep = operaciones(panel, cfg)
    g_seleccion_vs_ciega(res, 40)
    for grupo in res["grupos"]:
        g_retorno_por_regla(res, cfg, grupo)
        g_distribucion(T, res, cfg, grupo)
        g_acumulado(T, res, cfg, grupo)
    g_ejemplo(prep, res, a.ejemplo)
    g_costos(T, res, cfg)
    resumen = {g: {"activas": [k for k, v in R["compra"].items() if v.get("mejor")], "periodo": R["periodo"]}
               for g, R in res["grupos"].items()}
    (SALIDA / "resumen.json").write_text(json.dumps(resumen, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
