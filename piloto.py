"""
Piloto automático: opera solo con las señales del sistema (acciones y CEDEARs, nunca caución).

Cómo decide, en cada revisión de 15 minutos con el mercado abierto:
  1. VENDE lo que tiene una señal de venta o llegó a su objetivo, SOLO si gana neto de comisiones (regla del dueño:
     no vender en pérdida). También lo que compró el piloto y ya cumplió el plazo que probó el backtest, si gana.
  2. COMPRA lo que tiene señal de compra con respaldo (solo reglas que pasaron el backtest con prueba ciega), con la
     plata disponible: la que entra a la cuenta se usa sola en la próxima señal. Nunca persigue el precio: orden límite
     a la punta vendedora de ese momento, y la señal ya descarta lo que subió más de 3% desde que se disparó.
  3. Topes fijos: 20% de la cuenta por título, un máximo de compras por día (% de la cuenta), un máximo de órdenes
     por día y un monto mínimo por orden. Nunca órdenes "a mercado".
  4. Aprende de lo que pasa de verdad: si una regla cierra varias operaciones (simuladas o reales) y en promedio
     pierde, el piloto deja de usarla y te avisa.

Modos (se cambian por Telegram con /piloto): "apagado", "simulado" (opera con plata ficticia y precios reales, para
ver si le gana a no hacer nada) y "real" (manda órdenes a IOL). Pasar a "real" solo lo podés hacer vos, y el bot no
lo deja si la API de órdenes de IOL no se validó antes (se valida sola en modo simulado con una estimación, que NO
opera). /pausar frena todo lo automático al instante; "no compres X" / "no vendas X" ponen límites; /compra y /vende
son pedidos tuyos explícitos (esos sí pueden vender en pérdida, porque lo pediste vos).

Usa la API nueva de IOL (api.iolinversiones.com, POST /broker/orders) que exige una clave de idempotencia: si una
orden se reintenta, IOL no la duplica.
"""
from __future__ import annotations

import logging

import csv
import json
import math
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

_log = logging.getLogger(__name__)

BASE = Path(__file__).resolve().parent
REG = BASE / "registro"
TZ = ZoneInfo("America/Argentina/Buenos_Aires")
API_ORDENES = "https://api.iolinversiones.com"
MODOS = ("apagado", "simulado", "real")
CAMPOS = ["fecha", "modo", "lado", "simbolo", "cantidad", "precio", "monto", "regla", "motivo", "clave", "order_id",
          "estado", "resultado_pct", "detalle"]
DEFECTO = {
    "modo_por_defecto": "simulado",   # si nunca lo cambiaste por Telegram
    "capital_simulado": 200000,       # plata ficticia con la que arranca el modo simulado
    "max_ordenes_por_dia": 4,
    "max_compra_por_dia_pct": 20,     # % de la cuenta que puede comprar en un día
    "tope_titulo_pct": 15,            # % de la cuenta por título (probado con $150.000 a $10.000.000: 15 le ganó a 10, 20 y 25
                                      # en las dos mitades del pasado; con poca plata, 10% dejaba mucha plata quieta)
    "una_accion_hasta_pct": 20,       # si una sola acción vale más que el tope por título, puede comprar una hasta este % (0 = no)
                                      # (probado con $150.000 a $500.000: 20 le ganó a no hacerlo en 4 de 5, también en la 2ª mitad)
    "capital_entrenamiento": 250000,  # con cuánta plata se entrena si no se puede leer tu cuenta (si se puede, usa lo que vale hoy)
    "monto_minimo": 5000,             # órdenes más chicas no valen la comisión
    "reserva_pesos": 0,               # plata que el piloto nunca usa
    "usar_dolares": True,             # también compra con los dólares de la cuenta (CEDEAR en dólares, especie D)…
    "reserva_dolares": 0,             # …menos estos dólares, que nunca toca
    "mep_max_desvio_pct": 3,          # el precio en dólares tiene que dar un MEP parecido al de hoy (si no, hay poca liquidez)
    "capital_simulado_usd": None,     # dólares ficticios del simulado (None = los mismos que tenés en la cuenta)
    "plazo": "T1",
    "min_cerradas_para_juzgar": 5,    # operaciones cerradas de una regla antes de poder apagarla
    "promediar": True,                # tu estrategia: si baja y hay señal de rebote sin noticias malas, compra más
    "promediar_baja_min_pct": 3,      # tiene que estar al menos 3% abajo de tu precio promedio de compra
    "promediar_tope_pct": 20,         # hasta cuánto de la cuenta puede llegar ese título promediando (entrenado: 20 > 15 > nada)
    "noticias_malas_hasta": -0.35,    # puntaje de noticias (-1 a 1) desde el que se consideran malas (igual que el backtest)
    "diversificar_max_pct": 25,       # si un título pesa más que esto en tu cuenta, vende el excedente…
    "diversificar_objetivo_pct": 20,  # …hasta dejarlo en este peso…
    "diversificar_ganancia_min_pct": 1,  # …solo si esa venta gana al menos esto neto (nunca en pérdida)
    "venta_min_pct": 5,               # ninguna venta automática (señal, plazo, diversificar) gana menos que esto neto
                                      # (entrenado: 5% anduvo mejor que 0, 2, 3 y 7 en las dos mitades del pasado)
    "escalonado": False,              # vender por partes: un tramo a cada nivel de ganancia y el resto corre…
    "tramos": [[5, 0.34], [10, 0.5]], # [ganancia neta %, parte de lo que queda] — con 3 de 10: vende 1 a +5%, ~1 más a +10%…
    "trailing_pts": 5,                # …y el resto se vende si cae estos puntos desde su mejor ganancia (siempre ganando)
    "plazo_con_tramos": False,        # una vez que empezó a vender por partes, el plazo del backtest ya no lo cierra
    "freno_semana_pct": 8,            # si la cuenta cae esto en una semana (sin contar depósitos), se pausa sola
    "max_trabado_pct": 50,            # si más de esto de la cuenta está en posiciones abajo…
    "trabado_desde_pct": -5,          # …(contando como "abajo" las que pierden 5% o más), no compra nada
    "max_sector_pct": 30,
    "tamano_confianza": 0,            # 1 = pone más plata en las señales que históricamente rindieron más (0,5x a 1,5x)
    "fuerza_referencia": 10,          # rendimiento esperado "normal" de una señal (%): ahí el tamaño es 1x
    "factor_tamano": 1.0,             # lo baja el control en vivo si el piloto rinde peor que lo que prometía el pasado
    "control_ventana_ruedas": 10,     # cuántas ruedas mira el control en vivo
    "control_semanas_malas": 2,       # semanas seguidas rindiendo mal para achicar las compras a la mitad             # máximo de la cuenta en un mismo sector (los ETF de índices no cuentan)
    "grupos": ["cedears"],            # entrenado con el pasado: en acciones argentinas perdía (ver piloto_historia.py)
    "reglas_relajadas_grupos": [],    # grupos donde también usa sus mejores reglas aunque no pasaron el backtest estricto
                                      # (las genera iol_alertas.py; nunca te llegan como recomendación)
    "diversificar_grupos": True,      # entre señales, primero el grupo (CEDEARs / argentinas) que menos pesa en tu cuenta
    "avisar_simulado": False,         # en simulado no manda un mensaje por cada operación ficticia
    "pedir_real_el": None,            # "AAAA-MM-DD": ese día, con el mercado abierto, te pregunta con un botón si pasa a real
}


def opciones(cfg: dict) -> dict:
    return {**DEFECTO, **(cfg.get("piloto") or {})}


def ahora() -> datetime:
    return datetime.now(TZ)


def plata(x: float) -> str:
    return ("-$" if x < 0 else "$") + f"{abs(x):,.0f}".replace(",", ".")


# ------------------------------------------------------------------ API de órdenes de IOL (la nueva)
class Broker:
    """Cliente mínimo de la API nueva de IOL. Todas las órdenes son límite; cada una lleva una clave de idempotencia
    derivada de (día, título, lado, motivo): repetir el pedido no duplica la orden."""

    def __init__(self, usuario: str, clave: str, base: str = API_ORDENES, abrir=urllib.request.urlopen):
        self.base, self.abrir, self.token = base, abrir, None
        r = self._pedir("POST", "/auth/token", form={"grant_type": "password", "username": usuario, "password": clave},
                        auth=False)
        self.token = (r.get("data") or r).get("access_token") if isinstance(r, dict) else None
        if not self.token:
            raise RuntimeError("IOL (API de órdenes) no devolvió una sesión")

    def _pedir(self, metodo: str, ruta: str, form: dict | None = None, query: dict | None = None,
               auth: bool = True, idem: str | None = None, cuerpo_json: dict | None = None):
        url = self.base + ruta + ("?" + urllib.parse.urlencode(query) if query else "")
        h = {"User-Agent": "iol-alertas", "Accept": "application/json"}
        datos = None
        if cuerpo_json is not None:  # las órdenes van en JSON: IOL valida que cantidad y precio sean números
            datos = json.dumps(cuerpo_json).encode()
            h["Content-Type"] = "application/json"
        elif form is not None:
            datos = urllib.parse.urlencode(form).encode()
            h["Content-Type"] = "application/x-www-form-urlencoded"
        if auth:
            h["Authorization"] = f"Bearer {self.token}"
        if idem:
            h["X-Idempotency-Key"] = idem
        req = urllib.request.Request(url, data=datos, method=metodo, headers=h)
        try:
            with self.abrir(req, timeout=30) as r:
                cuerpo = r.read()
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"IOL {metodo} {ruta} → {e.code}: {e.read().decode(errors='replace')[:300]}") from None
        out = json.loads(cuerpo or b"{}")
        if isinstance(out, dict) and out.get("error"):
            raise RuntimeError(f"IOL {metodo} {ruta}: {str(out['error'])[:300]}")
        return out

    @staticmethod
    def cuerpo(lado: str, sim: str, cantidad: int, precio: float, plazo: str) -> dict:
        return {"symbol": sim, "market_id": "BCBA", "side": "buy" if lado == "compra" else "sell",
                "order_type": "limit", "limit_price": round(float(precio), 2), "quantity": int(cantidad),
                "settlement_term": plazo, "due_date": ahora().date().isoformat()}

    def estimar(self, lado: str, sim: str, cantidad: int, precio: float, plazo: str) -> dict:
        """Calcula la orden (monto y comisiones) SIN mandarla."""
        return self._pedir("POST", "/broker/orders/estimate", cuerpo_json=self.cuerpo(lado, sim, cantidad, precio, plazo)).get("data") or {}

    def ordenar(self, lado: str, sim: str, cantidad: int, precio: float, plazo: str, clave: str) -> dict:
        idem = str(uuid.uuid5(uuid.NAMESPACE_URL, f"iol-alertas-piloto:{clave}"))
        return self._pedir("POST", "/broker/orders", cuerpo_json=self.cuerpo(lado, sim, cantidad, precio, plazo), idem=idem).get("data") or {}

    def cancelar(self, order_id: str) -> dict:
        return self._pedir("DELETE", f"/broker/orders/{urllib.parse.quote(str(order_id))}").get("data") or {}

    def operaciones_de_hoy(self) -> list[dict]:
        hoy = ahora().date().isoformat()
        r = self._pedir("GET", "/broker/accounts/activities/operations",
                        query={"start_date": hoy, "end_date": hoy, "state": "all"})
        return r.get("data") or [] if isinstance(r, dict) else []


# ------------------------------------------------------------------ pesos y dólares
def repartir_monedas(ordenes: list[dict], op: dict, k: float, mep: float | None, pesos: float, usd: float,
                     lotes: dict, cotizar_usd) -> list[dict]:
    """Decide con qué moneda va cada orden. Compras: con la moneda que tenga más poder de compra en ese momento (si en
    dólares no hay precio razonable, en pesos). Ventas: lo que se compró con dólares se vende en dólares, y solo si en
    dólares también gana lo mínimo (si no, esa parte no se vende); el resto, en pesos."""
    if not mep:
        return [o for o in ordenes if o["lado"] != "compra" or o["monto"] <= pesos + 1 or o.get("motivo") == "pedido tuyo"]
    cache: dict[str, dict] = {}

    def q(sim):
        if sim not in cache:
            try:
                cache[sim] = cotizar_usd(sim) or {}
            except Exception:  # noqa: BLE001
                _log.debug("ignorado en piloto.py:175", exc_info=True)
                cache[sim] = {}
        return cache[sim]

    def razonable(ars, us):  # precio en dólares con liquidez: el MEP implícito parecido al de hoy
        return bool(us) and abs(float(ars) / float(us) / float(mep) - 1) * 100 <= float(op["mep_max_desvio_pct"])

    out = []
    for o in ordenes:
        if o["lado"] == "compra" and o.get("motivo") != "pedido tuyo":
            ask = q(o["simbolo"]).get("ask")
            if usd * mep > pesos and razonable(o["precio"], ask):
                cant = min(int(o["cantidad"]), int(usd // (ask * (1 + k))))
                if cant >= 1 and cant * o["precio"] * (1 + k) >= float(op["monto_minimo"]):
                    m_usd = cant * ask * (1 + k)
                    usd -= m_usd
                    out.append({**o, "cantidad": cant, "monto": cant * o["precio"] * (1 + k), "moneda": "usd",
                                "precio_usd": float(ask), "monto_usd": m_usd})
                    continue
            cant = min(int(o["cantidad"]), int(pesos // (o["precio"] * (1 + k))))
            if cant >= 1 and cant * o["precio"] * (1 + k) >= float(op["monto_minimo"]):
                pesos -= cant * o["precio"] * (1 + k)
                out.append({**o, "cantidad": cant, "monto": cant * o["precio"] * (1 + k)})
        elif o["lado"] == "venta" and o["simbolo"] in lotes:
            lot = lotes[o["simbolo"]]
            cu = min(int(o["cantidad"]), int(float(lot["cant"])))
            resto = int(o["cantidad"]) - cu
            bid = q(o["simbolo"]).get("bid")
            if cu >= 1 and razonable(o["precio"], bid):
                neta_usd = bid * (1 - k) / (float(lot["costo_usd"]) / float(lot["cant"]) * (1 + k)) * 100 - 100
                if neta_usd >= float(op.get("venta_min_pct") or 0) or o.get("motivo") == "pedido tuyo":
                    out.append({**o, "cantidad": cu, "monto": cu * o["precio"] * (1 - k), "moneda": "usd",
                                "precio_usd": float(bid), "monto_usd": cu * bid * (1 - k), "neta_usd": neta_usd,
                                "clave": o["clave"] + (":usd" if resto >= 1 else "")})
            if resto >= 1:
                out.append({**o, "cantidad": resto, "monto": resto * o["precio"] * (1 - k)})
        else:
            out.append(o)
    return out


def _mover_lote(lotes: dict, o: dict) -> None:
    """Lo comprado con dólares: cantidad y costo en dólares (para venderlo en dólares y solo ganando en dólares)."""
    l_ = lotes.setdefault(o["simbolo"], {"cant": 0.0, "costo_usd": 0.0})
    if o["lado"] == "compra":
        l_["cant"] = float(l_["cant"]) + int(o["cantidad"]); l_["costo_usd"] = float(l_["costo_usd"]) + float(o["monto_usd"])
    else:
        c = min(float(l_["cant"]), int(o["cantidad"]))
        if float(l_["cant"]) > 0:
            l_["costo_usd"] = float(l_["costo_usd"]) * (1 - c / float(l_["cant"]))
        l_["cant"] = float(l_["cant"]) - c
        if l_["cant"] <= 1e-9:
            lotes.pop(o["simbolo"], None)


def _leer_lotes_usd() -> dict:
    p = REG / "piloto_usd.json"
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except ValueError:
        return {}


def _guardar_lotes_usd(d: dict) -> None:
    REG.mkdir(exist_ok=True)
    (REG / "piloto_usd.json").write_text(json.dumps(d, ensure_ascii=False, indent=1))


# ------------------------------------------------------------------ lo que decidís vos por Telegram (vive en el bot)
def leer_control(url: str | None, clave: str | None, defecto: str) -> tuple[dict, list[dict], bool]:
    """(control, pedidos, ok). Si no se puede leer el bot, NUNCA opera con plata real: queda en simulado."""
    base = {"modo": defecto, "pausado": False, "no_comprar": [], "no_vender": [], "evitar_grupos": [], "incluir_grupos": [], "topes": {},
            "pausado_hasta": None}
    if not url or not clave:  # sin poder leer lo que decidiste, nunca con plata real
        return {**base, "modo": "simulado" if defecto == "real" else defecto}, [], False
    try:
        req = urllib.request.Request(f"{url}/piloto", headers={"X-Clave": clave, "User-Agent": "iol-alertas"})
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.load(r)
        c = {**base, **(d.get("control") or {})}
        if c["modo"] not in MODOS:
            c["modo"] = defecto
        # arranque programado por vos (/piloto real lunes + botón): desde ese día opera con tu plata
        if c.get("real_desde") and c["modo"] == "simulado" and ahora().date().isoformat() >= str(c["real_desde"]):
            c["modo"], c["programado"] = "real", True
        return aplicar_preferencias(c), list(d.get("pedidos") or []), True
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en piloto.py:260", exc_info=True)
        return {**base, "modo": "simulado" if defecto == "real" else defecto}, [], False


def aplicar_preferencias(c: dict, hoy: date | None = None) -> dict:
    """Lo que le dijiste por el chat que dura: pausa hasta una fecha ("pausate hasta el lunes": ese día vuelve solo),
    grupos que no querés que compre ("no compres más CEDEARs") y topes por título ("no más de 10% en AMD")."""
    c = dict(c)
    hoy = hoy or ahora().date()
    if c.get("pausado_hasta") and hoy.isoformat() < str(c["pausado_hasta"]):
        c["pausado"] = True
    c["evitar_grupos"] = [str(g).lower() for g in c.get("evitar_grupos") or []]
    c["incluir_grupos"] = [str(g).lower() for g in c.get("incluir_grupos") or [] if str(g).lower() not in c["evitar_grupos"]]
    topes = {}
    for s_, v_ in (c.get("topes") or {}).items():
        try:
            topes[str(s_).upper()] = float(v_)
        except (TypeError, ValueError):
            continue
    c["topes"] = topes
    return c


def pedidos_hechos(url: str | None, clave: str | None, ids: list[str]) -> None:
    if not (url and clave and ids):
        return
    try:
        req = urllib.request.Request(f"{url}/piloto/hecho", data=json.dumps({"ids": ids}).encode(), method="POST",
                                     headers={"X-Clave": clave, "Content-Type": "application/json", "User-Agent": "iol-alertas"})
        urllib.request.urlopen(req, timeout=20).read()
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en piloto.py:271", exc_info=True)
        pass


# ------------------------------------------------------------------ registro (lo que hizo el piloto)
def leer_registro() -> list[dict]:
    p = REG / "piloto.csv"
    return list(csv.DictReader(p.open())) if p.exists() else []


def anotar(filas: list[dict]) -> None:
    if not filas:
        return
    REG.mkdir(exist_ok=True)
    p = REG / "piloto.csv"
    nuevo = not p.exists()
    with p.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CAMPOS, extrasaction="ignore")
        if nuevo:
            w.writeheader()
        for x in filas:
            w.writerow({c: x.get(c, "") for c in CAMPOS})


def reescribir_registro(filas: list[dict]) -> None:
    REG.mkdir(exist_ok=True)
    with (REG / "piloto.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CAMPOS, extrasaction="ignore")
        w.writeheader()
        for x in filas:
            w.writerow({c: x.get(c, "") for c in CAMPOS})


def leer_simulada(op: dict) -> dict:
    p = REG / "piloto_simulado.json"
    if p.exists():
        return json.loads(p.read_text())
    return {"capital_inicial": op["capital_simulado"], "efectivo": op["capital_simulado"], "posiciones": {},
            "desde": ahora().date().isoformat()}


def guardar_simulada(s: dict) -> None:
    REG.mkdir(exist_ok=True)
    (REG / "piloto_simulado.json").write_text(json.dumps(s, indent=1, ensure_ascii=False))


# sector de cada CEDEAR (para no tener 5 tecnológicas "diversificadas"). Los ETF de índices no tienen tope.
SECTORES = {
    "tecnología": ["AAPL", "ADBE", "AMD", "AVGO", "CRM", "CSCO", "MSFT", "NVDA", "QCOM", "TSM", "ARKK", "INTC", "IBM",
                   "ORCL", "MU", "PLTR", "SNOW", "SHOP"],
    "internet y comunicación": ["GOOGL", "META", "NFLX", "BIDU", "T", "DIS", "SPOT", "VZ"],
    "comercio electrónico": ["AMZN", "BABA", "JD", "MELI", "SE"],
    "consumo": ["KO", "PEP", "WMT", "COST", "MCD", "NKE", "HD", "SBUX", "PG", "TGT"],
    "autos": ["TSLA", "F", "GM", "TM"],
    "finanzas": ["JPM", "V", "MA", "PYPL", "NU", "BRKB", "XLF", "GS", "BAC", "C", "WFC", "AXP"],
    "salud": ["ABBV", "JNJ", "LLY", "PFE", "MRK", "UNH", "AZN", "NVO"],
    "energía": ["CVX", "XOM", "XLE", "PBR", "VIST", "OXY", "SLB"],
    "materiales y minería": ["VALE", "RIO", "BHP", "GOLD", "NEM", "FCX"],
    "industria y transporte": ["BA", "UBER", "CAT", "GE", "MMM", "DE", "LMT"],
}
SECTOR_DE = {sim: sec for sec, xs in SECTORES.items() for sim in xs}
INDICES = {"SPY", "DIA", "IWM", "EEM", "EWZ", "QQQ", "VEA", "VWO", "GLD"}


def sector(sim: str) -> str | None:
    """None = sin tope (ETF de índice o un título que no está en el mapa: cuenta solo con su tope por título)."""
    return None if sim in INDICES else SECTOR_DE.get(sim)


def leer_entrenamiento() -> dict:
    p = BASE / "datos" / "piloto_entrenamiento.json"
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except ValueError:
        return {}


def entrenar_si_toca(panel, cfg: dict, k: float, ref=None, dias: int = 7, log=print, capital: float | None = None) -> dict:
    """Re-entrena con el pasado una vez por semana (tarda un par de minutos). capital: lo que vale tu cuenta hoy
    (pesos + dólares al MEP): entrena con esa plata, porque el mejor tope por título depende del tamaño de la cuenta."""
    e = leer_entrenamiento()
    if e.get("fecha") and (ahora().date() - date.fromisoformat(e["fecha"])).days < dias:
        return e
    import piloto_historia as H
    log("Piloto: entrenando con datos pasados…")
    grupos = set(opciones(cfg)["grupos"])
    if capital and capital >= 50_000:  # si no se pudo leer la cuenta, queda el de la config
        cfg = {**cfg, "piloto": {**(cfg.get("piloto") or {}), "capital_entrenamiento": round(capital, -4)}}
    e = H.entrenar(panel[panel.grupo.isin(grupos)], cfg, k, ref=ref)
    if "error" not in e:
        p = BASE / "datos" / "piloto_entrenamiento.json"
        p.parent.mkdir(exist_ok=True)
        p.write_text(json.dumps(e, ensure_ascii=False, default=str))
    try:  # validación honesta (ventanas + tramo intocable + Lasso): solo informa, no cambia nada
        import validacion as V
        v = V.validar(panel[panel.grupo.isin(grupos)], cfg)
        (BASE / "datos" / "piloto_validacion.json").write_text(json.dumps(v, ensure_ascii=False, default=str))
    except Exception as ex:  # noqa: BLE001
        log(f"Piloto: la validación falló ({ex})")
    return e


def leer_validacion() -> dict:
    try:
        return json.loads((BASE / "datos" / "piloto_validacion.json").read_text())
    except (OSError, ValueError):
        return {}


def reglas_bloqueadas(registro: list[dict], minimo: int) -> dict[str, float]:
    """Reglas que ya cerraron `minimo` operaciones o más y en promedio pierden (neto de comisiones). {regla: promedio %}"""
    por: dict[str, list[float]] = {}
    for x in registro:
        if x.get("lado") == "venta" and x.get("regla") and x.get("resultado_pct") not in (None, "") \
                and x.get("estado") in ("simulada", "ejecutada"):
            por.setdefault(x["regla"], []).append(float(x["resultado_pct"]))
    return {r: sum(v) / len(v) for r, v in por.items() if len(v) >= minimo and sum(v) / len(v) < 0}


# ------------------------------------------------------------------ la decisión (pura: fácil de probar)
def decidir(senales: list[dict], posiciones: dict[str, dict], disponible: float, total: float, control: dict,
            op: dict, k: float, claves_hechas: set[str], compras_hoy: float, ordenes_hoy: int,
            bloqueadas: dict[str, float], hoy: str) -> list[dict]:
    """Qué órdenes mandar ahora. posiciones: {sim: {cantidad, ppc, valor, regla?, fecha?, horizonte?}}.
    No decide nada si está pausado (los pedidos tuyos se atienden aparte)."""
    if control.get("pausado") or control.get("modo") == "apagado":
        return []
    no_c = {s.upper() for s in control.get("no_comprar") or []}
    no_v = {s.upper() for s in control.get("no_vender") or []}
    topes_tuyos = {str(s).upper(): float(v) for s, v in (control.get("topes") or {}).items()}
    quedan = max(0, int(op["max_ordenes_por_dia"]) - ordenes_hoy)
    out: list[dict] = []

    # 1) ventas: solo con ganancia neta (las señales de venta ya lo exigen; se vuelve a chequear acá)
    for s in senales:
        if len(out) >= quedan:
            break
        sim = s["simbolo"]
        if s["tipo"] != "VENTA" or s.get("rotacion") or sim in no_v or sim not in posiciones:
            continue
        pos = posiciones[sim]
        neta = s.get("neta", (s["precio_ejec"] * (1 - k)) / (float(pos["ppc"]) * (1 + k)) * 100 - 100)
        clave = f"{hoy}:venta:{sim}"
        if (not s.get("corte") and (neta <= 0 or neta < float(op.get("venta_min_pct") or 0))) or clave in claves_hechas \
                or any(o["simbolo"] == sim for o in out):
            continue
        cant = int(math.floor(min(float(s.get("cantidad") or pos["cantidad"]), float(pos["cantidad"]))))
        if cant < 1:
            continue
        out.append({"lado": "venta", "simbolo": sim, "cantidad": cant, "precio": float(s["precio_ejec"]),
                    "monto": cant * s["precio_ejec"] * (1 - k), "regla": pos.get("regla") or "",
                    "motivo": s.get("regla", ""), "clave": clave, "neta": neta})

    # 2) compras: de la señal más fuerte a la más débil, con la plata que hay y sin pasar los topes
    plata_ = max(0.0, disponible - float(op["reserva_pesos"]))
    tope_dia = total * float(op["max_compra_por_dia_pct"]) / 100 - compras_hoy
    def promedia(s):
        """¿Es para bajar tu precio promedio? Lo tenés, está abajo de tu compra, la señal es de rebote y las noticias
        no son malas (si son malas la caída puede ser de la empresa, no un simple rebote)."""
        pos = posiciones.get(s["simbolo"])
        return bool(pos and op.get("promediar") and s.get("rebote") and not s.get("noticias_malas")
                    and float(s["precio_ejec"]) <= float(pos["ppc"]) * (1 - float(op["promediar_baja_min_pct"]) / 100))

    # orden: promediar a la baja, después lo que NO tenés (diversificar), después el resto; dentro, la señal más fuerte
    # freno: si mucha plata ya está trabada en posiciones abajo, no suma más a lo que ya tenés (ni promedia), pero la
    # plata que está sin usar (lo que depositaste) sí se invierte en títulos nuevos: dejarla quieta no destraba nada
    # y comprar otra cosa diversifica (regla del dueño: "cuando meto saldo, que opere").
    frenado = trabado_pct(posiciones, total, op) > float(op["max_trabado_pct"])
    por_sector: dict[str, float] = {}
    for sim_, p in posiciones.items():
        if sector(sim_):
            por_sector[sector(sim_)] = por_sector.get(sector(sim_), 0.0) + float(p.get("valor") or 0)
    por_grupo: dict[str, float] = {}
    for p in posiciones.values():
        if p.get("grupo"):
            por_grupo[p["grupo"]] = por_grupo.get(p["grupo"], 0.0) + float(p.get("valor") or 0)

    def peso_grupo(s):  # diversificar: el grupo que menos pesa va primero (en 10 puntos de la cuenta, para no pisar la fuerza)
        if not op.get("diversificar_grupos") or not total:
            return 0
        return int(por_grupo.get(s.get("grupo") or "cedears", 0.0) / total * 10)
    compras = sorted([x for x in senales if x["tipo"] == "COMPRA"],
                     key=lambda x: (not promedia(x), x["simbolo"] in posiciones, peso_grupo(x), -x["fuerza"]))
    for s in compras:
        if len(out) >= quedan or plata_ < op["monto_minimo"] or tope_dia < op["monto_minimo"]:
            break
        sim = s["simbolo"]
        clave = f"{hoy}:compra:{sim}"
        if frenado and sim in posiciones:
            continue
        if sim in no_c or s["regla"] in bloqueadas or clave in claves_hechas or any(o["simbolo"] == sim for o in out):
            continue
        pos = posiciones.get(sim)
        prom = promedia(s)
        if pos and float(s["precio_ejec"]) < float(pos["ppc"]) and not prom:
            continue  # está abajo de tu compra pero no parece un simple rebote (o hay noticias malas): no suma más
        ya = float((pos or {}).get("valor") or 0)
        tope_titulo = total * float(op["promediar_tope_pct" if prom else "tope_titulo_pct"]) / 100 - ya
        sec = sector(sim)
        tope_sector = total * float(op["max_sector_pct"]) / 100 - por_sector.get(sec, 0.0) if sec else float("inf")
        if op.get("tamano_confianza") and not prom:
            # señal más confiable → tope por título más grande (hasta 1,5x); más floja → más chico (hasta 0,5x)
            conf = min(1.5, max(0.5, float(s["fuerza"]) / float(op["fuerza_referencia"])))
            tope_titulo = total * float(op["tope_titulo_pct"]) * conf / 100 - ya
        if sim in topes_tuyos:  # tope que pusiste vos por el chat: manda sobre todo lo demás (también al promediar)
            tope_titulo = min(tope_titulo, total * topes_tuyos[sim] / 100 - ya)
        monto = min(plata_, tope_dia, tope_titulo, tope_sector) * float(op.get("factor_tamano", 1.0))
        precio = float(s["precio_ejec"])
        cant = int(monto // (precio * (1 + k))) if precio > 0 else 0
        uno = precio * (1 + k)
        if cant < 1 and not pos and sim not in topes_tuyos and op.get("una_accion_hasta_pct") and float(op.get("factor_tamano", 1.0)) >= 1 \
                and tope_dia > 0 and uno <= min(plata_, tope_sector, total * float(op["una_accion_hasta_pct"]) / 100):
            cant = 1  # una acción sola vale más que el tope por título: se permite una, hasta este otro tope
        if cant < 1 or cant * precio * (1 + k) < op["monto_minimo"]:
            continue
        costo = cant * precio * (1 + k)
        out.append({"lado": "compra", "simbolo": sim, "cantidad": cant, "precio": precio, "monto": costo,
                    "regla": s["regla"], "motivo": "promediar" if prom else s["regla"], "clave": clave,
                    "horizonte": s.get("horizonte"), "grupo": s.get("grupo"), "relajada": bool(s.get("relajada")),
                    **({"ppc_antes": float(pos["ppc"]), "ppc_despues": (float(pos["cantidad"]) * float(pos["ppc"]) + cant * precio)
                        / (float(pos["cantidad"]) + cant)} if prom else {})})
        plata_ -= costo
        tope_dia -= costo
        if sec:
            por_sector[sec] = por_sector.get(sec, 0.0) + costo
        g_ = s.get("grupo") or "cedears"
        por_grupo[g_] = por_grupo.get(g_, 0.0) + costo
    return out


def control_vivo(xs: list[dict], entreno: dict, op: dict, estado: dict, hoy: date) -> dict:
    """Compara lo que rinde el piloto en vivo con lo que prometía el entrenamiento (una vez por semana).
    Si rinde peor que lo normal (esperado − 1 desvío) varias semanas seguidas, achica las compras a la mitad;
    cuando vuelve a rendir normal, vuelve al tamaño completo. Devuelve el estado nuevo (con 'aviso' si cambió algo)."""
    semana = f"{hoy.isocalendar()[0]}-{hoy.isocalendar()[1]}"
    st = {k_: estado.get(k_) for k_ in ("control_semana", "semanas_malas", "factor_tamano", "vivo_pct", "esperado_pct", "piso_pct")}
    st["semanas_malas"] = int(st.get("semanas_malas") or 0)
    st["factor_tamano"] = float(st.get("factor_tamano") or 1.0)
    n = int(op["control_ventana_ruedas"])
    esp, desv = entreno.get("esperado_semana_pct"), entreno.get("desvio_semana_pct")
    if st.get("control_semana") == semana or esp is None or desv is None or len(xs) < n + 1:
        return st
    a, b = xs[-n - 1], xs[-1]
    vivo = (b["valor"] - a["valor"] - (b["aportes"] - a["aportes"])) / (a["valor"] or 1) * 100
    semanas = n / 5
    esperado, piso = esp * semanas, esp * semanas - desv * semanas ** 0.5
    st.update({"control_semana": semana, "vivo_pct": round(vivo, 2), "esperado_pct": round(esperado, 2),
               "piso_pct": round(piso, 2)})
    antes = st["factor_tamano"]
    if vivo < piso:
        st["semanas_malas"] += 1
        if st["semanas_malas"] >= int(op["control_semanas_malas"]):
            st["factor_tamano"] = 0.5
    else:
        st["semanas_malas"] = 0
        st["factor_tamano"] = 1.0
    f = lambda x: f"{x:+.1f}%".replace(".", ",")  # noqa: E731
    if st["factor_tamano"] < antes:
        st["aviso"] = (f"📉 Piloto: en las últimas {n} ruedas rendí {f(vivo)} y lo normal según el pasado era {f(esperado)} "
                       f"(por debajo de {f(piso)} ya es raro). Pasó {st['semanas_malas']} semanas seguidas, así que compro "
                       "con la mitad de la plata hasta que vuelva a andar normal.")
    elif st["factor_tamano"] > antes:
        st["aviso"] = (f"📈 Piloto: volví a rendir normal ({f(vivo)} en {n} ruedas, se esperaba {f(esperado)}): "
                       "vuelvo a comprar con el tamaño completo.")
    return st


def trabado_pct(posiciones: dict, total: float, op: dict) -> float:
    if total <= 0:
        return 0.0
    t = sum(float(p.get("valor") or 0) for p in posiciones.values()
            if float(p.get("ppc") or 0) > 0 and float(p.get("cantidad") or 0) > 0
            and (float(p.get("valor") or 0) / float(p["cantidad"]) / float(p["ppc"]) - 1) * 100 <= float(op["trabado_desde_pct"]))
    return t / total * 100


# ------------------------------------------------------------------ historia del valor (freno semanal y mail diario)
def _guardado(nombre: str):
    """Archivos del piloto que no se pueden perder: van en registro/ (se guarda en el repo en cada corrida),
    no en datos/ (que es solo caché de GitHub y puede borrarse). Si quedó uno viejo en datos/, lo pasa."""
    nuevo, viejo = REG / nombre, BASE / "datos" / nombre
    if not nuevo.exists() and viejo.exists():
        REG.mkdir(parents=True, exist_ok=True)
        viejo.replace(nuevo)
    return nuevo


def leer_historia() -> dict:
    p = _guardado("piloto_valor.json")
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except ValueError:
        return {}


def anotar_valor(modo: str, valor: float, aportes: float, mep: float | None, spy: float | None) -> list[dict]:
    """Una fila por día y modo (la última revisión del día pisa a las anteriores)."""
    h = leer_historia()
    xs = h.setdefault(modo, [])
    fila = {"fecha": ahora().date().isoformat(), "valor": round(valor, 2), "aportes": round(aportes, 2),
            "mep": mep, "spy": spy}
    if xs and xs[-1]["fecha"] == fila["fecha"]:
        fila = {**xs[-1], **{k_: v_ for k_, v_ in fila.items() if v_ is not None}}
        xs[-1] = fila
    else:
        xs.append(fila)
    h[modo] = xs[-400:]
    p = _guardado("piloto_valor.json")
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(h))
    return h[modo]


def caida_semana(xs: list[dict]) -> float | None:
    """Cuánto cayó la cuenta desde su mejor día de los últimos 7 días, sin contar depósitos (en %)."""
    if len(xs) < 2:
        return None
    hoy = date.fromisoformat(xs[-1]["fecha"])
    semana = [x for x in xs if (hoy - date.fromisoformat(x["fecha"])).days <= 7]
    ajust = lambda x: x["valor"] - x["aportes"]  # noqa: E731
    mejor = max(semana, key=ajust)
    perdida = ajust(xs[-1]) - ajust(mejor)
    base = (xs[-1]["valor"] - perdida) or 1  # lo que valdría hoy la cuenta sin esa caída (incluye depósitos)
    return perdida / base * 100


def depositos_acumulados() -> float:
    p = REG / "depositos.csv"
    if not p.exists():
        return 0.0
    return sum(float(x.get("monto") or 0) for x in csv.DictReader(p.open()))


def pausar_en_bot(url: str | None, clave: str | None, motivo: str) -> bool:
    if not (url and clave):
        return False
    try:
        req = urllib.request.Request(f"{url}/piloto/pausar", data=json.dumps({"motivo": motivo}).encode(), method="POST",
                                     headers={"X-Clave": clave, "Content-Type": "application/json", "User-Agent": "iol-alertas"})
        urllib.request.urlopen(req, timeout=20).read()
        return True
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en piloto.py:598", exc_info=True)
        return False


def texto_mail(ref=None, modo: str | None = None) -> list[str]:
    """Las líneas del piloto para el mail diario: qué hizo hoy y cómo va desde que arrancó (pesos, dólares, caución, SPY)."""
    h = leer_historia()
    modo = modo or ("real" if h.get("real") else "simulado" if h.get("simulado") else None)
    if not modo:
        return []
    xs = h[modo]
    hoy = ahora().date().isoformat()
    L = [f"Modo: {'con tu plata' if modo == 'real' else 'simulado (plata ficticia)'}."]
    ops = [x for x in leer_registro() if x["fecha"][:10] == hoy and x["modo"] == modo and x["estado"] not in ("error", "rechazada")]
    if ops:
        for x in ops:
            verbo = "Compró" if x["lado"] == "compra" else "Vendió"
            extra = f" ({float(x['resultado_pct']):+.1f}% neto)".replace(".", ",") if x.get("resultado_pct") else ""
            L.append(f"• {verbo} {x['cantidad']} {x['simbolo']} a {plata(float(x['precio']))}{extra} · {x['estado']}")
    else:
        L.append("Hoy no operó.")
    if len(xs) >= 2:
        a, b = xs[0], xs[-1]
        puesto = b["aportes"] - a["aportes"]
        gan = b["valor"] - a["valor"] - puesto
        pct_ = gan / a["valor"] * 100 if a["valor"] else 0
        L.append(f"Desde que arrancó ({a['fecha'][8:10]}/{a['fecha'][5:7]}): {'+' if gan >= 0 else ''}{plata(gan)} "
                 + f"({pct_:+.1f}%)".replace(".", ",") + (" sin contar depósitos" if abs(puesto) >= 1 else "") + ".")
        if a.get("mep") and b.get("mep"):
            usd = b["valor"] / b["mep"] - a["valor"] / a["mep"] - puesto / b["mep"]
            L.append(f"En dólares: {'+' if usd >= 0 else '-'}US${abs(usd):,.0f}".replace(",", ".") +
                     f" ({(usd / (a['valor'] / a['mep']) * 100):+.1f}%)".replace(".", ","))
        if len(xs) >= 2 and xs[-2]:
            c, d = xs[-2], xs[-1]
            g_dia = d["valor"] - c["valor"] - (d["aportes"] - c["aportes"])
            L.insert(1, f"Hoy: {'+' if g_dia >= 0 else ''}{plata(g_dia)}.")
        comp = []
        if ref is not None:
            try:
                cau = ref.caucion_acumulada(date.fromisoformat(a["fecha"]))
                comp.append(f"caución {cau:+.1f}%".replace(".", ","))
            except Exception:  # noqa: BLE001
                _log.debug("ignorado en piloto.py:639", exc_info=True)
                pass
        if a.get("spy") and b.get("spy"):
            comp.append(f"comprar y mantener SPY {(b['spy'] / a['spy'] - 1) * 100:+.1f}%".replace(".", ","))
        if comp:
            L.append("Contra no hacer nada en el mismo tiempo: " + " · ".join(comp) + ".")
    return L


def tramo(p: dict, neta: float, op: dict) -> tuple[int, str] | None:
    """Venta escalonada. p: {cantidad, tramos (cuántos ya vendió), pico (mejor ganancia neta vista)}.
    Devuelve (cuántas vender, motivo) o None. Nunca vende ganando menos que venta_min_pct."""
    if not op.get("escalonado"):
        return None
    cant = int(math.floor(float(p["cantidad"])))
    hechos = int(p.get("tramos") or 0)
    minimo = float(op.get("venta_min_pct") or 0)
    if cant < 1 or neta < max(minimo, 0.0001):
        return None
    niveles = op.get("tramos") or []
    if hechos < len(niveles) and neta >= float(niveles[hechos][0]):
        n = max(1, round(cant * float(niveles[hechos][1])))
        return (cant if n >= cant else n), f"tramo_{hechos + 1}"
    if hechos >= len(niveles) and float(p.get("pico") or neta) - neta >= float(op["trailing_pts"]):
        return cant, "se_dio_vuelta"
    return None


def ventas_por_diversificar(posiciones: dict[str, dict], cotiz: dict, k: float, total: float, op: dict) -> list[dict]:
    """Lo que pesa demasiado en tu cuenta: vende el excedente (no todo) si esa venta gana neto. Así la plata se reparte
    en otros títulos con señal. Si está en pérdida, espera."""
    out = []
    if total <= 0:
        return out
    for sim, p in posiciones.items():
        bid = (cotiz.get(sim) or {}).get("bid")
        if not bid:
            continue
        valor = float(p["cantidad"]) * bid
        if valor / total * 100 <= float(op["diversificar_max_pct"]):
            continue
        neta = (bid * (1 - k)) / (float(p["ppc"]) * (1 + k)) * 100 - 100
        if neta < max(float(op["diversificar_ganancia_min_pct"]), float(op.get("venta_min_pct") or 0)):
            continue
        cant = math.ceil((valor - total * float(op["diversificar_objetivo_pct"]) / 100) / bid)
        if cant >= 1:
            out.append({"tipo": "VENTA", "simbolo": sim, "regla": "diversificar", "precio_ejec": bid, "neta": neta,
                        "fuerza": neta, "cantidad": cant,
                        "peso_pct": round(valor / total * 100, 1)})
    return out


def pedido_a_orden(p: dict, modo: str, posiciones: dict, cotiz: dict, iol, disponible: float, op: dict, k: float,
                   hoy_txt: str, avisar) -> tuple[list[dict], bool]:
    """Un pedido tuyo del chat → ([orden], ¿ya está resuelto?). Lo confirmaste en el bot, pero se vuelve a mirar:
    - si lo confirmaste con el piloto en otro modo (p. ej. simulado) y ahora está en real, NO lo hace;
    - si la venta hoy da pérdida y no aceptaste vender en pérdida al confirmar, NO la hace;
    - si el precio se movió más de 5% en tu contra desde que confirmaste, NO lo hace (te pide confirmarlo de nuevo);
    - sin precio (mercado cerrado) espera a la próxima revisión, hasta 3 días."""
    sim = str(p.get("simbolo") or "").upper()
    lado = "venta" if p.get("lado") == "venta" else "compra"
    acepta = set(p.get("acepta") or [])

    def no(motivo):
        avisar(f"🤖 No hice tu pedido de {lado} de {sim}: {motivo}")
        return [], True

    if p.get("modo") and p["modo"] != modo:
        return no(f"lo confirmaste con el piloto en {p['modo']} y ahora está en {modo}. Si lo querés igual, pedímelo de nuevo.")
    q = cotiz.get(sim) or {}
    if not q.get("ask" if lado == "compra" else "bid") and iol:
        try:
            q = iol.cotizacion(sim) or q
        except Exception:  # noqa: BLE001
            _log.debug("ignorado en piloto.py:pedido", exc_info=True)
    precio = q.get("ask" if lado == "compra" else "bid")
    if not precio:
        try:
            viejo = (ahora() - datetime.fromisoformat(str(p.get("creado")).replace("Z", "+00:00"))).days >= 3
        except ValueError:
            viejo = True
        if viejo:
            return no("en 3 días no encontré precio (¿ticker mal escrito?). Si lo querés, pedímelo de nuevo.")
        return [], False  # mercado cerrado: lo hace en la próxima revisión con precio
    precio = float(precio)
    ref = float(p.get("precio_ref") or 0)
    if ref and (precio > ref * 1.05 if lado == "compra" else precio < ref * 0.95):
        return no(f"el precio se movió {abs(precio / ref - 1) * 100:.1f}% en tu contra desde que lo confirmaste "
                  f"({plata(ref)} → {plata(precio)}). Si lo querés igual, pedímelo de nuevo.".replace(".", ",", 1))
    pos = posiciones.get(sim)
    neta = None
    if lado == "venta":
        tiene = int(float((pos or {}).get("cantidad") or 0))
        if tiene < 1:
            return no("no lo tenés" + (" en la simulación." if modo == "simulado" else "."))
        if p.get("proporcion"):
            cant = int(math.floor(tiene * float(p["proporcion"]) + 1e-9))
        elif p.get("cantidad"):
            cant = min(int(float(p["cantidad"])), tiene)
        else:
            cant = tiene
        neta = (precio * (1 - k)) / (float(pos["ppc"]) * (1 + k)) * 100 - 100
        if neta < 0 and "perdida" not in acepta:
            return no(f"hoy venderías en pérdida ({neta:+.1f}% neto) y al confirmar no aceptaste vender perdiendo. "
                      "Si igual querés, pedímelo de nuevo y tocá \"Sí, igual\".".replace(".", ",", 1))
    else:
        plata_ = max(0.0, disponible - float(op["reserva_pesos"]))
        alcanza = int(plata_ // (precio * (1 + k)))
        if p.get("cantidad"):
            cant = min(int(float(p["cantidad"])), alcanza)
        else:
            cant = int(min(float(p.get("monto") or 0), plata_) // (precio * (1 + k)))
    if cant < 1:
        return no("no alcanza la plata para una." if lado == "compra" else "la parte que pediste da menos de una acción.")
    return [{"lado": lado, "simbolo": sim, "cantidad": cant, "precio": precio,
             "monto": cant * precio * ((1 - k) if lado == "venta" else (1 + k)),
             "regla": (pos or {}).get("regla", "") if lado == "venta" else "pedido",
             "motivo": "pedido tuyo", "clave": f"{hoy_txt}:pedido:{p.get('id')}", "neta": neta}], True


def ruedas_desde(fecha_txt: str, hoy: date) -> int:
    d = date.fromisoformat(fecha_txt[:10])
    return sum(1 for i in range((hoy - d).days) if date.fromordinal(d.toordinal() + i + 1).weekday() < 5)


def ventas_por_plazo(posiciones: dict[str, dict], cotiz: dict, k: float, hoy: date) -> list[dict]:
    """Lo que compró el piloto y ya cumplió el plazo que probó el backtest: se vende si gana (si pierde, se espera)."""
    out = []
    for sim, p in posiciones.items():
        h, f = p.get("horizonte"), p.get("fecha")
        bid = (cotiz.get(sim) or {}).get("bid")
        if not (h and f and bid) or ruedas_desde(f, hoy) < int(float(h)):
            continue
        neta = (bid * (1 - k)) / (float(p["ppc"]) * (1 + k)) * 100 - 100
        if neta > 0:
            out.append({"tipo": "VENTA", "simbolo": sim, "regla": "plazo_cumplido", "precio_ejec": bid, "neta": neta,
                        "fuerza": neta})
    return out


# ------------------------------------------------------------------ una vuelta del piloto
def correr(*, iol, cfg: dict, senales: list[dict], tenencia: dict, cotiz: dict, caja: dict | None, k: float,
           evaluar=None, usuario: str = "", clave: str = "", url_bot: str | None = None, clave_bot: str | None = None,
           avisar=None, broker=None, preguntar=None, noticias=None, urgente=None, mep: float | None = None,
           cotizar_usd=None) -> dict:
    """Devuelve el resumen para la foto del bot. `evaluar(sim, pos)` → señales de venta para posiciones simuladas.
    `avisar(texto)` manda el mensaje por Telegram. `broker` permite usar un IOL de mentira en las pruebas."""
    op = opciones(cfg)
    avisar = avisar or (lambda t: None)
    control, pedidos, ok_bot = leer_control(url_bot, clave_bot, op["modo_por_defecto"])
    modo = control["modo"]
    hoy = ahora().date()
    hoy_txt = hoy.isoformat()
    registro = leer_registro()
    bloqueadas = reglas_bloqueadas(registro, int(op["min_cerradas_para_juzgar"]))
    entreno = leer_entrenamiento()
    # lo que ajustó el entrenamiento semanal pisa a la config (se adapta solo a lo que va funcionando)
    op = {**op, **{k_: v_ for k_, v_ in (entreno.get("ajustes") or {}).items() if k_ in DEFECTO}}
    for r_, v_ in (entreno.get("reglas_que_pierden") or {}).items():
        bloqueadas.setdefault(r_, v_)
    grupos = (set(op["grupos"]) | set(control.get("incluir_grupos") or [])) - set(control.get("evitar_grupos") or [])
    senales = [s_ for s_ in senales if s_["tipo"] != "COMPRA" or s_.get("grupo", "cedears") in grupos]
    if modo == "simulado" and not op["avisar_simulado"]:
        avisar_original, avisar = avisar, (lambda t: None)
    else:
        avisar_original = avisar
    de_hoy = [x for x in registro if x["fecha"][:10] == hoy_txt and x["modo"] == modo and x["estado"] not in ("rechazada", "error")]
    claves = {x["clave"] for x in de_hoy}
    # órdenes que ya fallaron hoy: se reintentan, pero el aviso sale una sola vez
    ya_avisadas = {x["clave"] for x in registro if x["fecha"][:10] == hoy_txt and x["estado"] == "error"}
    compras_hoy = sum(float(x["monto"] or 0) for x in de_hoy if x["lado"] == "compra")
    resumen = {"modo": modo, "pausado": bool(control.get("pausado")), "control_ok": ok_bot,
               "no_comprar": control.get("no_comprar") or [], "no_vender": control.get("no_vender") or [],
               "evitar_grupos": control.get("evitar_grupos") or [],
               "incluir_grupos": control.get("incluir_grupos") or [], "topes": control.get("topes") or {},
               "pausado_hasta": control.get("pausado_hasta"),
               "reglas_apagadas": {r: round(v, 1) for r, v in bloqueadas.items()}, "actualizado": ahora().isoformat(timespec="minutes")}
    if modo == "apagado":
        resumen["hoy"] = []
        # aunque esté apagado, prueba la API (sin operar): si no, nunca se puede pasar a real desde el bot
        _validar_api(resumen, [], tenencia, cotiz, usuario, clave, broker, op, hoy_txt)
        return resumen

    # posiciones sobre las que decide: las reales (en real) o las de la plata ficticia (en simulado)
    regla_de = {}  # lo que compró el piloto: regla, fecha y plazo (para venderlo cuando cumpla el plazo)
    for x in registro:
        if x["lado"] == "compra" and x["modo"] == modo and x["estado"] in ("simulada", "ejecutada", "enviada"):
            try:
                det = json.loads(x.get("detalle") or "{}")
            except ValueError:
                det = {}
            regla_de[x["simbolo"]] = {"regla": x["regla"], "fecha": x["fecha"], "horizonte": det.get("horizonte")}
    sim_ = leer_simulada(op) if modo == "simulado" else None
    if modo == "real":
        posiciones = {}
        for sim, a in tenencia.items():
            q = cotiz.get(sim) or {}
            precio = q.get("bid") or float(a.get("ultimoPrecio") or 0)
            posiciones[sim] = {"cantidad": float(a.get("cantidad") or 0), "ppc": float(a["ppc"]),
                               "valor": float(a.get("cantidad") or 0) * precio, **regla_de.get(sim, {}),
                               "grupo": "cedears" if (a.get("titulo") or {}).get("tipo") == "CEDEARS" else "acciones"}
        disponible = float((caja or {}).get("disponible") or 0)
        total = float((caja or {}).get("total") or 0)
        senales_vta = list(senales)
    else:
        posiciones = {}
        for sim, p in sim_["posiciones"].items():
            q = cotiz.get(sim) or {}
            precio = q.get("bid") or p["ppc"]
            posiciones[sim] = {**p, "valor": p["cantidad"] * precio,
                               "grupo": p.get("grupo") or ("cedears" if sector(sim) else None)}
        disponible = sim_["efectivo"]
        total = sim_["efectivo"] + sum(p["valor"] for p in posiciones.values())
        senales_vta = [s for s in senales if s["tipo"] == "COMPRA"]
        if evaluar:
            for sim, p in posiciones.items():
                try:
                    senales_vta += [s for s in evaluar(sim, p) if s["tipo"] == "VENTA"]
                except Exception:  # noqa: BLE001
                    _log.debug("ignorado en piloto.py:782", exc_info=True)
                    continue
    # dólares de la cuenta: se compran CEDEARs en dólares (especie D) y lo que se compró así se vende en dólares
    usar_usd = bool(op.get("usar_dolares")) and bool(mep)
    if modo == "real":
        usd_total = float((caja or {}).get("dolares") or 0)
        usd = float((caja or {}).get("dolares_operar", usd_total) or 0)
    else:
        if "efectivo_usd" not in sim_:
            ini = op.get("capital_simulado_usd")
            sim_["efectivo_usd"] = float(ini if ini is not None else (caja or {}).get("dolares") or 0)
        usd = usd_total = float(sim_["efectivo_usd"])
    usd_libre = max(0.0, usd - float(op["reserva_dolares"])) if usar_usd else 0.0
    total += usd_total * float(mep or 0)
    lotes_todos = _leer_lotes_usd()
    lotes = {s_: l_ for s_, l_ in (lotes_todos.get(modo) or {}).items() if s_ in posiciones}
    for s_, l_ in lotes.items():  # si vendiste por tu cuenta, el lote en dólares no puede ser más que lo que tenés
        if float(l_["cant"]) > float(posiciones[s_]["cantidad"]):
            l_["costo_usd"] *= float(posiciones[s_]["cantidad"]) / float(l_["cant"]); l_["cant"] = float(posiciones[s_]["cantidad"])
    senales_vta += ventas_por_plazo(posiciones, cotiz, k, hoy)
    senales_vta += ventas_por_diversificar(posiciones, cotiz, k, total, op)  # después de las que venden todo
    # forma de vender elegida por el entrenamiento: todo a un objetivo, o por partes (y el resto corre)
    venta_e = entreno.get("venta_elegida") or {}
    tramos_st = _leer_tramos()
    if venta_e.get("tipo") == "escalonado":
        op = {**op, "escalonado": True, "tramos": venta_e["tramos"], "trailing_pts": venta_e["trailing_pts"]}
    for sim, p in posiciones.items():
        bid = (cotiz.get(sim) or {}).get("bid")
        if not bid:
            continue
        neta = (bid * (1 - k)) / (float(p["ppc"]) * (1 + k)) * 100 - 100
        st = tramos_st.get(sim)
        if not st or float(p["cantidad"]) > float(st["cant"]) + 1e-9:  # posición nueva o compró más: arranca de cero
            st = {"cant": float(p["cantidad"]), "tramos": 0, "pico": neta}
        st["pico"], st["cant"] = max(float(st["pico"]), neta), float(p["cantidad"])
        tramos_st[sim] = st
        t_ = tramo({**p, **st}, neta, op)
        if t_:
            senales_vta.append({"tipo": "VENTA", "simbolo": sim, "regla": t_[1], "precio_ejec": bid, "neta": neta,
                                "fuerza": neta, "cantidad": t_[0]})
    for sim in [s_ for s_ in tramos_st if s_ not in posiciones]:
        tramos_st.pop(sim)
    tp = venta_e.get("take_profit", entreno.get("take_profit_elegido")) if not op.get("escalonado") else None
    if tp:
        for sim, p in posiciones.items():
            bid = (cotiz.get(sim) or {}).get("bid")
            neta = (bid * (1 - k)) / (float(p["ppc"]) * (1 + k)) * 100 - 100 if bid else None
            if neta is not None and neta >= float(tp):
                senales_vta.append({"tipo": "VENTA", "simbolo": sim, "regla": "take_profit", "precio_ejec": bid,
                                    "neta": neta, "fuerza": neta})

    if noticias and op.get("promediar"):
        for s_ in senales_vta:
            p_ = posiciones.get(s_["simbolo"])
            if s_["tipo"] == "COMPRA" and p_ and s_.get("rebote") and float(s_["precio_ejec"]) < float(p_["ppc"]):
                try:
                    s_["noticias_malas"] = noticias(s_["simbolo"]) <= float(op["noticias_malas_hasta"])
                except Exception:  # noqa: BLE001
                    _log.debug("ignorado en piloto.py:839", exc_info=True)
                    s_["noticias_malas"] = True  # sin poder leer las noticias, no se arriesga a sumar más

    # freno semanal: si la cuenta cayó mucho en la semana, se pausa sola y te avisa aunque estés en no molestar
    spy = (cotiz.get("SPY") or {}).get("ultimo")
    hist = anotar_valor(modo, total, depositos_acumulados() if modo == "real" else 0.0, mep, spy)
    caida = caida_semana(hist)
    resumen["caida_semana_pct"] = round(caida, 2) if caida is not None else None
    e_f = _estado_api()
    if (caida is not None and caida <= -float(op["freno_semana_pct"]) and not control.get("pausado")
            and (not e_f.get("freno") or (hoy - date.fromisoformat(e_f["freno"])).days > 7)):
        motivo = f"la cuenta cayó {abs(caida):.1f}% en la semana (sin contar depósitos)".replace(".", ",")
        control = {**control, "pausado": True}
        pausar_en_bot(url_bot, clave_bot, motivo)
        _guardar_estado_api({"freno": hoy_txt})
        (urgente or avisar_original)(f"🛑 Piloto: me pausé solo porque {motivo}. No compro ni vendo nada hasta que me "
                                     "digas /seguir. Mirá cómo quedó con /piloto.")
        resumen["pausado"], resumen["freno"] = True, motivo
    # control en vivo: ¿rinde como prometía el entrenamiento? si no, achica las compras
    st_c = control_vivo(hist, entreno, op, _estado_api(), hoy)
    aviso_c = st_c.pop("aviso", None)
    _guardar_estado_api(st_c)
    op = {**op, "factor_tamano": st_c["factor_tamano"]}
    resumen["control_vivo"] = st_c
    if aviso_c:
        avisar_original(aviso_c)
    t_pct = trabado_pct(posiciones, total, op)
    if t_pct > float(op["max_trabado_pct"]):
        resumen["compras_frenadas"] = round(t_pct, 1)
        if e_f.get("aviso_trabado") != hoy_txt and not control.get("pausado"):
            avisar_original(f"🤖 Piloto: el {t_pct:.0f}% de tu cuenta está en posiciones que pierden "
                            f"{abs(float(op['trabado_desde_pct'])):.0f}% o más: hoy no sumo a lo que ya tenés (ni promedio). "
                            "La plata libre la sigo usando en títulos nuevos con señal.")
            _guardar_estado_api({"aviso_trabado": hoy_txt})

    ordenes = decidir(senales_vta, posiciones, disponible + usd_libre * float(mep or 0), total, control, op, k, claves,
                      compras_hoy, len(de_hoy), bloqueadas, hoy_txt)

    # pedidos tuyos explícitos (/compra, /vende, "comprá XROX", "vendé la mitad de YPFD"): se atienden aunque esté
    # pausado, porque los confirmaste con un botón. Igual se vuelven a chequear acá, con el precio de este momento.
    hechos = []
    for p in pedidos:
        ordenes_p, listo = pedido_a_orden(p, modo, posiciones, cotiz, iol, disponible, op, k, hoy_txt, avisar_original)
        ordenes += ordenes_p
        if listo:
            hechos.append(str(p.get("id")))

    ordenes = repartir_monedas(ordenes, op, k, mep, max(0.0, disponible - float(op["reserva_pesos"])), usd_libre, lotes,
                               lambda s_: (cotizar_usd or (lambda x: iol.cotizacion(x + "D") if iol else None))(s_))

    # validar la API de órdenes una vez por día (estimación: NO opera). En real, sin esto no se manda nada.
    broker = _validar_api(resumen, ordenes, tenencia, cotiz, usuario, clave, broker, op, hoy_txt)
    api = {"ok": resumen["api_ok"], "error": resumen["api_error"]}

    filas = []
    tag = "" if modo == "real" else " (simulado)"
    for o in ordenes:
        base = {"fecha": ahora().isoformat(timespec="minutes"), "modo": modo, "lado": o["lado"], "simbolo": o["simbolo"],
                "cantidad": o["cantidad"], "precio": round(o["precio"], 2), "monto": round(o["monto"], 2),
                "regla": o.get("regla", ""), "motivo": o.get("motivo", ""), "clave": o["clave"],
                "resultado_pct": round(o["neta"], 2) if o.get("neta") is not None else "",
                "detalle": json.dumps({k_: v_ for k_, v_ in {"horizonte": o.get("horizonte"), "moneda": o.get("moneda"),
                                       "precio_usd": o.get("precio_usd"), "monto_usd": round(o["monto_usd"], 2) if o.get("monto_usd") else None,
                                       "neta_usd": round(o["neta_usd"], 2) if o.get("neta_usd") is not None else None}.items() if v_ is not None})
                          if o.get("horizonte") or o.get("moneda") else ""}
        en_usd = o.get("moneda") == "usd"
        como = (f" con dólares a US$ {o['precio_usd']:.2f} c/u (≈ US$ {o['monto_usd']:.2f} con comisiones)" if en_usd and o["lado"] == "compra"
                else f" en dólares a US$ {o['precio_usd']:.2f} c/u (≈ US$ {o['monto_usd']:.2f} netos)" if en_usd else "").replace(".", ",")
        verbo = "Compré" if o["lado"] == "compra" else "Vendí"
        porque = (f"promediar a la baja: señal de rebote sin noticias malas, tu precio promedio pasa de {plata(o['ppc_antes'])} "
                  f"a {plata(o['ppc_despues'])}" if o.get("motivo") == "promediar" else
                  "diversificar: pesaba demasiado en tu cuenta, vendo solo el excedente y ganando" if o.get("motivo") == "diversificar" else
                  f"venta por partes ({o['motivo'].replace('tramo_', 'tramo ')}): aseguro ganancia y el resto sigue corriendo"
                  if str(o.get("motivo")).startswith("tramo_") else
                  "lo que quedaba: la suba se dio vuelta, vendo ganando" if o.get("motivo") == "se_dio_vuelta" else
                  "pedido tuyo" if o.get("motivo") == "pedido tuyo" else
                  "cumplió el plazo y gana" if o.get("motivo") == "plazo_cumplido" else
                  "llegó a su objetivo" if o.get("motivo") == "take_profit" else
                  f"señal: {o.get('motivo')}" + (" (acción argentina, regla menos probada que las de CEDEARs)" if o.get("relajada") else ""))
        extra = f" · {o['neta']:+.1f}% neto".replace(".", ",") if o.get("neta") is not None else ""
        if modo == "simulado":
            if o["lado"] == "compra":
                if en_usd:
                    if o["monto_usd"] > sim_["efectivo_usd"] + .01:
                        continue
                    sim_["efectivo_usd"] -= o["monto_usd"]
                elif o["monto"] > sim_["efectivo"] + 1:
                    continue
                else:
                    sim_["efectivo"] -= o["monto"]
                p = sim_["posiciones"].get(o["simbolo"])
                cant_tot = o["cantidad"] + (p["cantidad"] if p else 0)
                ppc = ((p["cantidad"] * p["ppc"] if p else 0) + o["cantidad"] * o["precio"]) / cant_tot
                sim_["posiciones"][o["simbolo"]] = {"cantidad": cant_tot, "ppc": ppc, "regla": o.get("regla", ""),
                                                    "fecha": hoy_txt, "horizonte": o.get("horizonte"),
                                                    "grupo": o.get("grupo") or (p or {}).get("grupo")}
            else:
                p = sim_["posiciones"].get(o["simbolo"])
                if not p:
                    continue
                cant = min(o["cantidad"], p["cantidad"])
                if en_usd:
                    sim_["efectivo_usd"] += cant * o["precio_usd"] * (1 - k)
                else:
                    sim_["efectivo"] += cant * o["precio"] * (1 - k)
                p["cantidad"] -= cant
                if p["cantidad"] <= 1e-9:
                    sim_["posiciones"].pop(o["simbolo"])
            filas.append({**base, "estado": "simulada"})
            if en_usd:
                _mover_lote(lotes, o)
            avisar(f"🤖 Piloto{tag}: {verbo.lower()} {o['cantidad']} {o['simbolo']}"
                   + (como if en_usd else f" a {plata(o['precio'])} (≈ {plata(o['monto'])} con comisiones)")
                   + f"{extra}. Por qué: {porque}.")
            continue
        # real
        if not api["ok"]:
            filas.append({**base, "estado": "error", "detalle": f"API de órdenes sin validar: {api['error'] or 'sin datos'}"})
            if o["clave"] not in ya_avisadas:
                avisar(f"⚠️ Piloto: no mandé la {o['lado']} de {o['simbolo']} porque la API de órdenes de IOL no respondió bien "
                       f"({(api['error'] or 'sin validar')[:150]}). Sigo intentando en la próxima revisión.")
            continue
        try:
            broker = broker or Broker(usuario, clave)
            sim_orden, precio_orden = (o["simbolo"] + "D", o["precio_usd"]) if en_usd else (o["simbolo"], o["precio"])
            if en_usd:  # la especie en dólares se valida con una estimación (no opera) antes de mandarla
                broker.estimar(o["lado"], sim_orden, int(o["cantidad"]), float(precio_orden), op["plazo"])
            r = broker.ordenar(o["lado"], sim_orden, o["cantidad"], precio_orden, op["plazo"], o["clave"])
            ok = r.get("successful_purchase", True) and r.get("order_id")
            msgs = "; ".join(str(m.get("message") or m) for m in (r.get("messages") or []))[:200]
            filas.append({**base, "order_id": r.get("order_id", ""), "estado": "enviada" if ok else "rechazada",
                          "detalle": base["detalle"] or msgs})
            if ok and en_usd:
                _mover_lote(lotes, o)
            if ok:
                avisar(f"🤖 Piloto: mandé la orden — {verbo.lower()} {o['cantidad']} {o['simbolo']}"
                       + (como if en_usd else f" a {plata(o['precio'])} (límite, ≈ {plata(o['monto'])} con comisiones)")
                       + f"{extra}. Por qué: {porque}. "
                       f"Te aviso cuando se ejecute. Para frenar todo: /pausar")
            else:
                avisar(f"⚠️ Piloto: IOL rechazó la {o['lado']} de {o['simbolo']}" + (f": {msgs}" if msgs else "."))
        except Exception as e:  # noqa: BLE001
            filas.append({**base, "estado": "error", "detalle": str(e)[:300]})
            if o["clave"] not in ya_avisadas:
                avisar(f"⚠️ Piloto: no pude mandar la {o['lado']} de {o['simbolo']} ({str(e)[:150]}). Reintento en la próxima revisión.")

    anotar(filas)
    for x in filas:
        if x["lado"] == "venta" and x["estado"] in ("simulada", "enviada") and x["simbolo"] in tramos_st:
            st = tramos_st[x["simbolo"]]
            st["cant"] = max(0.0, float(st["cant"]) - float(x["cantidad"]))
            if str(x["motivo"]).startswith("tramo_"):
                st["tramos"] = int(st["tramos"]) + 1
    _guardar_tramos(tramos_st)
    lotes_todos[modo] = lotes
    _guardar_lotes_usd(lotes_todos)
    if modo == "simulado":
        guardar_simulada(sim_)
    pedidos_hechos(url_bot, clave_bot, hechos)

    # en real: ¿se ejecutaron las órdenes de hoy?
    if modo == "real" and usuario and any(x["estado"] == "enviada" for x in leer_registro() if x["fecha"][:10] == hoy_txt):
        try:
            broker = broker or Broker(usuario, clave)
            actualizar_estados(broker.operaciones_de_hoy(), avisar)
        except Exception as e:  # noqa: BLE001
            resumen["error_estado"] = str(e)[:200]

    # cuando el entrenamiento cambia algún ajuste, te lo cuenta (una vez)
    if entreno.get("cambios") and _estado_api().get("cambios_avisados") != entreno.get("fecha"):
        import piloto_historia as H
        linea = H.texto_cambios(entreno)
        if linea:
            avisar_original("🧠 Piloto: re-entrené con los datos de la semana. " + linea)
        _guardar_estado_api({"cambios_avisados": entreno.get("fecha")})

    # avisos de reglas que se apagan (una vez)
    nuevas_apagadas = set(bloqueadas) - set(_estado_api().get("apagadas_avisadas") or [])
    if nuevas_apagadas:
        avisar_original("🧠 Piloto: dejo de usar " + ", ".join(f"{r} ({bloqueadas[r]:+.1f}% promedio)".replace(".", ",")
                                                      for r in sorted(nuevas_apagadas))
               + ": con operaciones de verdad viene perdiendo, aunque en el backtest ganaba.")
        e_ = _estado_api()
        e_["apagadas_avisadas"] = sorted(set(e_.get("apagadas_avisadas") or []) | nuevas_apagadas)
        _guardar_estado_api(e_)

    if entreno and "error" not in entreno:
        resumen["entrenamiento"] = {k_: entreno.get(k_) for k_ in (
            "fecha", "desde", "hasta", "capital", "final", "resultado_pct", "caucion_pct", "peor_caida_pct", "operaciones",
            "ganadoras", "promedio_pct", "abiertas_perdiendo", "take_profit_elegido", "reglas_que_pierden",
            "venta_elegida", "estrategias_probadas", "ajustes", "cambios")}

    v_ = leer_validacion()
    if v_.get("estrategias"):
        resumen["validacion"] = {"fecha": v_.get("fecha"), "intocable_desde": v_.get("intocable_desde"),
                                 "sistema": v_["estrategias"].get("sistema"), "intocable": v_.get("intocable"),
                                 "lasso_mejora_al_sistema": v_.get("lasso_mejora_al_sistema"),
                                 "features_estables": v_.get("features_estables")}

    if control.get("programado") and modo == "real" and _estado_api().get("arranque_avisado") != str(control.get("real_desde")):
        avisar_original("🟢 Piloto: arranqué con tu plata, como lo programaste. CEDEARs y acciones argentinas (estas con reglas menos probadas), 15% por título (20% promediando a la baja), solo vende ganando al menos 5% neto. "
                        "Te aviso cada orden. Para frenarlo: /pausar o /piloto apagado."
                        + ("" if api["ok"] else f"\n⚠️ Pero la API de órdenes de IOL todavía no respondió bien "
                           f"({(api['error'] or 'sin validar')[:150]}): hasta que responda no mando nada."))
        _guardar_estado_api({"arranque_avisado": str(control.get("real_desde"))})

    # el día que elegiste: te pregunta con un botón si pasa a real (nunca pasa solo)
    dia = op.get("pedir_real_el")
    e_ = _estado_api()
    if dia and hoy_txt >= str(dia) and modo != "real" and api["ok"] and e_.get("pregunta_real") != str(dia) and preguntar:
        import piloto_historia as H
        preguntar("🤖 Piloto automático: hoy es el día que pediste para que arranque solo con tu plata.\n\n"
                  + "\n".join(H.texto(entreno)) + "\n\n"
                  "Con tu plata real: CEDEARs y acciones argentinas (estas con reglas menos probadas), hasta 15% de la cuenta por título (20% si promedia a la baja en un rebote sin noticias malas) y 20% por día, máximo 4 órdenes por día, "
                  "órdenes límite, solo vende ganando al menos 5% neto y nunca caución. Te aviso cada orden. Que haya andado en el pasado "
                  "no garantiza nada: podés perder plata.\n\nLo frenás cuando quieras con /pausar.",
                  [[("✅ Sí, que opere con mi plata", "pr:si")], [("No, todavía no", "pr:no")]])
        _guardar_estado_api({"pregunta_real": str(dia)})
    elif dia and hoy_txt >= str(dia) and modo != "real" and api["ok"] is False and e_.get("aviso_api_real") != hoy_txt:
        avisar_original(f"⚠️ Piloto: hoy tenía que preguntarte si arranca con tu plata, pero la API de órdenes de IOL no "
                        f"respondió bien ({(api['error'] or '')[:150]}). Lo reintento en la próxima revisión.")
        _guardar_estado_api({"aviso_api_real": hoy_txt})

    if usar_usd or lotes:
        resumen["dolares"] = {"disponible": round(usd, 2), "comprado_en_dolares": {s_: {"cantidad": l_["cant"], "costo_usd": round(l_["costo_usd"], 2)}
                                                                                   for s_, l_ in lotes.items()}}
    reg = leer_registro()
    resumen["hoy"] = [{k_: x[k_] for k_ in ("fecha", "lado", "simbolo", "cantidad", "precio", "monto", "estado", "motivo")}
                      for x in reg if x["fecha"][:10] == hoy_txt and x["modo"] == modo]
    if modo == "simulado":
        valor = sim_["efectivo"] + sim_.get("efectivo_usd", 0) * float(mep or 0) + sum(
            p["cantidad"] * ((cotiz.get(s_) or {}).get("bid") or p["ppc"]) * (1 - k) for s_, p in sim_["posiciones"].items())
        resumen["simulado"] = {"desde": sim_["desde"], "capital_inicial": sim_["capital_inicial"], "valor": round(valor),
                               "efectivo": round(sim_["efectivo"]), "efectivo_usd": round(sim_.get("efectivo_usd", 0), 2),
                               "resultado_pct": round((valor / sim_["capital_inicial"] - 1) * 100, 2),
                               "posiciones": {s_: {"cantidad": p["cantidad"], "ppc": round(p["ppc"], 2)}
                                              for s_, p in sim_["posiciones"].items()}}
    cerradas = [x for x in reg if x["modo"] == modo and x["lado"] == "venta" and x.get("resultado_pct") not in (None, "")
                and x["estado"] in ("simulada", "ejecutada")]
    if cerradas:
        v = [float(x["resultado_pct"]) for x in cerradas]
        resumen["cerradas"] = {"n": len(v), "ganadoras": sum(1 for x in v if x > 0), "promedio_pct": round(sum(v) / len(v), 2)}
    return resumen


ESTADOS = {"completed": "ejecutada", "finished": "ejecutada", "cancelled": "cancelada", "rejected": "rechazada",
           "pending": "enviada"}


def actualizar_estados(operaciones: list[dict], avisar) -> None:
    """Cruza las órdenes 'enviadas' con lo que dice IOL y avisa cuando se ejecutan, cancelan o rechazan."""
    por_id = {str(o.get("order_id")): o for o in operaciones if o.get("order_id") is not None}
    reg = leer_registro()
    cambio = False
    for x in reg:
        if x["estado"] != "enviada" or x["order_id"] not in por_id:
            continue
        o = por_id[x["order_id"]]
        nuevo = ESTADOS.get(str(o.get("status") or "").lower(), "enviada")
        if nuevo == "enviada":
            continue
        x["estado"], cambio = nuevo, True
        ej = o.get("executed") or {}
        if nuevo == "ejecutada":
            avisar(f"✅ Piloto: se ejecutó la {x['lado']} de {ej.get('qty') or x['cantidad']} {x['simbolo']}"
                   + (f" a {plata(float(ej['price']))}" if ej.get("price") else "") + ".")
        else:
            avisar(f"ℹ️ Piloto: la {x['lado']} de {x['simbolo']} quedó {nuevo} en IOL.")
    if cambio:
        reescribir_registro(reg)


def _leer_tramos() -> dict:
    p = _guardado("piloto_tramos.json")
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except ValueError:
        return {}


def _guardar_tramos(d: dict) -> None:
    p = _guardado("piloto_tramos.json")
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(d))



def _validar_api(resumen, ordenes, tenencia, cotiz, usuario, clave, broker, op, hoy_txt):
    """Prueba la API de órdenes de IOL una vez por día con una estimación (NO opera) y deja api_ok en el resumen."""
    api = {"ok": None, "error": None}
    muestra = ordenes[0] if ordenes else next(({"lado": "venta", "simbolo": s_, "cantidad": 1,
                                                 "precio": (cotiz.get(s_) or {}).get("bid")} for s_ in tenencia
                                                if (cotiz.get(s_) or {}).get("bid")), None)
    estado_api = _estado_api()
    if muestra and (estado_api.get("fecha") != hoy_txt or not estado_api.get("ok")) and usuario:
        try:
            broker = broker or Broker(usuario, clave)
            broker.estimar(muestra["lado"], muestra["simbolo"], max(1, int(muestra["cantidad"])), float(muestra["precio"]), op["plazo"])
            api = {"ok": True, "error": None}
        except Exception as e:  # noqa: BLE001
            api = {"ok": False, "error": str(e)[:300]}
        _guardar_estado_api({"fecha": hoy_txt, **api})
    else:
        api = {"ok": estado_api.get("ok"), "error": estado_api.get("error")}
    resumen["api_ok"], resumen["api_error"] = api["ok"], api["error"]
    return broker

def _estado_api() -> dict:
    p = _guardado("piloto_api.json")
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except ValueError:
        return {}


def _guardar_estado_api(d: dict) -> None:
    p = _guardado("piloto_api.json")
    p.parent.mkdir(exist_ok=True)
    viejo = _estado_api()
    p.write_text(json.dumps({**viejo, **d}, ensure_ascii=False))
