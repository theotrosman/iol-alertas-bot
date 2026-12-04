"""
Gráficos para el mail diario (imágenes PNG que van adentro del mail, sin ninguna página web).

  1. "Tu plata": lo que vale tu cuenta si vendés todo vs. lo que pusiste, y qué tendrías
     con esa misma plata en caución o en dólar MEP.
  2. "Profit general por día": barras verdes/rojas con el resultado acumulado de cada día.
"""
from __future__ import annotations

import io
from datetime import date

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

VERDE, ROJO, AZUL, GRIS, NARANJA, VIOLETA = "#1a9850", "#d73027", "#2c6fbb", "#8c8c8c", "#e08214", "#7b3294"


def _pesos(x, _=None):
    s = f"{abs(x):,.0f}".replace(",", ".")
    return ("-$" if x < 0 else "$") + s


def _ejes_fechas(ax, fechas):
    """Una posición por día con datos (sin huecos de fines de semana) y etiquetas dd/mm sin repetir."""
    n = len(fechas)
    paso = max(1, n // 10)
    idx = list(range(0, n, paso))
    if idx[-1] != n - 1:
        idx.append(n - 1)
    ax.set_xticks(idx)
    ax.set_xticklabels([fechas[i].strftime("%d/%m") for i in idx])
    ax.set_xlim(-0.6, n - 0.4)


def _estilo(ax, titulo):
    ax.set_axisbelow(True)
    ax.set_title(titulo, loc="left", fontsize=13, fontweight="bold", color="#222")
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    ax.spines["left"].set_color("#bbb")
    ax.spines["bottom"].set_color("#bbb")
    ax.tick_params(colors="#555", labelsize=9)
    ax.grid(axis="y", color="#eee")
    ax.yaxis.set_major_formatter(FuncFormatter(_pesos))


def _png(fig) -> bytes:
    # hora en que se dibujó (hora argentina), arriba a la derecha de todos los gráficos
    from datetime import datetime
    from zoneinfo import ZoneInfo
    ahora = datetime.now(ZoneInfo("America/Argentina/Buenos_Aires"))
    fig.text(0.995, 0.995, f"Precios de las {ahora:%H:%M} del {ahora:%d/%m}", ha="right", va="top", fontsize=8, color="#888")
    b = io.BytesIO()
    fig.savefig(b, format="png", dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return b.getvalue()


def _habiles(filas):
    return [x for x in filas if date.fromisoformat(x["fecha"]).weekday() < 5]


def grafico_plata(filas: list[dict]) -> bytes:
    filas = _habiles(filas)
    fechas = [date.fromisoformat(x["fecha"]) for x in filas]
    f = list(range(len(fechas)))
    fig, ax = plt.subplots(figsize=(7.2, 3.6))
    ax.plot(f, [float(x["valor_total"]) for x in filas], color=AZUL, lw=2.5, marker="o", ms=4,
            label="Si vendieras todo (lo que cobrarías)")
    ax.step(f, [float(x["aportes"]) for x in filas], color=GRIS, lw=1.5, ls="--", where="post", label="Lo que pusiste")
    if all(x.get("caucion") for x in filas):
        ax.plot(f, [float(x["caucion"]) for x in filas], color=NARANJA, lw=1.5, label="Si estaba en caución")
    if all(x.get("dolar") for x in filas):
        ax.plot(f, [float(x["dolar"]) for x in filas], color=VIOLETA, lw=1.5, label="Si estaba en dólar MEP")
    _estilo(ax, "Tu plata")
    _ejes_fechas(ax, fechas)
    ax.legend(frameon=False, fontsize=8, loc="upper left", ncol=2)
    return _png(fig)


def grafico_profit(filas: list[dict]) -> bytes:
    filas = _habiles(filas)
    fechas = [date.fromisoformat(x["fecha"]) for x in filas]
    f = list(range(len(fechas)))
    p = [float(x["realizado"]) if x.get("realizado") not in (None, "") else 0.0 for x in filas]
    fig, ax = plt.subplots(figsize=(7.2, 3.0))
    barras = ax.bar(f, p, color=[VERDE if v >= 0 else ROJO for v in p], width=0.6)
    ax.axhline(0, color="#999", lw=0.8)
    for b, v in zip(barras, p):
        ax.annotate(_pesos(v), (b.get_x() + b.get_width() / 2, v), ha="center",
                    va="bottom" if v >= 0 else "top", fontsize=8, color="#333",
                    xytext=(0, 3 if v >= 0 else -3), textcoords="offset points")
    _estilo(ax, "Ganancia acumulada de lo que vendiste")
    _ejes_fechas(ax, fechas)
    m = max(abs(v) for v in p) or 1
    ax.set_ylim(min(0, min(p)) - m * 0.25, max(0, max(p)) + m * 0.25)
    return _png(fig)


def grafico_operaciones(ventas: list[dict], maximo: int = 15, titulo: str = "Cada venta y lo que te dejó (con comisiones)") -> bytes:
    """Una barra por venta: verde si ganaste, roja si perdiste. Las de hoy, con borde negro."""
    v = sorted(ventas, key=lambda x: x["fecha"])[-maximo:]
    hoy = date.today()
    etiquetas = [f"{x['simbolo']} {x['fecha']:%d/%m}" for x in v]
    valores = [x["resultado"] for x in v]
    alto = max(2.2, 0.42 * len(v) + 1.0)
    fig, ax = plt.subplots(figsize=(7.2, alto))
    y = list(range(len(v)))
    barras = ax.barh(y, valores, color=[VERDE if x >= 0 else ROJO for x in valores], height=0.6,
                     edgecolor=["#111" if x["fecha"].date() == hoy else "none" for x in v], linewidth=1.2)
    ax.axvline(0, color="#999", lw=0.8)
    ax.set_yticks(y)
    ax.set_yticklabels(etiquetas, fontsize=9)
    m = max(abs(x) for x in valores) or 1
    ax.set_xlim(min(0, min(valores)) - m * 0.45, max(0, max(valores)) + m * 0.45)
    for b, val in zip(barras, valores):
        ax.annotate(_pesos(val) if val < 0 else "+" + _pesos(val), (val, b.get_y() + b.get_height() / 2),
                    va="center", ha="left" if val >= 0 else "right", fontsize=9, color="#333",
                    xytext=(4 if val >= 0 else -4, 0), textcoords="offset points")
    ax.set_axisbelow(True)
    ax.set_title(titulo, loc="left", fontsize=13, fontweight="bold", color="#222")
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    ax.spines["left"].set_color("#bbb")
    ax.spines["bottom"].set_color("#bbb")
    ax.tick_params(colors="#555", labelsize=9)
    ax.grid(axis="x", color="#eee")
    ax.xaxis.set_major_formatter(FuncFormatter(_pesos))
    return _png(fig)


def grafico_accion(sim: str, filas, ppc: float, rmin: float | None, rmax: float | None, hoy_bid: float | None = None) -> bytes:
    """Precio de los últimos ~3 meses, tu precio promedio de compra y el rango normal de la semana."""
    fechas = [x[0] for x in filas]
    precios = [x[1] for x in filas]
    if hoy_bid:
        fechas = fechas + [date.today()]
        precios = precios + [hoy_bid]
    f = list(range(len(fechas)))
    fig, ax = plt.subplots(figsize=(7.2, 3.4))
    ax.plot(f, precios, color=AZUL, lw=2)
    ax.axhline(ppc, color=GRIS, lw=1.4, ls="--")
    ax.annotate(f"Tu compra {_pesos(ppc)}".replace("$", r"\$"), (0, ppc), xytext=(4, 4), textcoords="offset points", fontsize=8, color="#555")
    if rmin and rmax:
        ax.axhspan(rmin, rmax, xmin=0.85, xmax=1.0, color="#2c6fbb", alpha=0.12)
        ax.annotate(f"Rango de la semana {_pesos(rmin)} a {_pesos(rmax)}".replace("$", r"\$"), (len(f) - 1, rmax), xytext=(-4, 4),
                    textcoords="offset points", ha="right", fontsize=8, color="#2c6fbb")
    ult = precios[-1]
    ax.scatter([f[-1]], [ult], color=VERDE if ult >= ppc else ROJO, zorder=5, s=30)
    _estilo(ax, f"{sim}: precio y tu compra")
    _ejes_fechas(ax, fechas)
    return _png(fig)


def grafico_cartera(items: list[tuple[str, float, float]], efectivo: float = 0.0) -> bytes:
    """Torta de lo que tenés: cada acción en VERDE si va ganando y en ROJO si va perdiendo (tonos distintos para
    separarlas), con su % de la cartera, lo que vale hoy y cuánto gana o pierde. items: [(simbolo, valor_hoy, pagaste)]"""
    import matplotlib.patches  # noqa: F401
    verdes = ["#1a9850", "#66bd63", "#2e7d32", "#a6d96a", "#43a047"]
    rojos = ["#d73027", "#ef5350", "#b71c1c", "#e57373", "#c62828"]
    datos = [(s, v, p) for s, v, p in items if v > 0]
    if efectivo > 1:
        datos.append(("Efectivo", efectivo, efectivo))
    total = sum(v for _, v, _ in datos) or 1
    cs, nv, nr = [], 0, 0
    for s, v, p in datos:
        if s == "Efectivo":
            cs.append("#bdbdbd")
        elif v >= p:
            cs.append(verdes[nv % len(verdes)]); nv += 1
        else:
            cs.append(rojos[nr % len(rojos)]); nr += 1
    # el alto crece con la cantidad de acciones, para que la lista de la derecha nunca se pise
    fila = 0.95  # pulgadas por acción
    H = max(4.4, 0.75 + len(datos) * fila + 0.45)
    fig = plt.figure(figsize=(7.2, H))
    ax = fig.add_axes([0.0, (H - 3.9) / 2 / H, 0.5, 3.9 / H])
    ax.pie([v for _, v, _ in datos], colors=cs, startangle=90, counterclock=False,
           wedgeprops={"width": 0.42, "edgecolor": "white", "linewidth": 2})
    # centro: lo que vale todo y cuánto ganan o pierden las acciones (sin contar el efectivo)
    acc = [(v, p) for s, v, p in datos if s != "Efectivo"]
    dif_tot = sum(v - p for v, p in acc)
    puesto = sum(p for _, p in acc)
    ax.text(0, 0.13, _pesos(total).replace("$", r"\$"), ha="center", va="center", fontsize=13, fontweight="bold", color="#222")
    ax.text(0, -0.05, "valen hoy", ha="center", va="center", fontsize=9, color="#666")
    if acc:
        txt = f"{'+' if dif_tot >= 0 else '-'}{_pesos(abs(dif_tot))}" + (f" ({dif_tot / puesto * 100:+.1f}%)".replace(".", ",") if puesto else "")
        ax.text(0, -0.24, txt.replace("$", r"\$"), ha="center", va="center", fontsize=10, fontweight="bold",
                color=VERDE if dif_tot >= 0 else ROJO)
    fig.text(0.012, 1 - 0.32 / H, "Tu cartera", fontsize=13, fontweight="bold", color="#222")
    y = 1 - 0.85 / H
    for (s, v, p), c in zip(datos, cs):
        fig.patches.append(matplotlib.patches.FancyBboxPatch((0.53, y - 0.05 / H), 0.022, 0.17 / H, boxstyle="round,pad=0.002",
                                                             transform=fig.transFigure, color=c))
        fig.text(0.57, y + 0.008, f"{s}  {v / total * 100:.0f}%".replace(".", ","), fontsize=12, fontweight="bold", color="#222")
        linea = f"Vale hoy {_pesos(v)}" + (f"  ·  pagaste {_pesos(p)}" if s != "Efectivo" else "  ·  disponible para operar")
        fig.text(0.57, y - 0.21 / H, linea.replace("$", r"\$"), fontsize=9.5, color="#555")
        if s != "Efectivo" and p:
            dif = v - p
            porc = f"{dif / p * 100:+.1f}%".replace(".", ",")
            t = f"{'Ganando' if dif >= 0 else 'Perdiendo'} {_pesos(abs(dif))} ({porc})"
            fig.text(0.57, y - 0.40 / H, (t + " si la vendieras hoy").replace("$", r"\$"),
                     fontsize=9, fontweight="bold", color=VERDE if dif >= 0 else ROJO)
        y -= fila / H
    fig.text(0.53, 0.12 / H, "Verde: ganando · Rojo: perdiendo. Valor = lo que te pagan hoy menos la comisión de venta.",
             fontsize=7.2, color="#888")
    return _png(fig)
