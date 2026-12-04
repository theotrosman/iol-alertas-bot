"""
Medición real del sistema: ¿cómo te habría ido siguiendo TODAS las alertas de compra?

Para cada alerta de compra registrada (registro/alertas.csv):
  - Entrada: el precio al que el mail decía que comprabas (punta vendedora en ese momento).
  - Salida: al cumplirse el plazo de la regla (cierre de esa rueda) → "cerrada".
            Si todavía no se cumplió, se valúa a la punta compradora de ahora → "abierta".
  - Se restan comisiones de compra y venta.
  - Se compara contra caución, dólar MEP e inflación del mismo período, y contra lo que
    el backtest decía que se podía esperar.
"""
from __future__ import annotations

import csv
from datetime import date, datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
REGISTRO = BASE / "registro" / "alertas.csv"


def _p(x: float) -> str:
    return f"{x:+.1f}%".replace(".", ",")


def medir(cfg: dict, panel, cotiz: dict, ref, k: float, iol=None) -> dict | None:
    if not REGISTRO.exists():
        return None
    filas = [f for f in csv.DictReader(REGISTRO.open()) if f["tipo"] == "COMPRA"]
    if not filas:
        return None
    ops = []
    for f in filas:
        sim = f["simbolo"]
        entrada = float(f["precio_ejec"])
        dia = datetime.fromisoformat(f["fecha"]).date()
        h = int(f["horizonte"]) if f.get("horizonte") else None
        g = panel[(panel.simbolo == sim)].sort_values("fecha")
        posteriores = g[g.fecha.dt.date > dia]
        if h and len(posteriores) >= h:
            fila = posteriores.iloc[h - 1]
            salida, fin, estado = float(fila.c), fila.fecha.date(), "cerrada"
        else:
            q = cotiz.get(sim)
            if q is None and iol is not None:
                q = cotiz[sim] = iol.cotizacion(sim)
            if not q or not q.get("bid"):
                continue
            salida, fin, estado = float(q["bid"]), date.today(), "abierta"
        neto = ((salida * (1 - k)) / (entrada * (1 + k)) - 1) * 100
        op = {"simbolo": sim, "regla": f["regla"], "dia": dia, "fin": fin, "estado": estado, "neto": neto,
              "esperado": float(f["esperado_pct"]) if f.get("esperado_pct") else None}
        if ref:
            op["caucion"] = ref.caucion_acumulada(dia, fin)
            dv = ref.dolar_variacion(dia, ref.mep_en(fin) if estado == "cerrada" else None)
            op["dolar"] = dv
            inf, _ = ref.inflacion_acumulada(dia, fin)
            op["inflacion"] = inf
        ops.append(op)
    if not ops:
        return None

    def prom(xs):
        xs = [x for x in xs if x is not None]
        return sum(xs) / len(xs) if xs else None

    def resumen(lista):
        if not lista:
            return None
        r = {"n": len(lista), "ganadoras": sum(1 for o in lista if o["neto"] > 0),
             "neto": prom([o["neto"] for o in lista])}
        if ref:
            r["vs_caucion"] = prom([((1 + o["neto"] / 100) / (1 + o["caucion"] / 100) - 1) * 100 for o in lista])
            r["en_dolares"] = prom([((1 + o["neto"] / 100) / (1 + o["dolar"] / 100) - 1) * 100
                                    for o in lista if o.get("dolar") is not None])
            r["real"] = prom([((1 + o["neto"] / 100) / (1 + o["inflacion"] / 100) - 1) * 100
                              for o in lista if o.get("inflacion") is not None])
        r["esperado"] = prom([o["esperado"] for o in lista])
        return r

    cerr = [o for o in ops if o["estado"] == "cerrada"]
    abie = [o for o in ops if o["estado"] == "abierta"]
    monto = 10000
    return {"todas": resumen(ops), "cerradas": resumen(cerr), "abiertas": resumen(abie),
            "plata_10k": sum(monto * o["neto"] / 100 for o in ops), "monto": monto, "ops": ops}


def texto(m: dict | None, largo: bool = True) -> list[str]:
    if not m:
        return []
    t = m["todas"]
    L = []
    linea = (f"Alertas de compra: {t['n']} ({len([o for o in m['ops'] if o['estado'] == 'cerrada'])} cerradas, "
             f"{len([o for o in m['ops'] if o['estado'] == 'abierta'])} abiertas). Ganadoras: {t['ganadoras']} de {t['n']}. "
             f"Promedio {_p(t['neto'])} neto")
    if t.get("vs_caucion") is not None:
        linea += f", {_p(t['vs_caucion'])} contra la caución"
    L.append(linea + ".")
    if not largo:
        return L
    L.append(f"Si hubieras puesto ${m['monto']:,.0f} en cada una: {'+' if m['plata_10k'] >= 0 else '-'}"
             f"${abs(m['plata_10k']):,.0f} en total.".replace(",", "."))
    for nombre, clave in (("Cerradas (se cumplió el plazo)", "cerradas"), ("Abiertas (valuadas a precio de hoy)", "abiertas")):
        r = m[clave]
        if not r:
            continue
        partes = [f"{r['ganadoras']}/{r['n']} ganadoras", f"promedio {_p(r['neto'])}"]
        if r.get("vs_caucion") is not None:
            partes.append(f"vs caución {_p(r['vs_caucion'])}")
        if r.get("en_dolares") is not None:
            partes.append(f"en dólares {_p(r['en_dolares'])}")
        if r.get("real") is not None:
            partes.append(f"real {_p(r['real'])}")
        L.append(f"{nombre}: " + " · ".join(partes))
    r = m["cerradas"]
    if r and r.get("esperado") is not None:
        dif = r["neto"] - r["esperado"]
        veredicto = ("en línea con" if abs(dif) < 2 else "MEJOR que" if dif > 0 else "PEOR que")
        L.append(f"Comparado con el backtest: se esperaba {_p(r['esperado'])} y salió {_p(r['neto'])} → {veredicto} lo esperado.")
        if r["n"] < 10:
            L.append(f"(Todavía son pocas operaciones cerradas ({r['n']}): con menos de ~10 el resultado puede ser suerte.)")
    L.append("Detalle:")
    for o in sorted(m["ops"], key=lambda o: o["dia"], reverse=True)[:12]:
        L.append(f"   {o['dia']:%d/%m} {o['simbolo']:6s} {o['estado']:8s} {_p(o['neto'])}"
                 + (f" (caución {_p(o['caucion'])})" if o.get("caucion") is not None else ""))
    return L
