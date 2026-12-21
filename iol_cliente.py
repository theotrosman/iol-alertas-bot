"""Cliente mínimo de la API de InvertirOnline (solo librería estándar): token, GET y cotización con puntas."""
from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request
from datetime import datetime

_log = logging.getLogger(__name__)

API = "https://api.invertironline.com"
UA = {"User-Agent": "Mozilla/5.0 iol-alertas"}  # Cloudflare de IOL rechaza el UA por defecto de Python


class IOL:
    def __init__(self, usuario: str, clave: str):
        datos = urllib.parse.urlencode(
            {"username": usuario, "password": clave, "grant_type": "password"}).encode()
        req = urllib.request.Request(f"{API}/token", data=datos, method="POST", headers=UA)
        with urllib.request.urlopen(req, timeout=30) as r:
            self.token = json.load(r)["access_token"]

    def get(self, ruta: str):
        req = urllib.request.Request(f"{API}{ruta}", headers={**UA, "Authorization": f"Bearer {self.token}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)

    def portafolio(self) -> list[dict]:
        return self.get("/api/v2/portafolio/argentina").get("activos", [])

    def cotizacion(self, simbolo: str, mercado: str = "bcba") -> dict | None:
        """Cotización en vivo con puntas. bid = te compran (vendés acá), ask = te venden (comprás acá)."""
        try:
            q = self.get(f"/api/v2/{mercado}/Titulos/{urllib.parse.quote(simbolo)}/Cotizacion")
        except Exception:  # noqa: BLE001
            _log.debug("ignorado en iol_alertas.py:115", exc_info=True)
            return None
        puntas = q.get("puntas") or []
        bid = next((p["precioCompra"] for p in puntas if p.get("precioCompra")), None)
        ask = next((p["precioVenta"] for p in puntas if p.get("precioVenta")), None)
        hora = q.get("fechaHora")
        try:
            hora_dt = datetime.fromisoformat(hora) if hora else None
        except ValueError:
            hora_dt = None
        spread = ((ask - bid) / ((ask + bid) / 2) * 100) if bid and ask else None
        libro_c = [(float(p["precioCompra"]), float(p.get("cantidadCompra") or 0)) for p in puntas if p.get("precioCompra")]
        libro_v = [(float(p["precioVenta"]), float(p.get("cantidadVenta") or 0)) for p in puntas if p.get("precioVenta")]
        return {"ultimo": q.get("ultimoPrecio"), "bid": bid, "ask": ask, "spread": spread, "hora": hora_dt,
                "libro_compra": libro_c, "libro_venta": libro_v,
                "apertura": q.get("apertura"), "maximo": q.get("maximo"), "minimo": q.get("minimo"),
                "volumen": q.get("volumenNominal") or 0, "operaciones": q.get("cantidadOperaciones") or 0}
