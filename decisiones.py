"""
Qué hiciste con cada alerta, sin que tengas que tocar ningún botón: se cruzan las alertas que mandó el sistema
(registro/alertas.csv y registro/avisos_venta.csv) con tus operaciones reales de IOL.

  - Alerta de COMPRA → si compraste ese título en los días siguientes: "compra" (con tu precio real).
                       Si no: "sin_plata" (cuando la alerta llegó no te alcanzaba para 1) o "no_compra".
  - Alerta/aviso de VENTA → si vendiste ese título en los días siguientes: "venta"; si no: "no_venta".
  - Lo que compraste o vendiste sin que haya una alerta antes: "propia" (por tu cuenta).

Una alerta sin operación recién se da por "no la compraste/vendiste" cuando pasó el plazo (VENTANA_DIAS).
"""
from __future__ import annotations

import csv
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent
ARCHIVOS = [BASE / "registro" / "alertas.csv", BASE / "registro" / "avisos_venta.csv"]
TZ = ZoneInfo("America/Argentina/Buenos_Aires")
VENTANA_DIAS = 4  # días corridos para considerar que seguiste la alerta (cubre un fin de semana)


def leer_alertas(archivos: list[Path] | None = None) -> list[dict]:
    """Una alerta por título, tipo y día (si se dispararon varias reglas juntas, cuenta una vez)."""
    vistas, out = set(), []
    for p in archivos or ARCHIVOS:
        if not p.exists():
            continue
        for f in csv.DictReader(p.open()):
            try:
                fecha = datetime.fromisoformat(f["fecha"])
            except (KeyError, ValueError):
                continue
            if fecha.tzinfo:
                fecha = fecha.astimezone(TZ).replace(tzinfo=None)  # las operaciones de IOL vienen en hora argentina
            clave = (f["simbolo"], f["tipo"], fecha.date())
            if clave in vistas:
                continue
            vistas.add(clave)
            disp = f.get("disponible")
            out.append({"fecha": fecha, "simbolo": f["simbolo"], "tipo": f["tipo"], "regla": f.get("regla", ""),
                        "precio": float(f["precio_ejec"]), "disponible": float(disp) if disp not in (None, "") else None})
    return sorted(out, key=lambda a: a["fecha"])


def cruzar(alertas: list[dict], ops: list[dict], k: float, ahora: datetime | None = None) -> tuple[list[dict], dict]:
    """ops: las de diario.operaciones() (fecha, simbolo, tipo compra/venta, cantidad, precio, numero).
    Devuelve (decisiones, motivos) — motivos con el formato del diario: {numero_operacion: {"motivo": ...}}."""
    ahora = ahora or datetime.now(TZ).replace(tzinfo=None)
    usadas: set[str] = set()
    decis, motivos = [], {}
    for a in alertas:
        quiere = "compra" if a["tipo"] == "COMPRA" else "venta"
        hasta = a["fecha"] + timedelta(days=VENTANA_DIAS)
        op = next((o for o in ops if o["numero"] not in usadas and o["simbolo"] == a["simbolo"] and o["tipo"] == quiere
                   and a["fecha"] - timedelta(minutes=30) <= o["fecha"] <= hasta), None)
        base = {"sim": a["simbolo"], "fecha": a["fecha"].isoformat(timespec="minutes"), "precio_alerta": a["precio"],
                "regla": a["regla"]}
        if op:
            usadas.add(op["numero"])
            motivos[op["numero"]] = {"motivo": "senal", "auto": True}
            decis.append({**base, "accion": quiere, "precio": op["precio"] or a["precio"],
                          "fecha_operacion": op["fecha"].isoformat(timespec="minutes")})
        elif ahora > hasta:  # pasó el plazo y no hiciste nada
            if quiere == "compra":
                sin_plata = a["disponible"] is not None and a["disponible"] < a["precio"] * (1 + k)
                decis.append({**base, "accion": "sin_plata" if sin_plata else "no_compra", "precio": a["precio"]})
            else:
                decis.append({**base, "accion": "no_venta", "precio": a["precio"]})
    for o in ops:  # lo que hiciste por tu cuenta (desde que el sistema manda alertas)
        if o["numero"] not in usadas and alertas and o["fecha"] >= alertas[0]["fecha"]:
            motivos[o["numero"]] = {"motivo": "propia", "auto": True}
            decis.append({"sim": o["simbolo"], "accion": f"{o['tipo']}_propia", "precio": o["precio"],
                          "fecha": o["fecha"].isoformat(timespec="minutes")})
    return sorted(decis, key=lambda d: d["fecha"]), motivos


def para_bot(iol, k: float) -> dict:
    """Lo que va en la foto del bot: las decisiones (el bot las compara con el precio de este minuto) y los motivos."""
    import diario as D
    decis, motivos = cruzar(leer_alertas(), D.operaciones(iol), k)
    return {"decisiones": decis[-30:], "motivos": motivos}
