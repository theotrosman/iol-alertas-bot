"""
Fechas de balances (presentación de resultados) de los próximos días.

Fuente: calendario de resultados de Nasdaq (público). Cubre los CEDEARs y las acciones argentinas
que cotizan también en EE.UU. como ADR (YPF, Galicia, Pampa, etc.). Las que no tienen ADR
(por ejemplo GCLA) no aparecen.

El día del balance una acción puede moverse ±10% en cualquier dirección, por eso conviene saberlo.
"""
from __future__ import annotations

import logging

import json
import urllib.request
from datetime import date, timedelta
from pathlib import Path

_log = logging.getLogger(__name__)

BASE = Path(__file__).resolve().parent
CACHE = BASE / "datos" / "balances.json"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh) iol-alertas", "Accept": "application/json"}

# ticker en BYMA → ticker en EE.UU. (ADR o empresa del CEDEAR) cuando no es el mismo
EN_EEUU = {
    "YPFD": "YPF", "PAMP": "PAM", "TGSU2": "TGS", "CRES": "CRESY", "TECO2": "TEO", "IRSA": "IRS",
    "BRKB": "BRK/B", "GOOGL": "GOOGL",
}
CON_ADR = {"GGAL", "BMA", "BBAR", "SUPV", "CEPU", "LOMA", "EDN", "YPFD", "PAMP", "TGSU2", "CRES", "TECO2", "IRSA"}


def _bajar(dia: date) -> list[dict]:
    url = f"https://api.nasdaq.com/api/calendar/earnings?date={dia}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
        d = json.load(r)
    return (d.get("data") or {}).get("rows") or []


def proximos(dias: int = 14) -> dict[str, dict]:
    """{ticker_eeuu: {'fecha': 'AAAA-MM-DD', 'momento': 'antes de la apertura'|'después del cierre'|''}}"""
    if CACHE.exists():
        c = json.loads(CACHE.read_text())
        if c.get("generado") == str(date.today()):
            return c["datos"]
    out: dict[str, dict] = {}
    hoy = date.today()
    for i in range(dias + 1):
        d = hoy + timedelta(days=i)
        if d.weekday() >= 5:
            continue
        try:
            filas = _bajar(d)
        except Exception:  # noqa: BLE001
            _log.debug("ignorado en balances.py:50", exc_info=True)
            continue
        for f in filas:
            sim = (f.get("symbol") or "").upper()
            if sim and sim not in out:
                t = f.get("time") or ""
                momento = ("antes de la apertura" if "pre" in t else "después del cierre" if "after" in t else "")
                out[sim] = {"fecha": str(d), "momento": momento}
    CACHE.parent.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps({"generado": str(hoy), "datos": out}))
    return out


def fecha_de(simbolo_byma: str, cal: dict, cedears: set[str]) -> dict | None:
    if simbolo_byma not in cedears and simbolo_byma not in CON_ADR:
        return None
    return cal.get(EN_EEUU.get(simbolo_byma, simbolo_byma))


def texto(simbolo: str, info: dict) -> str:
    d = date.fromisoformat(info["fecha"])
    dias = (d - date.today()).days
    cuando = "hoy" if dias == 0 else "mañana" if dias == 1 else f"el {d:%d/%m} (en {dias} días)"
    m = f", {info['momento']}" if info.get("momento") else ""
    return f"{simbolo} presenta balance {cuando}{m}: ese día el precio puede moverse mucho, para arriba o para abajo."


if __name__ == "__main__":
    cal = proximos()
    print(len(cal), "empresas con balance en los próximos 14 días")
    for s in ("NVDA", "AMD", "MELI", "YPF", "GGAL", "PBR", "VALE"):
        print(s, cal.get(s))
