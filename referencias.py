"""
Referencias para saber si una ganancia es "de verdad": dólar MEP, caución e inflación.

Fuentes:
  - Dólar MEP (bolsa) e inflación mensual (INDEC): api.argentinadatos.com (datos públicos, sin clave).
  - Caución en pesos: cotización en vivo de IOL (tasa de 1 día). Para el pasado se usa la tasa de
    depósitos a 30 días del BCRA (argentinadatos) como aproximación, y se va guardando la caución real
    de cada día en datos/caucion.json.

Uso principal:
    ref = Referencias(iol)
    ref.comparar(rend_pct=12.0, desde=date(2026, 9, 1))   # → dict con dólar, caución, inflación
"""
from __future__ import annotations

import logging

import json
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

_log = logging.getLogger(__name__)

BASE = Path(__file__).resolve().parent
DATOS = BASE / "datos"
UA = {"User-Agent": "Mozilla/5.0 iol-alertas"}
AD = "https://api.argentinadatos.com/v1"


def _bajar(url: str):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        return json.load(r)


def _cache(nombre: str, url: str, horas: int = 12):
    p = DATOS / f"ref_{nombre}.json"
    if p.exists() and (datetime.now().timestamp() - p.stat().st_mtime) < horas * 3600:
        return json.loads(p.read_text())
    try:
        datos = _bajar(url)
        p.write_text(json.dumps(datos))
        return datos
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en referencias.py:40", exc_info=True)
        return json.loads(p.read_text()) if p.exists() else []


class Referencias:
    def __init__(self, iol=None):
        self.iol = iol
        mep = _cache("mep", f"{AD}/cotizaciones/dolares/bolsa")
        self.mep = {r["fecha"]: (r["compra"] + r["venta"]) / 2 for r in mep if r.get("venta")}
        infl = _cache("inflacion", f"{AD}/finanzas/indices/inflacion", horas=48)
        self.inflacion = {r["fecha"][:7]: r["valor"] for r in infl}  # "2026-10": 2.2 (% mensual)
        dep = _cache("plazo30", f"{AD}/finanzas/tasas/depositos30Dias", horas=48)
        self.tasa30 = {r["fecha"]: r["valor"] * 100 for r in dep}  # TNA %
        p = DATOS / "caucion.json"
        self.caucion_hist = json.loads(p.read_text()) if p.exists() else {}
        self.caucion_hoy = self._caucion_en_vivo()

    # ------------------------------------------------------------ caución
    def _caucion_en_vivo(self) -> float | None:
        """TNA % de la caución a 1 día (la más operada) según IOL. Se guarda una por día."""
        if not self.iol:
            return None
        try:
            d = self.iol.get("/api/v2/Cotizaciones/cauciones/todas/argentina")
            filas = [t for t in d.get("titulos", []) if t.get("plazo") in (1, 2, 3) and t.get("tasaPromedio")]
            if not filas:
                return None
            tna = max(filas, key=lambda t: t.get("montoContado") or 0)["tasaPromedio"]
            self.caucion_hist[str(date.today())] = tna
            (DATOS / "caucion.json").write_text(json.dumps(self.caucion_hist, indent=0))
            return float(tna)
        except Exception:  # noqa: BLE001
            _log.debug("ignorado en referencias.py:71", exc_info=True)
            return None

    def tna_en(self, dia: date) -> float | None:
        """TNA de caución de ese día (real si la guardamos; si no, depósitos 30 días como aproximación)."""
        k = str(dia)
        if k in self.caucion_hist:
            return float(self.caucion_hist[k])
        for i in range(7):  # buscar el día hábil anterior
            kk = str(dia - timedelta(days=i))
            if kk in self.tasa30:
                return self.tasa30[kk]
        return self.caucion_hoy

    def caucion_acumulada(self, desde: date, hasta: date | None = None) -> float:
        """% que habrías ganado dejando la plata en caución (renovando todos los días)."""
        hasta = hasta or date.today()
        f, d = 1.0, desde
        while d < hasta:
            tna = self.tna_en(d)
            if tna:
                f *= 1 + tna / 100 / 365
            d += timedelta(days=1)
        return (f - 1) * 100

    def caucion_por_dias(self, dias_corridos: int) -> float:
        tna = self.caucion_hoy or self.tna_en(date.today()) or 0
        return ((1 + tna / 100 / 365) ** dias_corridos - 1) * 100

    # ------------------------------------------------------------ dólar
    def mep_en(self, dia: date) -> float | None:
        for i in range(10):
            k = str(dia - timedelta(days=i))
            if k in self.mep:
                return self.mep[k]
        return None

    def mep_hoy(self) -> float | None:
        """MEP en vivo con AL30/AL30D de IOL; si falla, el último publicado."""
        if self.iol:
            try:
                p = self.iol.get("/api/v2/bcba/Titulos/AL30/Cotizacion")
                d = self.iol.get("/api/v2/bcba/Titulos/AL30D/Cotizacion")
                if p.get("ultimoPrecio") and d.get("ultimoPrecio"):
                    return p["ultimoPrecio"] / d["ultimoPrecio"]
            except Exception:  # noqa: BLE001
                _log.debug("ignorado en referencias.py:116", exc_info=True)
                pass
        return self.mep_en(date.today())

    def dolar_variacion(self, desde: date, mep_ahora: float | None = None) -> float | None:
        a, b = self.mep_en(desde), mep_ahora or self.mep_hoy()
        return (b / a - 1) * 100 if a and b else None

    # ------------------------------------------------------------ inflación
    def inflacion_acumulada(self, desde: date, hasta: date | None = None) -> tuple[float | None, bool]:
        """% de inflación entre dos fechas (prorrateando meses). Devuelve (valor, estimado?).
        Los meses que el INDEC todavía no publicó se completan con el último dato (estimado=True)."""
        hasta = hasta or date.today()
        if not self.inflacion:
            return None, True
        ultimo = self.inflacion[max(self.inflacion)]
        f, d, estimado = 1.0, desde, False
        while d < hasta:
            mes = d.strftime("%Y-%m")
            v = self.inflacion.get(mes)
            if v is None:
                v, estimado = ultimo, True
            dias_mes = ((d.replace(day=28) + timedelta(days=4)).replace(day=1) - d.replace(day=1)).days
            f *= (1 + v / 100) ** (1 / dias_mes)
            d += timedelta(days=1)
        return (f - 1) * 100, estimado

    def inflacion_mensual_reciente(self) -> float | None:
        return self.inflacion[max(self.inflacion)] if self.inflacion else None

    # ------------------------------------------------------------ comparación
    def comparar(self, rend_pct: float, desde: date, mep_ahora: float | None = None) -> dict:
        """rend_pct: tu resultado en pesos (ya neto). Devuelve cuánto le ganaste/perdiste a cada referencia."""
        out = {"pesos": rend_pct}
        dv = self.dolar_variacion(desde, mep_ahora)
        if dv is not None:
            out["dolar"] = dv
            out["en_dolares"] = ((1 + rend_pct / 100) / (1 + dv / 100) - 1) * 100
        cau = self.caucion_acumulada(desde)
        out["caucion"] = cau
        out["vs_caucion"] = ((1 + rend_pct / 100) / (1 + cau / 100) - 1) * 100
        inf, est = self.inflacion_acumulada(desde)
        if inf is not None:
            out["inflacion"], out["inflacion_estimada"] = inf, est
            out["real"] = ((1 + rend_pct / 100) / (1 + inf / 100) - 1) * 100
        out["dias"] = (date.today() - desde).days
        return out


def texto_comparacion(c: dict) -> list[str]:
    """Líneas en castellano simple."""
    def p(x):
        return f"{x:+.1f}%".replace(".", ",")
    L = []
    dias = c["dias"]
    L.append(f"En pesos: {p(c['pesos'])} en {dias} {'día' if dias == 1 else 'días'}.")
    if "en_dolares" in c:
        L.append(f"En dólares (MEP): {p(c['en_dolares'])} — el dólar se movió {p(c['dolar'])} en ese tiempo.")
    if "vs_caucion" in c:
        L.append(f"Contra dejar la plata en caución ({p(c['caucion'])}): {p(c['vs_caucion'])}.")
    if "real" in c:
        est = " (los últimos meses son estimados con el último dato del INDEC)" if c.get("inflacion_estimada") else ""
        L.append(f"Contra la inflación ({p(c['inflacion'])}{est}): {p(c['real'])} real.")
    return L


if __name__ == "__main__":
    r = Referencias()
    print("MEP hoy:", r.mep_en(date.today()), "· inflación último mes:", r.inflacion_mensual_reciente())
    for t in texto_comparacion(r.comparar(5.0, date.today() - timedelta(days=60))):
        print(" ", t)
