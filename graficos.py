"""
Gráficos para el mail diario (imágenes PNG que van adentro del mail, sin ninguna página web).

  1. "Tu plata": lo que vale tu cuenta si vendés todo vs. lo que pusiste (zona verde/roja), y qué tendrías
     con esa misma plata en caución, en dólar MEP o al ritmo de la inflación.
  2. "Ganancia": barras con lo vendido (acumulado) y una línea con la ganancia total (vendido + lo que tenés).
  3. "Día por día": cuánto subió o bajó la cartera cada día, sin contar depósitos (semanal y mensual).
  4. "Tu semana": el día a día de la semana y cómo viene cada cosa que tenés (va por Telegram los viernes).
  5. Cada venta, cada acción (precio, tu compra, máximo/mínimo, promedio de 20 ruedas) y la torta de la cartera.
Cada gráfico tiene debajo del título una línea con lo importante en palabras.
"""
from __future__ import annotations

import io
from datetime import date, timedelta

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
    # hora en que se dibujó (hora argentina), en todos los gráficos
    from datetime import datetime
    from zoneinfo import ZoneInfo
    ahora = datetime.now(ZoneInfo("America/Argentina/Buenos_Aires"))
    # abajo a la derecha, debajo de todo: arriba se pisaba con los títulos largos
    fig.text(0.995, 0.0, f"Precios de las {ahora:%H:%M} del {ahora:%d/%m}", ha="right", va="top", fontsize=7.5, color="#888")
    b = io.BytesIO()
    fig.savefig(b, format="png", dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return b.getvalue()


def _habiles(filas):
    return [x for x in filas if date.fromisoformat(x["fecha"]).weekday() < 5]


def _corto(x: float) -> str:
    """$150 mil, $1,2 M: para etiquetas chicas adentro de los gráficos."""
    a = abs(x)
    if a >= 1e6:
        t = f"${a / 1e6:.1f} M".replace(".", ",")
    elif a >= 1e4:
        t = f"${a / 1e3:.0f} mil"
    else:
        t = _pesos(a)
    return ("-" if x < 0 else "") + t


def _signo(x: float) -> str:
    return ("+" if x >= 0 else "-") + _pesos(abs(x))


def _pct(x: float) -> str:
    return f"{x:+.1f}%".replace(".", ",")


def _sub(ax, texto: str, color: str = "#555") -> None:
    """Línea de resumen debajo del título (lo importante del gráfico en palabras)."""
    t = ax.get_title(loc="left")
    ax.set_title(t, loc="left", fontsize=13 if len(t) < 60 else 11.5, fontweight="bold", color="#222", pad=19)
    ax.text(0, 1.02, texto.replace("$", r"\$"), transform=ax.transAxes, fontsize=9, color=color, va="bottom")


def _num(x) -> float | None:
    try:
        return float(x) if x not in (None, "") else None
    except (TypeError, ValueError):
        return None


def grafico_plata(filas: list[dict], titulo: str = "Tu plata") -> bytes:
    """Lo que vale tu cuenta si vendés todo vs. lo que pusiste (zona verde = ganando, roja = perdiendo), y qué
    tendrías con esa misma plata en caución, en dólar MEP o si solo siguiera a la inflación. Al final de cada línea,
    su valor de hoy; arriba, la diferencia contra cada alternativa."""
    filas = _habiles(filas)
    fechas = [date.fromisoformat(x["fecha"]) for x in filas]
    f = list(range(len(fechas)))
    val = [float(x["valor_total"]) for x in filas]
    apo = [float(x["aportes"]) for x in filas]
    fig, ax = plt.subplots(figsize=(7.2, 3.9))
    ax.fill_between(f, val, apo, where=[v >= a for v, a in zip(val, apo)], interpolate=True, color=VERDE, alpha=0.12, lw=0)
    ax.fill_between(f, val, apo, where=[v < a for v, a in zip(val, apo)], interpolate=True, color=ROJO, alpha=0.12, lw=0)
    ax.plot(f, val, color=AZUL, lw=2.5, marker="o", ms=3.5 if len(f) < 40 else 0, label="Si vendieras todo", zorder=4)
    ax.step(f, apo, color=GRIS, lw=1.5, ls="--", where="post", label="Lo que pusiste")
    finales = [(val[-1], AZUL), (apo[-1], GRIS)]
    comp = []
    for clave, color, nombre in (("caucion", NARANJA, "caución"), ("dolar", VIOLETA, "dólar MEP"), ("inflacion", "#b8860b", "inflación")):
        ys = [_num(x.get(clave)) for x in filas]
        if sum(y is not None for y in ys) < 2:
            continue
        ax.plot(f, [y if y is not None else float("nan") for y in ys], color=color, lw=1.3, alpha=0.9,
                label=f"En {nombre}" if clave != "inflacion" else "Al ritmo de la inflación")
        if ys[-1] is not None:
            finales.append((ys[-1], color))
            comp.append((nombre, val[-1] - ys[-1]))
    # valores de hoy al final de cada línea (separados para que no se pisen, sin salirse del gráfico)
    lo, hi = min(min(val), min(apo)), max(max(val), max(apo))
    for y, _ in finales:
        lo, hi = min(lo, y), max(hi, y)
    alto = (hi - lo) or 1
    ax.set_ylim(lo - alto * 0.1, hi + alto * 0.22)
    gap = alto * 0.07
    orden = sorted(finales)
    pos = []
    for y, _ in orden:
        pos.append(max(y, pos[-1] + gap) if pos else y)
    exceso = pos[-1] - (hi + alto * 0.12)
    if exceso > 0:
        pos = [p - exceso for p in pos]
        for i in range(len(pos) - 2, -1, -1):
            pos[i] = min(pos[i], pos[i + 1] - gap)
    for (y, c), yy in zip(orden, pos):
        ax.annotate(_corto(y), (f[-1], y), xytext=(f[-1] + 0.3, yy), textcoords="data", fontsize=7.5, color=c,
                    va="center", fontweight="bold" if c == AZUL else "normal", annotation_clip=False)
    _estilo(ax, titulo)
    dif = val[-1] - apo[-1]
    partes = [f"Hoy {_corto(val[-1])}: {_signo(dif)} ({_pct(dif / apo[-1] * 100) if apo[-1] else '—'}) contra lo que pusiste"]
    partes += [f"vs {n}: {'+' if d >= 0 else '-'}{_corto(abs(d))}" for n, d in comp[:2]]
    _sub(ax, "  ·  ".join(partes), VERDE if dif >= 0 else ROJO)
    _ejes_fechas(ax, fechas)
    ax.set_xlim(-0.6, len(f) - 0.4 + max(1.2, len(f) * 0.09))
    ax.legend(frameon=False, fontsize=7.5, loc="upper left", ncol=3)
    return _png(fig)


def cambios_por_dia(filas: list[dict]) -> list[tuple[date, float, float | None]]:
    """Cuánto subió o bajó la cartera cada día, SIN contar la plata que cargaste: diferencia de la ganancia total
    entre un cierre y el anterior (a precio de cierre; los días reconstruidos ya lo están). [(fecha, $, %)]"""
    def cierre(x):
        if _num(x.get("profit_cierre")) is not None and _num(x.get("valor_cierre")):
            return _num(x["profit_cierre"]), _num(x["valor_cierre"])
        if x.get("estimado") and _num(x.get("profit")) is not None:
            return _num(x["profit"]), _num(x.get("valor_total"))
        return None, None
    out, prev = [], None
    for x in sorted(_habiles(filas), key=lambda z: z["fecha"]):
        p, v = cierre(x)
        if p is not None and prev is not None:
            dif = p - prev[0]
            out.append((date.fromisoformat(x["fecha"]), dif, dif / prev[1] * 100 if prev[1] else None))
        prev = (p, v) if p is not None else None
    return out


DIAS_CORTOS = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]


def _barras_dias(ax, cambios, titulo: str) -> None:
    f = list(range(len(cambios)))
    v = [c[1] for c in cambios]
    color = [VERDE if round(x) > 0 else ROJO if round(x) < 0 else GRIS for x in v]
    barras = ax.bar(f, v, color=color, width=0.62, zorder=2)
    ax.axhline(0, color="#999", lw=0.8)
    pocos = len(v) <= 12
    caja = {"boxstyle": "round,pad=0.15", "fc": "white", "ec": "none", "alpha": 0.85}
    for i, (b, x) in enumerate(zip(barras, v)):
        if pocos or x in (max(v), min(v)):
            ax.annotate(_signo(x).replace("$", r"\$") if pocos else _corto(x), (b.get_x() + b.get_width() / 2, x),
                        ha="center", va="bottom" if x >= 0 else "top", fontsize=7.5 if len(v) <= 6 else 6.8, color="#333",
                        xytext=(0, 3 if x >= 0 else -3), textcoords="offset points", bbox=caja, zorder=6)
            if len(v) <= 6 and cambios[i][2] is not None:  # con pocos días, también el %
                ax.annotate(_pct(cambios[i][2]), (b.get_x() + b.get_width() / 2, 0), ha="center",
                            va="top" if x >= 0 else "bottom", fontsize=6.8, color="#777",
                            xytext=(0, -3 if x >= 0 else 3), textcoords="offset points", zorder=6)
    # acumulado en el período (línea azul, en la misma escala que las barras, por detrás de las etiquetas)
    acum, s = [], 0.0
    for x in v:
        s += x
        acum.append(s)
    ax.plot(f, acum, color=AZUL, lw=1.6, marker="o", ms=3, zorder=4, alpha=0.9, label="Acumulado")
    _estilo(ax, titulo)
    m = max([abs(x) for x in v + acum] or [1]) or 1
    ax.set_ylim(min(0, min(v + acum)) - m * 0.3, max(0, max(v + acum)) + m * 0.3)
    if pocos:
        ax.set_xticks(f)
        # con muchos días, solo dd/mm (el nombre del día no entra); con pocos, "lun 07/12"
        ax.set_xticklabels([f"{DIAS_CORTOS[c[0].weekday()]} {c[0]:%d/%m}" if len(v) <= 6 else f"{c[0]:%d/%m}" for c in cambios],
                           fontsize=9 if len(v) <= 6 else 8)
        ax.set_xlim(-0.6, len(f) - 0.4)
    else:
        _ejes_fechas(ax, [c[0] for c in cambios])
    arriba, abajo = sum(1 for x in v if round(x) > 0), sum(1 for x in v if round(x) < 0)
    quietos = len(v) - arriba - abajo
    sub = [f"Total del período {_signo(s)}",
           f"{arriba} {'día' if arriba == 1 else 'días'} arriba y {abajo} abajo" + (f" ({quietos} sin cambio)" if quietos else ""),
           "línea azul: acumulado"]
    _sub(ax, "  ·  ".join(sub), VERDE if s >= 0 else ROJO)


def grafico_dias(filas: list[dict], titulo: str = "Cuánto subió o bajó tu cartera cada día") -> bytes | None:
    """Barras por día (verde sube, roja baja, sin contar depósitos) y el acumulado del período. None si no hay datos."""
    cambios = cambios_por_dia(filas)
    if not cambios:
        return None
    fig, ax = plt.subplots(figsize=(7.2, 3.2))
    _barras_dias(ax, cambios, titulo)
    return _png(fig)


def grafico_semana(filas: list[dict], posiciones: list[dict]) -> bytes | None:
    """Resumen semanal en una imagen: arriba, cuánto se movió la cartera cada día de la semana; abajo, cómo viene
    cada cosa que tenés (ganancia o pérdida si la vendieras hoy, en % y en plata)."""
    hoy = date.today()
    lunes = hoy - timedelta(days=hoy.weekday())
    # base: el último cierre antes del lunes, para que el lunes también tenga su barra
    previas = [x for x in filas if x.get("fecha") and date.fromisoformat(x["fecha"]) < lunes]
    semana = ([previas[-1]] if previas else []) + [x for x in filas if x.get("fecha") and date.fromisoformat(x["fecha"]) >= lunes]
    cambios = [c for c in cambios_por_dia(semana) if c[0] >= lunes]
    # contra tu precio promedio de compra, al último precio (como IOL); si falta el dato, el resultado neto
    pos = [{**p, "resultado": p.get("res_ppc", p.get("resultado")), "resultado_pct": p.get("res_ppc_pct", p.get("resultado_pct"))}
           for p in posiciones if p.get("costo") or p.get("ppc")]
    pos = sorted([p for p in pos if p["resultado_pct"] is not None], key=lambda p: p["resultado_pct"])
    if not cambios and not pos:
        return None
    paneles = (1 if cambios else 0) + (1 if pos else 0)
    alto_pos = max(1.6, 0.36 * len(pos) + 0.9)
    alturas = ([3.0] if cambios else []) + ([alto_pos] if pos else [])
    fig, axs = plt.subplots(paneles, 1, figsize=(7.2, sum(alturas) + 0.5 * paneles),
                            gridspec_kw={"height_ratios": alturas, "hspace": 0.75})
    axs = [axs] if paneles == 1 else list(axs)
    i = 0
    if cambios:
        _barras_dias(axs[0], cambios, f"Tu semana ({lunes:%d/%m} al {cambios[-1][0]:%d/%m})")
        i = 1
    if pos:
        ax = axs[i]
        y = list(range(len(pos)))
        vals = [p["resultado_pct"] for p in pos]
        barras = ax.barh(y, vals, color=[VERDE if v >= 0 else ROJO for v in vals], height=0.58, zorder=3)
        ax.axvline(0, color="#999", lw=0.8)
        ax.set_yticks(y)
        ax.set_yticklabels([p["simbolo"] for p in pos], fontsize=9, fontweight="bold")
        m = max(abs(v) for v in vals) or 1
        ax.set_xlim(min(0, min(vals)) - m * 0.9, max(0, max(vals)) + m * 0.9)
        for b, p in zip(barras, pos):
            v = p["resultado_pct"]
            ax.annotate(f"{_pct(v)}  {_signo(p['resultado'])}".replace("$", r"\$"), (v, b.get_y() + b.get_height() / 2),
                        va="center", ha="left" if v >= 0 else "right", fontsize=8, color="#333",
                        xytext=(4 if v >= 0 else -4, 0), textcoords="offset points")
        ax.set_axisbelow(True)
        ax.set_title("Cada cosa que tenés, contra tu precio de compra", loc="left")
        for lado in ("top", "right"):
            ax.spines[lado].set_visible(False)
        ax.spines["left"].set_color("#bbb")
        ax.spines["bottom"].set_color("#bbb")
        ax.tick_params(colors="#555", labelsize=8)
        ax.grid(axis="x", color="#eee")
        ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _=None: f"{x:+g}%".replace(".", ",")))
        tot_v = sum(p.get("valor_mercado") or p["valor"] for p in pos)
        tot_r = sum(p["resultado"] for p in pos)
        _sub(ax, f"En total {_signo(tot_r)} sobre {_corto(tot_v)} (último precio vs. tu promedio de compra, como en IOL)",
             VERDE if tot_r >= 0 else ROJO)
    return _png(fig)


def grafico_profit(filas: list[dict], titulo: str = "Ganancia: lo vendido y el total") -> bytes:
    """Barras: ganancia acumulada de lo que vendiste (plata en mano). Línea: la ganancia total (lo vendido + lo que
    tenés, si lo vendieras ese día), que es la que de verdad dice cómo venís."""
    filas = _habiles(filas)
    fechas = [date.fromisoformat(x["fecha"]) for x in filas]
    f = list(range(len(fechas)))
    p = [_num(x.get("realizado")) or 0.0 for x in filas]
    tot = [_num(x.get("profit_cierre")) if _num(x.get("profit_cierre")) is not None else _num(x.get("profit")) for x in filas]
    fig, ax = plt.subplots(figsize=(7.2, 3.2))
    barras = ax.bar(f, p, color=[VERDE if v >= 0 else ROJO for v in p], width=0.6, alpha=0.75, label="Lo vendido (acumulado)")
    if sum(t is not None for t in tot) >= 2:
        ax.plot(f, [t if t is not None else float("nan") for t in tot], color=AZUL, lw=2, marker="o",
                ms=3 if len(f) < 40 else 0, label="Ganancia total (vendido + lo que tenés)", zorder=4)
    ax.axhline(0, color="#999", lw=0.8)
    pocos = len(p) <= 12
    for i, (b, v) in enumerate(zip(barras, p)):
        if pocos or i == len(p) - 1:
            ax.annotate(_corto(v), (b.get_x() + b.get_width() / 2, v), ha="center",
                        va="bottom" if v >= 0 else "top", fontsize=7.5, color="#333",
                        xytext=(0, 3 if v >= 0 else -3), textcoords="offset points")
    _estilo(ax, titulo)
    ult_t = next((t for t in reversed(tot) if t is not None), None)
    sub = f"Vendido: {_signo(p[-1])}" if p else ""
    if ult_t is not None:
        sub += f"  ·  Total hoy: {_signo(ult_t)}"
    _sub(ax, sub, VERDE if (ult_t if ult_t is not None else (p[-1] if p else 0)) >= 0 else ROJO)
    _ejes_fechas(ax, fechas)
    todos = p + [t for t in tot if t is not None]
    m = max(abs(v) for v in todos) or 1
    ax.set_ylim(min(0, min(todos)) - m * 0.25, max(0, max(todos)) + m * 0.3)
    ax.legend(frameon=False, fontsize=7.5, loc="upper left", ncol=2)
    return _png(fig)


def grafico_operaciones(ventas: list[dict], maximo: int = 15, titulo: str = "Cada venta y lo que te dejó (con comisiones)") -> bytes:
    """Una barra por venta: verde si ganaste, roja si perdiste, con el % y cuántos días la tuviste.
    Las de hoy, con borde negro. Arriba, el total: cuántas ganaste y el neto."""
    v = sorted(ventas, key=lambda x: x["fecha"])[-maximo:]
    hoy = date.today()
    etiquetas = [f"{x['simbolo']} {x['fecha']:%d/%m}" for x in v]
    valores = [x["resultado"] for x in v]
    alto = max(2.4, 0.42 * len(v) + 1.2)
    fig, ax = plt.subplots(figsize=(7.2, alto))
    y = list(range(len(v)))
    barras = ax.barh(y, valores, color=[VERDE if x >= 0 else ROJO for x in valores], height=0.6,
                     edgecolor=["#111" if x["fecha"].date() == hoy else "none" for x in v], linewidth=1.2)
    ax.axvline(0, color="#999", lw=0.8)
    ax.set_yticks(y)
    ax.set_yticklabels(etiquetas, fontsize=9)
    m = max(abs(x) for x in valores) or 1
    ax.set_xlim(min(0, min(valores)) - m * 0.95, max(0, max(valores)) + m * 0.95)
    for b, val, x in zip(barras, valores, v):
        extra = []
        if x.get("resultado_pct") is not None:
            extra.append(_pct(x["resultado_pct"]))
        if x.get("dias") is not None:
            d = round(x["dias"])
            extra.append("en el día" if d < 1 else f"{d} {'día' if d == 1 else 'días'}")
        t = (_pesos(val) if val < 0 else "+" + _pesos(val)) + (f"  ({' · '.join(extra)})" if extra else "")
        ax.annotate(t.replace("$", r"\$"), (val, b.get_y() + b.get_height() / 2),
                    va="center", ha="left" if val >= 0 else "right", fontsize=8.5, color="#333",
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
    g = sum(1 for x in valores if x > 0)
    neto = sum(valores)
    _sub(ax, f"{len(v)} {'venta' if len(v) == 1 else 'ventas'}: {g} con ganancia y {len(v) - g} con pérdida  ·  neto {_signo(neto)}",
         VERDE if neto >= 0 else ROJO)
    return _png(fig)


def grafico_accion(sim: str, filas, ppc: float, rmin: float | None, rmax: float | None, hoy_bid: float | None = None) -> bytes:
    """Precio de los últimos ~3 meses, su promedio de 20 ruedas, tu precio promedio de compra, el máximo y el
    mínimo del período, y el rango normal de la semana. Arriba: dónde está hoy contra tu compra y contra el máximo."""
    fechas = [x[0] for x in filas]
    precios = [x[1] for x in filas]
    if hoy_bid:
        fechas = fechas + [date.today()]
        precios = precios + [hoy_bid]
    f = list(range(len(fechas)))
    fig, ax = plt.subplots(figsize=(7.2, 3.6))
    ax.plot(f, precios, color=AZUL, lw=2, label="Precio")
    if len(precios) >= 25:
        media = [sum(precios[i - 19:i + 1]) / 20 if i >= 19 else float("nan") for i in range(len(precios))]
        ax.plot(f, media, color="#9bb7dd", lw=1.2, ls="-", label="Promedio de 20 ruedas")
    ult = precios[-1]
    ax.fill_between(f, precios, ppc, where=[p >= ppc for p in precios], interpolate=True, color=VERDE, alpha=0.08, lw=0)
    ax.fill_between(f, precios, ppc, where=[p < ppc for p in precios], interpolate=True, color=ROJO, alpha=0.08, lw=0)
    ax.axhline(ppc, color=GRIS, lw=1.4, ls="--")
    ax.annotate(f"Tu compra {_pesos(ppc)}".replace("$", r"\$"), (0, ppc), xytext=(4, 4), textcoords="offset points", fontsize=8, color="#555")
    i_max = max(range(len(precios)), key=lambda i: precios[i])
    i_min = min(range(len(precios)), key=lambda i: precios[i])
    for i, va, off in ((i_max, "bottom", 5), (i_min, "top", -5)):
        ax.scatter([f[i]], [precios[i]], color="#555", s=12, zorder=5)
        lado = "right" if i > len(f) * 0.75 else "left" if i < len(f) * 0.1 else "center"
        ax.annotate(f"{'máx' if i == i_max else 'mín'} {_pesos(precios[i])}".replace("$", r"\$"), (f[i], precios[i]),
                    xytext=(0, off), textcoords="offset points", ha=lado, va=va, fontsize=7.5, color="#555")
    if rmin and rmax:
        ax.axhspan(rmin, rmax, xmin=0.85, xmax=1.0, color="#2c6fbb", alpha=0.12,
                   label=f"Rango normal de la semana: {_pesos(rmin)} a {_pesos(rmax)}".replace("$", r"\$"))
    ax.scatter([f[-1]], [ult], color=VERDE if ult >= ppc else ROJO, zorder=6, s=34)
    lo, hi = min(precios + [ppc] + ([rmin] if rmin else [])), max(precios + [ppc] + ([rmax] if rmax else []))
    ax.set_ylim(lo - (hi - lo) * 0.12, hi + (hi - lo) * 0.16)
    _estilo(ax, f"{sim}: precio y tu compra")
    vs_c = (ult / ppc - 1) * 100 if ppc else 0
    vs_m = (ult / precios[i_max] - 1) * 100 if precios[i_max] else 0
    _sub(ax, f"Hoy {_pesos(ult)}: {_pct(vs_c)} contra tu compra  ·  {_pct(vs_m)} desde el máximo del período",
         VERDE if vs_c >= 0 else ROJO)
    _ejes_fechas(ax, fechas)
    ax.legend(frameon=False, fontsize=7.5, loc="best")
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
        linea = f"Vale hoy {_pesos(v)}" + (f"  ·  pagaste {_pesos(p)} (precio promedio)" if s != "Efectivo" else "  ·  disponible para operar")
        fig.text(0.57, y - 0.21 / H, linea.replace("$", r"\$"), fontsize=9.5, color="#555")
        if s != "Efectivo" and p:
            dif = v - p
            porc = f"{dif / p * 100:+.1f}%".replace(".", ",")
            t = f"{'Ganando' if dif >= 0 else 'Perdiendo'} {_pesos(abs(dif))} ({porc})"
            fig.text(0.57, y - 0.40 / H, (t + " contra tu compra").replace("$", r"\$"),
                     fontsize=9, fontweight="bold", color=VERDE if dif >= 0 else ROJO)
        y -= fila / H
    fig.text(0.53, 0.12 / H, "Verde: ganando · Rojo: perdiendo, contra tu precio promedio de compra (como en IOL).",
             fontsize=7.2, color="#888")
    return _png(fig)
