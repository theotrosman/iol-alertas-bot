"""
Resumen diario (20:30): ¿estoy ganando o perdiendo EN GENERAL?

Cuentas (todo con datos reales de IOL):
  plata que pusiste (aportes) = lo puesto al arrancar el registro (config "aportes_iniciales")
                                + depósitos − retiros anotados (registro/depositos.csv). Las diferencias
                                de liquidación de ventas/compras NO cuentan como depósito.
  valor si vendés todo hoy    = efectivo + cada posición a la punta compradora, menos la comisión de venta
  PROFIT GENERAL              = valor si vendés todo hoy − plata que pusiste

Además:
  - Ganancia realizada (operaciones cerradas, método FIFO) y no realizada (lo que tenés).
  - Comisiones pagadas en total.
  - Operaciones del día con el resultado de cada venta.
  - Contra qué hubiera pasado con esa plata en caución, en dólar MEP y contra la inflación.
"""
from __future__ import annotations

import logging

import csv
import json
from datetime import date, datetime, timedelta
from pathlib import Path

_log = logging.getLogger(__name__)

BASE = Path(__file__).resolve().parent
DATOS = BASE / "datos"
REG = BASE / "registro"
DETALLES = DATOS / "operaciones_detalle.json"


def _p(x):
    return f"{x:+.1f}%".replace(".", ",")


def _plata(x):
    s = f"{abs(x):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-$" if x < 0 else "$") + s


def _plata_signo(x):
    return ("+" if x >= 0 else "") + _plata(x)


def operaciones(iol) -> list[dict]:
    """Todas tus operaciones terminadas, con lo que pagaste/cobraste de verdad (aranceles incluidos)."""
    ops = iol.get(f"/api/v2/operaciones?filtro.estado=terminadas&filtro.fechaDesde=2010-01-01"
                  f"&filtro.fechaHasta={date.today()}") or []
    cache = json.loads(DETALLES.read_text()) if DETALLES.exists() else {}
    out = []
    for o in ops:
        n = str(o["numero"])
        if n not in cache:
            try:
                d = iol.get(f"/api/v2/operaciones/{n}")
                cache[n] = {"aranceles": d.get("arancelesARS") or 0, "monto": d.get("montoOperacion") or o.get("montoOperado")}
            except Exception:  # noqa: BLE001
                _log.debug("ignorado en diario.py:55", exc_info=True)
                cache[n] = {"aranceles": 0, "monto": o.get("montoOperado")}
        if not o.get("cantidadOperada"):
            continue
        out.append({"numero": n, "fecha": datetime.fromisoformat(o["fechaOperada"][:19]), "simbolo": o["simbolo"],
                    "tipo": "compra" if o["tipo"].lower().startswith("compra") else "venta",
                    "cantidad": float(o["cantidadOperada"]), "precio": float(o.get("precioOperado") or 0),
                    "monto": float(cache[n]["monto"] or 0), "aranceles": float(cache[n]["aranceles"] or 0)})
    DETALLES.parent.mkdir(exist_ok=True)
    DETALLES.write_text(json.dumps(cache))
    return sorted(out, key=lambda x: x["fecha"])


def fifo(ops: list[dict]) -> tuple[dict, list[dict]]:
    """Lotes abiertos por título y resultado de cada venta (método FIFO, comisiones incluidas)."""
    lotes: dict[str, list[list]] = {}  # sim → [[cantidad, costo_unitario_con_comision, fecha_compra, comision_unit]]
    ventas = []
    for o in ops:
        L = lotes.setdefault(o["simbolo"], [])
        if o["tipo"] == "compra":
            L.append([o["cantidad"], (o["monto"] + o["aranceles"]) / o["cantidad"], o["fecha"],
                      o["aranceles"] / o["cantidad"], o["numero"]])
        else:
            q, costo, dias_pond, com_compra = o["cantidad"], 0.0, 0.0, 0.0
            compra_num = L[0][4] if L else None
            while q > 1e-9 and L:
                usa = min(q, L[0][0])
                costo += usa * L[0][1]
                dias_pond += usa * (o["fecha"] - L[0][2]).total_seconds() / 86400
                com_compra += usa * L[0][3]
                L[0][0] -= usa
                q -= usa
                if L[0][0] <= 1e-9:
                    L.pop(0)
            cobrado = o["monto"] - o["aranceles"]
            ventas.append({**o, "costo": costo, "cobrado": cobrado, "resultado": cobrado - costo,
                           "resultado_pct": (cobrado / costo - 1) * 100 if costo else 0.0,
                           "dias": dias_pond / o["cantidad"] if o["cantidad"] else 0.0,
                           "comisiones_ida_vuelta": com_compra + o["aranceles"], "compra_numero": compra_num})
    return lotes, ventas


def freno(ops: list[dict], ventas: list[dict], profit: float, cfg: dict) -> dict:
    """Señales de que estás operando de más (el costo de entrar y salir se come la ganancia)."""
    f = cfg.get("freno", {})
    hoy = date.today()
    lim_dia = f.get("max_operaciones_dia", 3)
    min_dias = f.get("venta_apurada_dias", 10)
    ops_hoy = [o for o in ops if o["fecha"].date() == hoy]
    ops_semana = [o for o in ops if (hoy - o["fecha"].date()).days < 7]
    com_hoy = sum(o["aranceles"] for o in ops_hoy)
    com_mes = sum(o["aranceles"] for o in ops if o["fecha"].date().replace(day=1) == hoy.replace(day=1))
    com_total = sum(o["aranceles"] for o in ops)
    apuradas = [v for v in ventas if v["dias"] < min_dias and (hoy - v["fecha"].date()).days < 7]
    avisos = []
    if len(ops_hoy) >= lim_dia:
        avisos.append(f"Hoy hiciste {len(ops_hoy)} operaciones (tu límite es {lim_dia}) y pagaste {_plata(com_hoy)} de comisiones.")
    for v in apuradas:
        avisos.append(f"Vendiste {v['simbolo']} a los {v['dias']:.0f} días de comprarla: entrar y salir te costó "
                      f"{_plata(v['comisiones_ida_vuelta'])} de comisiones y el resultado fue {_plata_signo(v['resultado'])}.")
    com_cerradas = sum(v["comisiones_ida_vuelta"] for v in ventas)
    bruto = profit + com_cerradas  # profit = resultado de lo que ya vendiste
    if com_cerradas > 0 and bruto > 0 and com_cerradas / bruto >= f.get("comisiones_vs_ganancia_alerta", 0.5):
        avisos.append(f"En lo que ya vendiste, las comisiones ({_plata(com_cerradas)}) se comieron el "
                      f"{com_cerradas / bruto * 100:.0f}% de lo que ganabas antes de comisiones ({_plata(bruto)}).")
    elif com_cerradas > 0 and bruto <= 0:
        avisos.append(f"En lo que ya vendiste, antes de comisiones ibas {_plata_signo(bruto)}; con las comisiones "
                      f"({_plata(com_cerradas)}) la pérdida es mayor.")
    return {"ops_hoy": len(ops_hoy), "ops_semana": len(ops_semana), "com_hoy": com_hoy, "com_mes": com_mes,
            "com_total": com_total, "apuradas": apuradas, "avisos": avisos, "limite": lim_dia}


def texto_freno(fr: dict) -> list[str]:
    L = ["🚦 Cómo venís operando:",
         f"   • Operaciones: {fr['ops_hoy']} hoy · {fr['ops_semana']} en los últimos 7 días",
         f"   • Comisiones: {_plata(fr['com_hoy'])} hoy · {_plata(fr['com_mes'])} este mes · {_plata(fr['com_total'])} en total"]
    if fr["avisos"]:
        L += [f"   ⚠️ {a}" for a in fr["avisos"]]
        L.append("   Recordá: las señales que usa el sistema funcionan manteniendo 2–3 meses. Cada compra + venta "
                 "cuesta ~1,3% más el spread; operar seguido obliga a ganar bastante solo para empatar.")
    else:
        L.append("   ✅ Sin señales de estar operando de más.")
    return L


def depositos_registrados() -> list[tuple[date, float]]:
    """Depósitos (positivos) y retiros (negativos) anotados, en orden."""
    p = REG / "depositos.csv"
    if not p.exists():
        return []
    return [(date.fromisoformat(r["fecha"][:10]), float(r["monto"])) for r in csv.DictReader(p.open())]


def aportes_reales(cfg: dict | None, por_caja: float, hasta: date | None = None) -> float:
    """Lo que pusiste de verdad: lo que tenías puesto al arrancar el registro + los depósitos y retiros anotados.
    Antes se calculaba con la caja (efectivo − ventas + compras), pero eso mete como "depositado" cualquier diferencia
    de liquidación (una venta que todavía no se acreditó, una compra que todavía no se debitó, un dividendo), y la
    ganancia daba menos de lo real. Si no hay base configurada, se usa la cuenta por caja como antes."""
    base = (cfg or {}).get("aportes_iniciales")
    if not base:
        return por_caja
    desde = date.fromisoformat(base["hasta"])
    return float(base["monto"]) + sum(m for d, m in depositos_registrados() if desde < d <= (hasta or date.today()))


def ops_en_pesos(ops: list[dict], ref=None, mep_hoy: float | None = None) -> list[dict]:
    """Las operaciones en dólares (comprás AL30 en pesos y vendés AL30D: el dólar MEP) se pasan a pesos al MEP
    de ese día y se cruzan con la especie en pesos. Ojo: YPFD es en pesos (nunca compraste "YPF")."""
    en_pesos = {o["simbolo"] for o in ops if o["tipo"] == "compra"}
    out = []
    for o in ops:
        s = o["simbolo"]
        if s.endswith("D") and s[:-1] in en_pesos and s not in en_pesos:
            fx = (ref.mep_en(o["fecha"].date()) if ref else None) or mep_hoy or 0
            o = {**o, "simbolo": s[:-1], "simbolo_original": s, "en_dolares": True,
                 "precio": o["precio"] * fx, "monto": o["monto"] * fx}
        out.append(o)
    return out


def calcular(iol, caja: dict, cartera: list[dict], puntas: dict, k: float, ref=None, cfg: dict | None = None) -> dict:
    mep_hoy = None
    if ref:
        try:
            mep_hoy = ref.mep_hoy()
        except Exception:  # noqa: BLE001
            _log.debug("ignorado en diario.py:180", exc_info=True)
            mep_hoy = None
    ops = ops_en_pesos(operaciones(iol), ref, mep_hoy)
    lotes, ventas = fifo(ops)
    compras_total = sum(o["monto"] + o["aranceles"] for o in ops if o["tipo"] == "compra")
    ventas_total = sum(o["monto"] - o["aranceles"] for o in ops if o["tipo"] == "venta")
    comisiones = sum(o["aranceles"] for o in ops)
    dolares = caja.get("dolares") or 0.0
    dolares_pesos = dolares * mep_hoy if dolares > 0.009 and mep_hoy else 0.0
    efectivo = caja.get("efectivo", 0.0) + dolares_pesos  # pesos + dólares al MEP de hoy
    aportes = aportes_reales(cfg, efectivo - ventas_total + compras_total)

    posiciones, valor_pos, no_realizado, costo_abierto = [], 0.0, 0.0, 0.0
    for a in cartera:
        sim = a["titulo"]["simbolo"]
        cant = float(a["cantidad"])
        q = puntas.get(sim) or {}
        precio = q.get("bid") or a.get("ultimoPrecio") or 0
        fuente = "punta compradora" if q.get("bid") else "último precio"
        valor = cant * precio * (1 - k)
        costo = sum(l[0] * l[1] for l in lotes.get(sim, [])) or cant * float(a["ppc"]) * (1 + k)
        ultimo = float(a.get("ultimoPrecio") or precio)
        ppc = float(a.get("ppc") or 0)
        valor_pos += valor
        no_realizado += valor - costo
        costo_abierto += costo
        posiciones.append({"simbolo": sim, "cantidad": cant, "precio": precio, "fuente": fuente,
                           "ultimo": float(a.get("ultimoPrecio") or precio),
                           "hora": q.get("hora"), "valor": valor, "costo": costo, "resultado": valor - costo,
                           # contra tu precio promedio de compra, al último precio (como lo muestra IOL): es la referencia
                           "ppc": ppc, "valor_mercado": cant * ultimo,
                           "res_ppc": cant * (ultimo - ppc) if ppc else valor - costo,
                           "res_ppc_pct": (ultimo / ppc - 1) * 100 if ppc else ((valor / costo - 1) * 100 if costo else 0.0),
                           "resultado_pct": (valor / costo - 1) * 100 if costo else 0.0})
    valor_total = efectivo + valor_pos
    profit = valor_total - aportes
    # con el último precio operado (el cierre, a la noche): las puntas van y vienen y ensucian la comparación diaria
    valor_cierre = efectivo + sum(p["cantidad"] * p["ultimo"] * (1 - k) for p in posiciones)
    realizado = sum(v["resultado"] for v in ventas)

    r = {"aportes": aportes, "efectivo": efectivo, "dolares": dolares, "dolares_pesos": dolares_pesos, "mep": mep_hoy,
         "valor_total": valor_total, "profit": profit,
         "profit_pct": profit / aportes * 100 if aportes else 0.0, "realizado": realizado,
         "no_realizado": no_realizado, "comisiones": comisiones, "ventas": ventas, "posiciones": posiciones,
         "ops": ops, "primera": ops[0]["fecha"].date() if ops else date.today(),
         "otros": profit - realizado - no_realizado,
         "valor_cierre": valor_cierre, "profit_cierre": valor_cierre - aportes}
    r["freno"] = freno(ops, ventas, realizado, cfg or {})
    r["valor_iol"] = float(caja.get("total") or 0)

    # ---- contra caución / dólar / inflación: qué habría pasado con la MISMA plata puesta en las mismas fechas
    if ref and aportes > 0:
        deps = depositos_registrados()
        inicial = aportes - sum(m for _, m in deps)
        # los retiros (negativos) restan: esa plata dejó de estar invertida desde ese día
        tramos = [(r["primera"], inicial)] + [(d, m) for d, m in deps if m]
        cau = sum(m * (1 + ref.caucion_acumulada(d) / 100) for d, m in tramos)
        mep_hoy = ref.mep_hoy()
        dol = sum(m * (mep_hoy / ref.mep_en(d)) for d, m in tramos if ref.mep_en(d)) if mep_hoy else None
        inf = sum(m * (1 + (ref.inflacion_acumulada(d)[0] or 0) / 100) for d, m in tramos)
        r["vs"] = {"caucion": cau, "dolar": dol, "inflacion": inf, "desde": r["primera"]}
    return r


def calcular_portfolio(r: dict, anterior: dict | None, historia: list[dict]) -> dict:
    """Cuánto cambió el VALOR de tu cartera (acciones a lo que te pagan + efectivo), sin contar depósitos:
    cambio = ganancia total de hoy − ganancia total de antes (ganancia total = valor − plata que pusiste)."""
    out = {"primera": r.get("primera"), "valor": r["valor_total"], "total": r["profit"], "total_pct": r["profit_pct"], "en_acciones": r["no_realizado"]}

    def desde(fila):
        """Compara a precio de cierre los dos días (los días reconstruidos ya están a precio de cierre).
        Si el día de antes no tiene ese dato, no inventa: devuelve None."""
        try:
            if fila.get("profit_cierre"):
                prev_profit, prev_valor = float(fila["profit_cierre"]), float(fila["valor_cierre"])
            elif fila.get("estimado"):
                prev_profit, prev_valor = float(fila["profit"]), float(fila["valor_total"])
            else:
                return None, None
        except (TypeError, ValueError, KeyError):
            return None, None
        dif = r["profit_cierre"] - prev_profit
        return dif, (dif / prev_valor * 100 if prev_valor else None)

    if anterior:
        out["dia"], out["dia_pct"] = desde(anterior)
    hoy = date.today()
    hace7 = [f for f in historia if f.get("fecha") and (hoy - date.fromisoformat(f["fecha"])).days >= 7]
    if hace7:
        out["semana"], out["semana_pct"] = desde(hace7[-1])
    return out


def _hace(primera) -> str:
    """'hace 6 días' desde tu primera operación ('' si no se sabe)."""
    if not primera:
        return ""
    if isinstance(primera, datetime):
        primera = primera.date()
    elif isinstance(primera, str):
        primera = date.fromisoformat(primera[:10])
    n = (date.today() - primera).days
    return "arrancaste hoy" if n <= 0 else f"hace {n} {'día' if n == 1 else 'días'}"


def lineas_portfolio(pf: dict | None) -> list[str]:
    if not pf:
        return []
    L = []
    if pf.get("dia") is None:
        L.append("Tu cartera: desde mañana te digo cuánto subió o bajó cada día (hoy empiezo a guardar el precio de cierre).")
    if pf.get("dia") is not None:
        L.append(f"{'📈' if pf['dia'] >= 0 else '📉'} Tu cartera hoy: {'subió' if pf['dia'] >= 0 else 'bajó'} "
                 f"{_plata(abs(pf['dia']))} ({_p(pf['dia_pct'] or 0)}), sin contar la plata que cargaste.")
    if pf.get("semana") is not None:
        L.append(f"En los últimos 7 días: {_plata_signo(pf['semana'])} ({_p(pf['semana_pct'] or 0)}).")
    h = _hace(pf.get("primera"))
    L.append(f"Desde que empezaste{f' ({h})' if h else ''}: {_plata_signo(pf['total'])} ({_p(pf['total_pct'])}), contando lo vendido y lo que tenés.")
    L.append(f"De eso, en las acciones que todavía tenés: {_plata_signo(pf['en_acciones'])} (no es plata en mano hasta que vendas).")
    return L


DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def _sin_cero(t: str) -> str:
    return t.replace(",00", "")


def _ent(x: float) -> str:
    """$1.234 (sin centavos, para leer rápido)."""
    return _sin_cero(_plata(round(x)))


def _ent_signo(x: float) -> str:
    return _sin_cero(_plata_signo(round(x)))


def cambios_periodo(historia: list[dict], desde: date, hasta: date | None = None) -> list[tuple[date, float, float | None]]:
    """Cuánto subió o bajó la cartera cada día entre dos fechas (sin contar depósitos). Usa el cierre anterior a
    'desde' como base, así el primer día también cuenta."""
    import graficos as G
    previas = [f for f in historia if f.get("fecha") and date.fromisoformat(f["fecha"]) < desde]
    dentro = [f for f in historia if f.get("fecha") and desde <= date.fromisoformat(f["fecha"]) <= (hasta or date.max)]
    return [c for c in G.cambios_por_dia(previas[-1:] + dentro) if c[0] >= desde]


def contra_alternativas(historia: list[dict], desde: date, hasta: date | None = None) -> list[tuple[str, float, float]]:
    """En el período: cuánto cambió tu cuenta (sin contar depósitos) y cuánto hubiera cambiado la misma plata en
    caución, dólar MEP o al ritmo de la inflación. [(nombre, cuenta, alternativa)]"""
    previas = [f for f in historia if f.get("fecha") and date.fromisoformat(f["fecha"]) < desde]
    dentro = [f for f in historia if f.get("fecha") and desde <= date.fromisoformat(f["fecha"]) <= (hasta or date.max)]
    filas = previas[-1:] + dentro
    out = []
    for clave, nombre in (("caucion", "la caución"), ("dolar", "el dólar MEP"), ("inflacion", "la inflación")):
        con = [f for f in filas if f.get(clave)]
        if len(con) < 2:
            continue
        x, y = con[0], con[-1]
        if x.get("profit_cierre") and y.get("profit_cierre"):  # a precio de cierre, igual que el día por día
            cuenta = float(y["profit_cierre"]) - float(x["profit_cierre"])
        else:
            cuenta = (float(y["valor_total"]) - float(y["aportes"])) - (float(x["valor_total"]) - float(x["aportes"]))
        alt = (float(y[clave]) - float(y["aportes"])) - (float(x[clave]) - float(x["aportes"]))
        out.append((nombre, cuenta, alt))
    return out


def linea_alternativas(alt: list[tuple[str, float, float]]) -> str:
    """'✅ Le ganaste a la caución: tu cuenta +$500, la caución +$300' (una línea por alternativa)."""
    L = []
    for n, c, a in alt:
        art = n.replace("la ", "a la ", 1) if n.startswith("la ") else n.replace("el ", "al ", 1)
        L.append(f"{'✅ Le ganaste' if c >= a else '❌ Perdiste contra'} {art if c >= a else n}: "
                 f"tu cuenta {_ent_signo(c)}, {n} {_ent_signo(a)}.")
    return "\n".join(L)


def depositos_entre(desde: date, hasta: date | None = None) -> float:
    try:
        return sum(m for d, m in depositos_registrados() if desde <= d <= (hasta or date.max))
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en diario.py:361", exc_info=True)
        return 0.0


def lineas_posiciones(r: dict) -> list[str]:
    """Una línea por cosa que tenés: 🟢/🔴, cuánto vale, cuánto gana o pierde contra tu precio promedio de compra
    (como IOL) y qué parte de la cuenta es."""
    tot = r.get("valor_total") or sum(x["valor"] for x in r.get("posiciones", [])) or 1
    L = []
    for x in sorted(r.get("posiciones", []), key=lambda x: -x["valor"]):
        g, gp = vs_compra(x)
        L.append(f"{'🟢' if g >= 0 else '🔴'} {x['simbolo']}: {_ent_signo(g)} ({_p(gp)})"
                 + (f" · compraste a {_ent(x['ppc'])}, hoy {_ent(x.get('ultimo') or x['precio'])}" if x.get("ppc") else "")
                 + f" · {x['valor'] / tot * 100:.0f}% de la cuenta")
    return L


def armar_semanal(r: dict, historia: list[dict] | None = None, cierre: bool = True) -> tuple[str, str]:
    """Resumen de la semana para Telegram, en bloques cortos: cuánto se movió la cartera (y cada día), cómo viene
    cada cosa que tenés, qué operaste, contra la caución, lo que viene y el total desde que empezaste."""
    hoy = date.today()
    lunes = hoy - timedelta(days=hoy.weekday())
    pf = r.get("portfolio") or {}
    cambios = cambios_periodo(historia, lunes) if historia else []
    if cambios:
        sem = sum(c[1] for c in cambios)
        base = next((float(f["valor_cierre"] or f["valor_total"]) for f in reversed(historia)
                     if f.get("fecha") and date.fromisoformat(f["fecha"]) < lunes and (f.get("valor_cierre") or f.get("valor_total"))), None)
        sem_pct = sem / base * 100 if base else (pf.get("semana_pct") or 0)
    else:
        sem, sem_pct = pf.get("semana"), pf.get("semana_pct") or 0
    P = []
    if sem is not None:
        P.append(("Buenas noticias: " if sem >= 0 else "Atención: ") +
                 f"Esta semana tu cartera {'subió' if sem >= 0 else 'bajó'} {_ent(abs(sem))} "
                 f"({_p(sem_pct)}), sin contar la plata que cargaste.")
    else:
        P.append("Esta semana todavía no tengo cómo comparar el valor de tu cartera (empecé a guardar el cierre hace poco).")
    if cambios:
        dias = [f"{DIAS[d.weekday()][:3]} {d:%d/%m}: {_ent_signo(v)}" + (f" ({_p(pc)})" if pc is not None else "")
                for d, v, pc in cambios]
        bloque = "📊 Día por día\n" + "\n".join(dias)
        if len(cambios) >= 2:
            mejor, peor = max(cambios, key=lambda c: c[1]), min(cambios, key=lambda c: c[1])
            bloque += (f"\nMejor día: el {DIAS[mejor[0].weekday()]} ({_ent_signo(mejor[1])}); "
                       f"peor: el {DIAS[peor[0].weekday()]} ({_ent_signo(peor[1])}).")
        P.append(bloque)
    pos = lineas_posiciones(r)
    if pos:
        en_mano = sum(x["resultado"] for x in r.get("posiciones", []))
        P.append("💼 Lo que tenés (contra tu precio promedio de compra, como en IOL)\n" + "\n".join(pos)
                 + f"\nSi vendieras todo ya, con comisiones: {_ent_signo(en_mano)}.")
    ventas = [v for v in r.get("ventas", []) if v["fecha"].date() >= lunes]
    ops = [o for o in r.get("ops", []) if o["fecha"].date() >= lunes]
    mov = []
    if ventas:
        res = sum(v["resultado"] for v in ventas)
        mov.append(f"Vendiste {len(ventas)} {'vez' if len(ventas) == 1 else 'veces'} y te dejó {_ent_signo(res)}, ya con comisiones.")
        if len(ventas) >= 2:
            mj = max(ventas, key=lambda v: v["resultado"])
            mov.append(f"La mejor venta: {mj['simbolo']} ({_ent_signo(mj['resultado'])}).")
    if ops:
        com = sum(o.get("aranceles", 0) for o in ops)
        mov.append(f"Operaste {len(ops)} {'vez' if len(ops) == 1 else 'veces'} en la semana"
                   + (f" y pagaste {_ent(com)} de comisiones." if com > 0.5 else "."))
    else:
        mov.append("No operaste en la semana.")
    dep = depositos_entre(lunes) if historia is not None else 0.0
    if abs(dep) > 1:
        mov.append(f"{'Cargaste' if dep > 0 else 'Sacaste'} {_ent(abs(dep))} {'a' if dep > 0 else 'de'} la cuenta.")
    P.append("🔁 Movimientos\n" + "\n".join(mov))
    alt = contra_alternativas(historia, lunes) if historia else []
    if alt:
        P.append("⚖️ Contra otras opciones (en la semana, con la misma plata)\n" + linea_alternativas(alt))
    if r.get("balances"):
        P.append("📆 Lo que viene\n" + "\n".join(f"• {b}" for b in r["balances"]))
    h = _hace(r.get("primera"))
    P.append(f"Desde que empezaste{f' ({h})' if h else ''}: {_ent_signo(pf.get('total', r['profit']))} ({_p(pf.get('total_pct', r['profit_pct']))}).")
    if cierre:
        P.append("Buen fin de semana. El lunes retomo el seguimiento del mercado.")
    asunto = f"📅 Tu semana ({lunes:%d/%m} al {hoy:%d/%m})"
    return asunto, "\n\n".join(P)


def guardar_historia(r: dict) -> dict | None:
    """Guarda el valor del día en registro/diario.csv y devuelve el del día anterior."""
    REG.mkdir(exist_ok=True)
    p = REG / "diario.csv"
    filas = list(csv.DictReader(p.open())) if p.exists() else []
    hoy = str(date.today())
    anterior = next((f for f in reversed(filas) if f["fecha"] != hoy), None)
    if date.today().weekday() >= 5:  # sábado/domingo: el mercado no opera, no se agrega un punto al historial
        return anterior
    v = r.get("vs", {})
    filas = [f for f in filas if f["fecha"] != hoy] + [{
        "fecha": hoy, "aportes": round(r["aportes"], 2), "valor_total": round(r["valor_total"], 2),
        "profit": round(r["profit"], 2), "realizado": round(r["realizado"], 2), "comisiones": round(r["comisiones"], 2),
        "caucion": round(v["caucion"], 2) if v.get("caucion") else "", "dolar": round(v["dolar"], 2) if v.get("dolar") else "",
        "inflacion": round(v["inflacion"], 2) if v.get("inflacion") else "", "estimado": "",
        "valor_cierre": round(r["valor_cierre"], 2), "profit_cierre": round(r["profit_cierre"], 2)}]
    escribir_historia(filas)
    return anterior


CAMPOS_HIST = ["fecha", "aportes", "valor_total", "profit", "realizado", "comisiones", "caucion", "dolar", "inflacion", "estimado",
               "valor_cierre", "profit_cierre"]


def leer_historia() -> list[dict]:
    p = REG / "diario.csv"
    return list(csv.DictReader(p.open())) if p.exists() else []


def escribir_historia(filas: list[dict]) -> None:
    REG.mkdir(exist_ok=True)
    filas = sorted(filas, key=lambda f: f["fecha"])
    with (REG / "diario.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CAMPOS_HIST, extrasaction="ignore")
        w.writeheader()
        for x in filas:
            w.writerow({c: x.get(c, "") for c in CAMPOS_HIST})


def reconstruir_historia(iol, r: dict, k: float, ref=None) -> int:
    """Completa los días anteriores que falten (desde tu primera operación) con tus operaciones reales
    y los precios de CIERRE de cada día. Quedan marcados como estimados. Devuelve cuántos días agregó."""
    filas = leer_historia()
    tengo = {f["fecha"] for f in filas}
    ops = r["ops"]
    if not ops:
        return 0
    desde, hoy = r["primera"], date.today()
    deps = depositos_registrados()
    inicial = r["aportes"] - sum(m for _, m in deps)
    cierres: dict[str, dict[str, float]] = {}
    for sim in {o["simbolo"] for o in ops}:
        for aj in ("ajustada", "sinAjustar"):
            try:
                serie = iol.get(f"/api/v2/bcba/Titulos/{sim}/Cotizacion/seriehistorica/{desde}/{hoy}/{aj}") or []
            except Exception:  # noqa: BLE001
                _log.debug("ignorado en diario.py:500", exc_info=True)
                serie = []
            if serie:
                break
        cierres[sim] = {x["fechaHora"][:10]: float(x["ultimoPrecio"]) for x in serie if x.get("ultimoPrecio")}
    dias = sorted({d for c in cierres.values() for d in c if desde.isoformat() <= d < hoy.isoformat()})
    nuevas = 0
    for d in dias:
        if d in tengo:
            continue
        dd = date.fromisoformat(d)
        hasta = [o for o in ops if o["fecha"].date() <= dd]
        cant: dict[str, float] = {}
        caja = inicial + sum(m for f_, m in deps if f_ <= dd)
        aportes_d = caja
        for o in hasta:
            if o["tipo"] == "compra":
                cant[o["simbolo"]] = cant.get(o["simbolo"], 0) + o["cantidad"]
                caja -= o["monto"] + o["aranceles"]
            else:
                cant[o["simbolo"]] = cant.get(o["simbolo"], 0) - o["cantidad"]
                caja += o["monto"] - o["aranceles"]
        valor = caja
        for sim, q in cant.items():
            if q > 1e-9:
                precio = cierres.get(sim, {}).get(d) or next(
                    (cierres[sim][x] for x in sorted(cierres.get(sim, {}), reverse=True) if x <= d), 0)
                valor += q * precio * (1 - k)
        if dd.weekday() >= 5:
            continue
        _, ventas_d = fifo(hasta)
        fila = {"fecha": d, "aportes": round(aportes_d, 2), "valor_total": round(valor, 2),
                "profit": round(valor - aportes_d, 2), "realizado": round(sum(x["resultado"] for x in ventas_d), 2),
                "comisiones": round(sum(o["aranceles"] for o in hasta), 2), "estimado": "1"}
        if ref:
            tramos = [(desde, inicial)] + [(f_, m) for f_, m in deps if f_ <= dd]
            fila["caucion"] = round(sum(m * (1 + ref.caucion_acumulada(a, dd) / 100) for a, m in tramos), 2)
            mep_d = ref.mep_en(dd)
            if mep_d:
                fila["dolar"] = round(sum(m * mep_d / ref.mep_en(a) for a, m in tramos if ref.mep_en(a)), 2)
        filas.append(fila)
        nuevas += 1
    if nuevas:
        escribir_historia(filas)
    return nuevas


def armar_html(texto: str, cids: list[str]) -> str:
    """El mismo texto, en HTML simple, con los gráficos después del primer bloque (el veredicto)."""
    import html
    bloques = texto.split("\n\n")
    def bloque(b):
        lineas = []
        for ln in b.split("\n"):
            sangria = len(ln) - len(ln.lstrip(" "))
            t = html.escape(ln.strip())
            if ln.startswith(("✅", "❌")):
                color = "#1a9850" if ln.startswith("✅") else "#d73027"
                lineas.append(f'<div style="font-size:20px;font-weight:700;color:{color};margin-bottom:4px">{t}</div>')
            else:
                lineas.append(f'<div style="padding-left:{sangria * 6}px">{t}</div>')
        return '<div style="margin:0 0 16px 0">' + "".join(lineas) + "</div>"
    imgs = "".join(f'<img src="cid:{c}" style="width:100%;max-width:640px;display:block;margin:0 0 14px 0">' for c in cids)
    cuerpo = bloque(bloques[0]) + imgs + "".join(bloque(b) for b in bloques[1:])
    return ('<div style="font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;font-size:14px;'
            f'line-height:1.45;color:#222;max-width:660px">{cuerpo}</div>')


def armar_mail(r: dict, anterior: dict | None, ref=None, consejos: list[str] | None = None,
               mercado_txt: str = "") -> tuple[str, str]:
    """Versión SIMPLE (texto plano, por si tu correo no muestra el diseño)."""
    hoy = date.today()
    v = r["ventas"]
    gana = r["realizado"] >= 0
    L = lineas_portfolio(r.get("portfolio"))
    if L:
        L.append("")
    # 1) veredicto (solo lo vendido)
    if not v:
        L.append("Todavía no vendiste nada: no hay ganancia ni pérdida realizada.")
    elif gana:
        L.append(f"✅ Con lo que vendiste ganaste {_plata_signo(r['realizado'])}")
    else:
        L.append(f"❌ Con lo que vendiste perdiste {_plata_signo(r['realizado'])}")
    # 2) hoy, en una línea
    ops_hoy = [o for o in r["ops"] if o["fecha"].date() == hoy]
    ventas_hoy = [x for x in v if x["fecha"].date() == hoy]
    compras_hoy = [o for o in ops_hoy if o["tipo"] == "compra"]
    if ops_hoy:
        partes = []
        if ventas_hoy:
            partes.append(f"vendiste {len(ventas_hoy)} ({_plata_signo(sum(x['resultado'] for x in ventas_hoy))})")
        if compras_hoy:
            partes.append(f"compraste {len(compras_hoy)}")
        L.append("Hoy " + " y ".join(partes) + ".")
    else:
        L.append("Hoy no operaste.")
    L.append("")  # ← acá van los gráficos

    # 3) la cuenta, en dos líneas
    L.append(f"Si vendieras todo hoy cobrarías {_plata(r['valor_total'])}.")
    if r.get("valor_iol") and r["valor_iol"] - r["valor_total"] > 1:
        L.append(f"(IOL muestra {_plata(r['valor_iol'])} porque usa el último precio y no resta la comisión de venta.)")
    if "vs" in r and r["vs"].get("caucion"):
        dif = r["valor_total"] - r["vs"]["caucion"]
        L.append(f"Contra haber dejado la plata en caución: {'vas ' + _plata_signo(dif) + ' mejor ✅' if dif >= 0 else 'vas ' + _plata(abs(dif)) + ' peor ❌'}")
    L.append("")
    pos = lineas_posiciones(r)
    if pos:
        L += ["Lo que tenés (contra tu precio promedio de compra, como en IOL):"] + pos + [""]

    if mercado_txt:
        L += [f"Mercado hoy: {mercado_txt}", ""]
    if r.get("noticias"):
        L.append("Noticias de lo que tenés:")
        L += [f"• {sim} ({tono}): {txt}" for sim, tono, txt in r["noticias"]]
        L.append("")
    if r.get("niveles"):
        L.append("Rango normal de esta semana (lo que te pagan):")
        for sim, nv in r["niveles"]:
            L.append(f"• {sim}: {_plata(nv['minimo']).replace(',00', '')} – {_plata(nv['maximo']).replace(',00', '')}")
        L.append("")
    if consejos:
        L += ["Consejos:"] + [f"• {c}" for c in consejos] + [""]
    if r.get("piloto"):
        L += ["🤖 PILOTO AUTOMÁTICO"] + r["piloto"] + [""]
    import frases as F
    t, autor = F.del_dia()
    L += [f"La frase del día: “{t}” — {autor}", ""]
    L.append("Es un resumen automático, no una recomendación.")
    asunto = (f"IOL {hoy:%d/%m}: con lo vendido {'ganaste' if gana else 'perdiste'} {_plata_signo(r['realizado'])}"
              if v else f"IOL {hoy:%d/%m}: todavía no vendiste nada")
    pf = r.get("portfolio") or {}
    if pf.get("dia") is not None:
        asunto = f"IOL {hoy:%d/%m}: tu cartera {_plata_signo(pf['dia'])} hoy" + (f" · vendido {_plata_signo(r['realizado'])}" if v else "")
    return asunto, "\n".join(L)


MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
         "octubre", "noviembre", "diciembre"]


NOMBRE_MOTIVO = {"senal": "por una señal del sistema", "noticia": "por una noticia", "corazonada": "por corazonada",
                 "diversificar": "para diversificar", "objetivo": "porque llegó a tu objetivo", "plata": "porque necesitabas la plata",
                 "otro": "por otro motivo", "propia": "por tu cuenta (sin alerta del sistema)"}


def decisiones(ventas: list[dict], motivos: dict) -> list[str]:
    """Cómo te fue según POR QUÉ compraste: siguiendo una alerta o por tu cuenta (lo detecta decisiones.py)."""
    grupos: dict[str, list[dict]] = {}
    for v in ventas:
        m = (motivos.get(str(v.get("compra_numero"))) or {}).get("motivo")
        if m:
            grupos.setdefault(m, []).append(v)
    L = []
    for m, vs in sorted(grupos.items(), key=lambda kv: -sum(x["resultado"] for x in kv[1])):
        res = sum(x["resultado"] for x in vs)
        g = sum(1 for x in vs if x["resultado"] > 0)
        L.append(f"Lo que compraste {NOMBRE_MOTIVO.get(m, m)}: {len(vs)} {'venta' if len(vs) == 1 else 'ventas'}, "
                 f"{g} con ganancia, en total {_plata_signo(res)}.")
    return L


def armar_mensual(r: dict, historia: list[dict], anio: int, mes: int, motivos: dict | None = None,
                  reglas_reales: list[str] | None = None, proyeccion: list[str] | None = None) -> tuple[str, str, list[dict]]:
    """Resumen simple de un mes: lo que ganaste/perdiste con lo vendido, comisiones, y contra la caución."""
    nombre = MESES[mes - 1]
    del_mes = lambda f: f.year == anio and f.month == mes  # noqa: E731
    ventas = [x for x in r["ventas"] if del_mes(x["fecha"])]
    ops = [o for o in r["ops"] if del_mes(o["fecha"])]
    res = sum(x["resultado"] for x in ventas)
    com = sum(o["aranceles"] for o in ops)
    L = []
    if not ventas:
        L.append(f"En {nombre} no vendiste nada: no hubo ganancia ni pérdida realizada.")
    elif res >= 0:
        L.append(f"✅ En {nombre}, con lo que vendiste ganaste {_plata_signo(res)}")
    else:
        L.append(f"❌ En {nombre}, con lo que vendiste perdiste {_plata_signo(res)}")
    if ventas:
        g = sum(1 for x in ventas if x["resultado"] > 0)
        L.append(f"{len(ventas)} {'venta' if len(ventas) == 1 else 'ventas'}: {g} con ganancia y {len(ventas) - g} con pérdida.")
    if len(ventas) >= 2:
        mj, pj = max(ventas, key=lambda x: x["resultado"]), min(ventas, key=lambda x: x["resultado"])
        L.append(f"La mejor: {mj['simbolo']} ({_plata_signo(mj['resultado'])}, {_p(mj['resultado_pct'])}). "
                 f"La peor: {pj['simbolo']} ({_plata_signo(pj['resultado'])}, {_p(pj['resultado_pct'])}).")
    L.append("")  # ← gráficos
    inicio = date(anio, mes, 1)
    fin = (date(anio + (mes == 12), mes % 12 + 1, 1) - timedelta(days=1))
    cambios = cambios_periodo(historia, inicio, fin)
    if cambios:
        tot = sum(c[1] for c in cambios)
        arriba = sum(1 for c in cambios if round(c[1]) > 0)
        abajo = sum(1 for c in cambios if round(c[1]) < 0)
        mejor, peor = max(cambios, key=lambda c: c[1]), min(cambios, key=lambda c: c[1])
        L.append(f"Tu cartera en el mes, sin contar lo que cargaste: {_plata_signo(tot)}. "
                 f"{arriba} {'día' if arriba == 1 else 'días'} arriba y {abajo} abajo; "
                 f"el mejor fue el {mejor[0]:%d/%m} ({_plata_signo(mejor[1])}) y el peor el {peor[0]:%d/%m} ({_plata_signo(peor[1])}).")
    alt = contra_alternativas(historia, inicio, fin)
    if alt:
        L += ["Contra otras opciones (la misma plata, en el mes):"] + ["• " + x for x in linea_alternativas(alt).split("\n")]
    dep = depositos_entre(inicio, fin)
    if abs(dep) > 1:
        L.append(f"En el mes {'cargaste' if dep > 0 else 'sacaste'} {_plata(abs(dep))} (no cuenta como ganancia).")
    L.append(f"Operaste {len(ops)} {'vez' if len(ops) == 1 else 'veces'} y pagaste {_plata(com)} de comisiones.")
    dec = decisiones(ventas, motivos or {})
    if dec:
        L += [""] + ["Según por qué compraste:"] + dec
    if reglas_reales:
        L += [""] + ["Cómo vienen las reglas con plata real (alertas ya cerradas):"] + reglas_reales
    if proyeccion:
        L += [""] + proyeccion
    if ventas:
        dias = sum(x["dias"] for x in ventas) / len(ventas)
        L.append(f"En promedio tuviste cada acción {dias:.0f} días antes de venderla"
                 + (" (las señales del sistema funcionan manteniendo 2–3 meses)." if dias < 20 else "."))
    import frases as F
    t, autor = F.del_dia()
    L += ["", f"La frase del día: “{t}” — {autor}", "", "Es un resumen automático, no una recomendación."]
    asunto = (f"IOL {nombre}: con lo vendido {'ganaste' if res >= 0 else 'perdiste'} {_plata_signo(res)}"
              if ventas else f"IOL {nombre}: no vendiste nada")
    return asunto, "\n".join(L), ventas


# ------------------------------------------------------------------ diseño del mail (HTML para clientes de correo)
def _e(t: str) -> str:
    import html
    return html.escape(t)


def _bloque_frase() -> str:
    import frases as F
    t, autor = F.del_dia()
    return ('<div style="padding:20px 24px;border-top:1px solid #eef0f3;text-align:center">'
            '<div style="font-size:12px;letter-spacing:.04em;text-transform:uppercase;color:#6b7280;font-weight:600;'
            'margin-bottom:8px">La frase del día</div>'
            f'<div style="font-size:16px;font-style:italic;color:#1f2937;line-height:1.5">“{_e(t)}”</div>'
            f'<div style="font-size:13px;color:#6b7280;margin-top:6px">— {_e(autor)}</div></div>')


def tarjeta_html(fecha_txt: str, etiqueta: str, monto: str | None, positivo: bool | None, sublinea: str,
                 secciones: list[tuple[str, str]], pie: str) -> str:
    """Tarjeta sobria: encabezado, resultado grande, y secciones con título. Todo con estilos en línea."""
    color = "#1a7f45" if positivo else "#c0392b" if positivo is False else "#333"
    hero = (f'<div style="font-size:13px;color:#6b7280;margin-bottom:4px">{_e(etiqueta)}</div>'
            + (f'<div style="font-size:34px;font-weight:700;color:{color};line-height:1.1">{_e(monto)}</div>' if monto else "")
            + f'<div style="font-size:15px;color:#374151;margin-top:6px">{_e(sublinea)}</div>')
    cuerpo = ""
    for titulo, contenido in secciones:
        if not contenido:
            continue
        cuerpo += ('<div style="padding:18px 24px;border-top:1px solid #eef0f3">'
                   + (f'<div style="font-size:12px;letter-spacing:.04em;text-transform:uppercase;color:#6b7280;'
                      f'font-weight:600;margin-bottom:10px">{_e(titulo)}</div>' if titulo else "")
                   + contenido + "</div>")
    return (
        '<div style="background:#f3f4f6;padding:24px 0;font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif">'
        '<div style="max-width:640px;margin:0 auto;background:#ffffff;border:1px solid #e5e7eb;border-radius:10px;overflow:hidden">'
        f'<div style="padding:16px 24px;background:#111827;color:#f9fafb;font-size:14px">'
        f'<b>Tu resumen de IOL</b><span style="float:right;color:#9ca3af">{_e(fecha_txt)}</span></div>'
        f'<div style="padding:22px 24px">{hero}</div>'
        f'{cuerpo}'
        f'{_bloque_frase()}'
        f'<div style="padding:14px 24px;background:#f9fafb;color:#9ca3af;font-size:12px;border-top:1px solid #eef0f3">{_e(pie)}</div>'
        '</div></div>')


def _fila(etq: str, val: str, color: str = "#111827") -> str:
    return (f'<table style="width:100%;border-collapse:collapse;font-size:15px"><tr>'
            f'<td style="padding:4px 0;color:#374151">{_e(etq)}</td>'
            f'<td style="padding:4px 0;text-align:right;font-weight:600;color:{color}">{_e(val)}</td></tr></table>')


def _img(cid: str) -> str:
    return f'<img src="cid:{cid}" style="width:100%;max-width:592px;display:block;margin:0 0 8px 0" alt="">'


def vs_compra(x: dict) -> tuple[float, float]:
    """(ganancia, %) contra tu precio promedio de compra, al último precio (como IOL). Si no hay datos, la neta."""
    if "res_ppc" in x:
        return x["res_ppc"], x["res_ppc_pct"]
    return x["resultado"], x["resultado_pct"]


def texto_en_mano(x: dict) -> str:
    """'Compraste a $1.000 promedio, hoy $990 · si vendés ya te quedan $9.783 (-$284 con comisiones y punta)'."""
    partes = []
    if x.get("ppc"):
        partes.append(f"compraste a {_ent(x['ppc'])} promedio, hoy {_ent(x.get('ultimo') or x['precio'])}")
    partes.append(f"si vendés ya te quedan {_ent(x['valor'])} ({_ent_signo(x['resultado'])} con comisiones y punta)")
    t = " · ".join(partes)
    return t[0].upper() + t[1:]


def tabla_posiciones(r: dict) -> str:
    """Tabla: cada cosa que tenés, cuánto vale, cuánto gana o pierde contra tu precio promedio de compra (como IOL),
    qué parte de la cuenta es y, abajo en chico, lo que te quedaría en mano si vendieras ya."""
    pos = sorted(r.get("posiciones", []), key=lambda x: -x["valor"])
    if not pos:
        return ""
    tot = r.get("valor_total") or sum(x["valor"] for x in pos) or 1
    th = 'style="padding:6px 4px;text-align:{};color:#6b7280;font-weight:600;font-size:12px;border-bottom:1px solid #e5e7eb"'
    td = 'style="padding:6px 4px 2px 4px;text-align:{};font-size:14px;color:{}"'
    filas = ""
    for x in pos:
        g, gp = vs_compra(x)
        col = "#1a7f45" if g >= 0 else "#c0392b"
        peso = x["valor"] / tot * 100
        barra = (f'<div style="background:#eef2f7;height:6px;border-radius:3px;width:70px;display:inline-block;vertical-align:middle">'
                 f'<div style="background:#2c6fbb;height:6px;border-radius:3px;width:{min(70, max(2, round(peso * 0.7)))}px"></div></div>')
        filas += (f'<tr><td {td.format("left", "#111827")}><b>{_e(x["simbolo"])}</b></td>'
                  f'<td {td.format("right", "#111827")}>{_e(_ent(x.get("valor_mercado") or x["valor"]))}</td>'
                  f'<td {td.format("right", col)}><b>{_e(_ent_signo(g))}</b></td>'
                  f'<td {td.format("right", col)}>{_e(_p(gp))}</td>'
                  f'<td {td.format("right", "#374151")}>{peso:.0f}% {barra}</td></tr>'
                  f'<tr><td colspan="5" style="padding:0 4px 7px 4px;font-size:12px;color:#6b7280;border-bottom:1px solid #f3f4f6">'
                  f'{_e(texto_en_mano(x))}</td></tr>')
    tot_g = sum(vs_compra(x)[0] for x in pos)
    base = sum((x["ppc"] * x["cantidad"]) if x.get("ppc") and x.get("cantidad") else x["costo"] for x in pos)
    col = "#1a7f45" if tot_g >= 0 else "#c0392b"
    filas += (f'<tr><td {td.format("left", "#374151")}>Total</td>'
              f'<td {td.format("right", "#374151")}>{_e(_ent(sum(x.get("valor_mercado") or x["valor"] for x in pos)))}</td>'
              f'<td {td.format("right", col)}><b>{_e(_ent_signo(tot_g))}</b></td>'
              f'<td {td.format("right", col)}>{_e(_p(tot_g / base * 100 if base else 0))}</td><td {td.format("right", "#374151")}></td></tr>')
    en_mano = sum(x["resultado"] for x in pos)
    return ('<table style="width:100%;border-collapse:collapse">'
            f'<tr><th {th.format("left")}>Título</th><th {th.format("right")}>Vale hoy</th><th {th.format("right")}>Vs. tu compra</th>'
            f'<th {th.format("right")}>%</th><th {th.format("right")}>De la cuenta</th></tr>{filas}</table>'
            '<div style="font-size:12px;color:#6b7280;margin-top:8px;line-height:1.45">"Vs. tu compra": último precio contra tu '
            f'precio promedio de compra, igual que en IOL. Si vendieras todo ya, con comisiones y la oferta del comprador, '
            f'el resultado sería {_e(_ent_signo(en_mano))}.</div>')


def html_diario(r: dict, consejos: list[str], mercado_txt: str, cids: list[str]) -> str:
    hoy = date.today()
    v = r["ventas"]
    ops_hoy = [o for o in r["ops"] if o["fecha"].date() == hoy]
    ventas_hoy = [x for x in v if x["fecha"].date() == hoy]
    compras_hoy = [o for o in ops_hoy if o["tipo"] == "compra"]
    if ops_hoy:
        partes = []
        if ventas_hoy:
            partes.append(f"vendiste {len(ventas_hoy)} ({_plata_signo(sum(x['resultado'] for x in ventas_hoy))})")
        if compras_hoy:
            partes.append(f"compraste {len(compras_hoy)}")
        sub = "Hoy " + " y ".join(partes) + "."
    else:
        sub = "Hoy no operaste."
    if v:
        etq, monto, pos = "Resultado de todo lo que vendiste (ya con comisiones)", _plata_signo(r["realizado"]), r["realizado"] >= 0
    else:
        etq, monto, pos = "Todavía no vendiste nada", None, None

    cuenta = _fila("Si vendieras todo hoy cobrarías", _plata(r["valor_total"]))
    if "vs" in r and r["vs"].get("caucion"):
        dif = r["valor_total"] - r["vs"]["caucion"]
        cuenta += _fila("Comparado con dejarla en caución", ("mejor, " + _plata_signo(dif)) if dif >= 0 else ("peor, " + _plata_signo(dif)),
                        "#1a7f45" if dif >= 0 else "#c0392b")
    if r.get("valor_iol") and r["valor_iol"] - r["valor_total"] > 1:
        cuenta += (f'<div style="font-size:12px;color:#6b7280;margin-top:6px">IOL muestra {_e(_plata(r["valor_iol"]))} '
                   "porque usa el último precio operado y no descuenta la comisión de venta.</div>")

    pf = r.get("portfolio") or {}
    cartera_html = ""
    if pf:
        if pf.get("dia") is not None:
            cartera_html += _fila("Hoy (sin contar lo que cargaste)", f"{_plata_signo(pf['dia'])} ({_p(pf['dia_pct'] or 0)})",
                                  "#1a7f45" if pf["dia"] >= 0 else "#c0392b")
        if pf.get("semana") is not None:
            cartera_html += _fila("Últimos 7 días", f"{_plata_signo(pf['semana'])} ({_p(pf['semana_pct'] or 0)})",
                                  "#1a7f45" if pf["semana"] >= 0 else "#c0392b")
        h = _hace(pf.get("primera") or r.get("primera"))
        cartera_html += _fila(f"Desde que empezaste ({h})" if h else "Desde que empezaste", f"{_plata_signo(pf['total'])} ({_p(pf['total_pct'])})",
                              "#1a7f45" if pf["total"] >= 0 else "#c0392b")
        cartera_html += _fila("En las acciones que tenés (sin vender)", _plata_signo(pf["en_acciones"]),
                              "#1a7f45" if pf["en_acciones"] >= 0 else "#c0392b")
        cartera_html += _fila("Vale hoy (si vendieras todo)", _plata(pf["valor"]))
    # los gráficos de la cartera van con su sección; los de ventas, con las ventas
    de_cartera = [c for c in cids if c in ("plata", "dias")]
    cartera_html += "".join(_img(c) for c in de_cartera)
    graf = "".join(_img(c) for c in cids if c not in de_cartera)
    niveles = ""
    for sim, nv in r.get("niveles", []):
        extra = "".join(f" · tu objetivo {_plata(x).replace(',00', '')}" for x in nv["manual_suba"])
        niveles += (f'<div style="font-size:14px;color:#374151;margin-bottom:6px"><b>{_e(sim)}</b>: '
                    f'{_e(_plata(nv["minimo"]).replace(",00", ""))} – {_e(_plata(nv["maximo"]).replace(",00", ""))}{_e(extra)}</div>')
    if niveles:
        niveles = ('<div style="font-size:13px;color:#6b7280;margin-bottom:8px">Lo que suele moverse cada una en una semana '
                   '(lo que te pagan). Te aviso si toca el máximo estando en ganancia, o si toca el mínimo.</div>' + niveles)
    notis = "".join(f'<p style="margin:0 0 8px 0;font-size:15px;color:#1f2937"><b>{_e(sim)}</b> '
                    f'<span style="color:{"#1a7f45" if tono == "positivas" else "#c0392b"}">({tono})</span>: {_e(txt)}</p>'
                    for sim, tono, txt in r.get("noticias", []))
    cons = "".join(f'<p style="margin:0 0 10px 0;font-size:15px;line-height:1.5;color:#1f2937">{_e(x)}</p>' for x in consejos)
    piloto_html = "".join(f'<div style="font-size:14px;color:#374151;margin-bottom:4px">{_e(x)}</div>' for x in r.get("piloto") or [])
    secciones = [("Cuánto ganó o perdió tu cartera", cartera_html), ("Piloto automático", piloto_html),
                 ("Lo que tenés", tabla_posiciones(r)),
                 ("Mercado hoy", f'<div style="font-size:14px;color:#374151">{_e(mercado_txt)}</div>' if mercado_txt else ""),
                 ("Tus ventas", graf), ("Tu cuenta", cuenta), ("Noticias de lo que tenés (últimos días)", notis), ("Rango normal de esta semana", niveles), ("Consejos", cons)]
    return tarjeta_html(f"{hoy:%d/%m/%Y}", etq, monto, pos, sub, secciones,
                        "Resumen automático con tus datos de IOL. No es una recomendación de inversión.")


def html_mensual(texto: str, nombre_mes: str, res: float | None, cids: list[str]) -> str:
    lineas = [x for x in texto.split("\n") if x.strip() and not x.startswith(("✅", "❌", "Es un resumen", "La frase del día"))]
    sub = lineas[0] if lineas else ""
    resto = "".join(f'<p style="margin:0 0 8px 0;font-size:15px;color:#1f2937">{_e(x)}</p>' for x in lineas[1:])
    de_cartera = [c for c in cids if c in ("plata_mes", "dias_mes")]
    return tarjeta_html(nombre_mes.capitalize(), f"Resultado de lo que vendiste en {nombre_mes} (con comisiones)",
                        _plata_signo(res) if res is not None else None, (res >= 0) if res is not None else None, sub,
                        [("Tu cartera en el mes", "".join(_img(c) for c in de_cartera)),
                         ("Tus ventas del mes", "".join(_img(c) for c in cids if c not in de_cartera)),
                         ("El mes en pocas palabras", resto)],
                        "Resumen automático con tus datos de IOL. No es una recomendación de inversión.")
