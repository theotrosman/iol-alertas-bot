#!/usr/bin/env python3
"""
Alertas de compra/venta para tu cartera de InvertirOnline (IOL) — versión "entorno real".

Principios:
  1. Precios EJECUTABLES en el momento del mail: comprás a la punta vendedora (ask) y
     vendés a la punta compradora (bid), no al "último precio".
  2. Solo se usan reglas que en el backtest (3 años, ~40 acciones, con comisiones y
     deslizamiento) ganaron plata de forma consistente. El backtest se rehace cada semana:
     si una regla deja de funcionar se apaga sola, y si empieza a funcionar se prende.
  3. Nunca sugiere vender si, vendiendo a la punta compradora, no ganás al menos el mínimo neto.
  4. Cada alerta queda registrada y se sigue su resultado real (datos/alertas.csv).
  5. Los viernes a la tarde te manda un resumen: estado de tu cartera, qué reglas están
     activas y cómo les fue a las alertas anteriores.

Uso:
    .venv/bin/python iol_alertas.py              # corre normal (respeta horario de mercado)
    .venv/bin/python iol_alertas.py --forzar     # corre aunque el mercado esté cerrado
    .venv/bin/python iol_alertas.py --dry-run    # no manda mail, imprime lo que mandaría
    .venv/bin/python iol_alertas.py --resumen    # arma (y manda) el resumen semanal ahora
    .venv/bin/python iol_alertas.py --test-email # manda un mail de prueba (marcado [PRUEBA])
    .venv/bin/python iol_alertas.py --prueba     # cualquier corrida con --prueba marca sus mails como [PRUEBA]
"""
from __future__ import annotations

import logging

import argparse
import csv
import json
import os
import smtplib
import ssl
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from email.mime.text import MIMEText
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from iol_cliente import API, IOL, UA  # noqa: F401  (se re-exportan: otros módulos hacen `A.IOL`)

_log = logging.getLogger(__name__)

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))  # para importar modelo.py, estrategias.py y noticias.py
DATOS = BASE / "datos"
DATOS.mkdir(exist_ok=True)
TZ = ZoneInfo("America/Argentina/Buenos_Aires")


# ---------------------------------------------------------------- utilidades
def cargar_env(path: Path) -> None:
    if not path.exists():
        return
    for linea in path.read_text().splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        k, v = linea.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def env(nombre: str) -> str:
    v = os.environ.get(nombre)
    if not v:
        sys.exit(f"Falta la variable {nombre} en .env")
    return v


def log(msg: str) -> None:
    print(f"[{datetime.now(TZ):%Y-%m-%d %H:%M}] {msg}", flush=True)


def plata(x: float) -> str:
    s = f"{abs(x):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-$" if x < 0 else "$") + s


def pct(x: float) -> str:
    return f"{x:+.1f}%".replace(".", ",")


def costo_lado(cfg: dict) -> float:
    """Costo de UNA operación (compra o venta): (comisión + derechos) * (1 + IVA)."""
    c = cfg["comisiones"]
    return (c["comision_pct"] + c["derechos_mercado_pct"]) / 100 * (1 + c["iva_pct"] / 100)


def ganancia_neta(precio_venta: float, ppc: float, k: float) -> float:
    """% que te queda si vendés a 'precio_venta', descontando comisión de compra y de venta."""
    return ((precio_venta * (1 - k)) / (ppc * (1 + k)) - 1) * 100


# ---------------------------------------------------------------- comisiones reales
def actualizar_comisiones(iol, cfg: dict) -> None:
    """Lee tus operaciones terminadas en IOL y usa la comisión y derechos REALES (mediana de lo cobrado).
    Se recalcula una vez por semana; el resultado queda en datos/comisiones.json."""
    ruta = DATOS / "comisiones.json"
    if not cfg["comisiones"].get("auto_actualizar"):
        return
    datos = json.loads(ruta.read_text()) if ruta.exists() else None
    viejo = datos and (datetime.now() - datetime.fromisoformat(datos["fecha"])).days >= 7
    if datos is None or viejo:
        try:
            desde = (datetime.now() - timedelta(days=365)).date()
            ops = iol.get(f"/api/v2/operaciones?filtro.estado=terminadas&filtro.fechaDesde={desde}"
                          f"&filtro.fechaHasta={datetime.now().date()}") or []
            com, der, iva = [], [], []
            for o in ops[:40]:
                d = iol.get(f"/api/v2/operaciones/{o['numero']}")
                monto = d.get("montoOperacion") or 0
                a = {x["tipo"]: x for x in d.get("aranceles") or []}
                if not monto or "Comisión" not in a or not a["Comisión"]["neto"]:
                    continue  # p. ej. ventas en el día sin comisión: no representan el costo normal
                com.append(a["Comisión"]["neto"] / monto * 100)
                der.append(a.get("Derechos De Mercado", {}).get("neto", 0) / monto * 100)
                tot = a["Comisión"]["neto"] + a.get("Derechos De Mercado", {}).get("neto", 0)
                iva.append(sum(x.get("iva", 0) for x in a.values()) / tot * 100 if tot else 21)
            if com:
                med = lambda xs: sorted(xs)[len(xs) // 2]  # noqa: E731
                datos = {"fecha": datetime.now().isoformat(timespec="minutes"), "operaciones": len(com),
                         "comision_pct": round(med(com), 4), "derechos_mercado_pct": round(med(der), 4),
                         "iva_pct": round(med(iva), 1)}
                ruta.write_text(json.dumps(datos, indent=2))
                log(f"Comisiones reales actualizadas ({len(com)} operaciones): comisión {datos['comision_pct']}% · "
                    f"derechos {datos['derechos_mercado_pct']}% · IVA {datos['iva_pct']}%")
        except Exception as e:  # noqa: BLE001
            log(f"Comisiones: no pude actualizarlas ({e}); uso las de config.json.")
    if datos:
        for k in ("comision_pct", "derechos_mercado_pct", "iva_pct"):
            cfg["comisiones"][k] = datos[k]


# ---------------------------------------------------------------- plata disponible
def plata_disponible(iol) -> dict:
    """Pesos disponibles para operar ya (lo que IOL te deja usar hoy) y el total de la cuenta."""
    try:
        e = iol.get("/api/v2/estadocuenta")
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en iol_alertas.py:180", exc_info=True)
        return {}
    for c in e.get("cuentas", []):
        if c.get("tipo") == "inversion_Argentina_Pesos":
            operar = max((x.get("disponibleOperar") or 0 for x in c.get("saldos") or []), default=c.get("disponible") or 0)
            # efectivo real = saldos de todas las liquidaciones menos lo comprometido (compras que se liquidan después)
            efectivo = sum(float(x.get("saldo") or 0) - float(x.get("comprometido") or 0) for x in c.get("saldos") or [])
            # dólares en la cuenta (de vender AL30D/GD30D o depositados en dólares): se pasan a pesos al MEP en diario.calcular
            dolares = sum(float(x.get("saldo") or 0) - float(x.get("comprometido") or 0)
                          for d in e.get("cuentas", []) if "dolar" in (d.get("tipo") or "").lower()
                          and "argentina" in (d.get("tipo") or "").lower() for x in d.get("saldos") or [])
            dolares_operar = sum(max((float(x.get("disponibleOperar") or 0) for x in d.get("saldos") or []), default=float(d.get("disponible") or 0))
                                 for d in e.get("cuentas", []) if "dolar" in (d.get("tipo") or "").lower()
                                 and "argentina" in (d.get("tipo") or "").lower())
            return {"disponible": max(0.0, float(operar)), "total": float(c.get("total") or 0), "efectivo": efectivo,
                    "dolares": dolares, "dolares_operar": max(0.0, min(dolares_operar, dolares) if dolares > 0 else dolares_operar)}
    return {}


def sugerir_monto(s: dict, caja: dict, cfg: dict, k: float) -> list[str]:
    """Cuánto poner en una compra: lo disponible, sin pasar el máximo por título que configuraste."""
    if not caja:
        return []
    tope_pct = cfg.get("tamano", {}).get("max_pct_por_titulo", 20)
    tope = caja["total"] * tope_pct / 100
    monto = min(caja["disponible"], tope)
    precio = s["precio_ejec"] * (1 + k)
    n = int(monto // precio)
    s["monto_sugerido"] = n * precio if n >= 1 else 0
    if n >= 1:
        return [f"Plata disponible para operar: {plata(caja['disponible'])}. Sugerencia: hasta {plata(monto)} "
                f"({tope_pct}% de tu cuenta como máximo por título) → {n} a {plata(s['precio_ejec'])} "
                f"(≈ {plata(n * precio)} con comisiones)."]
    return [f"Tenés {plata(caja['disponible'])} disponibles para operar: no alcanza para comprar ni 1 "
            f"(cuesta {plata(precio)} con comisiones). Para comprarla tendrías que vender otra posición; "
            "si alguna está en ganancia te lo marco como rotación."]


# ---------------------------------------------------------------- depósitos
def detectar_deposito(iol, caja: dict, cfg: dict, guardar: bool = True) -> float:
    """Devuelve cuánta plata ENTRÓ a la cuenta desde la revisión anterior (0 si nada).
    IOL no informa depósitos por la API, así que se calcula:
        entrada = (efectivo ahora − efectivo antes) − (ventas nuevas − compras nuevas)
    Lo que sobra es un depósito (o un dividendo/renta que te pagaron)."""
    if not caja or "efectivo" not in caja:
        return 0.0
    e = _estado()
    previo = e.get("_caja")
    try:
        desde = (datetime.now() - timedelta(days=10)).date()
        ops = iol.get(f"/api/v2/operaciones?filtro.estado=terminadas&filtro.fechaDesde={desde}"
                      f"&filtro.fechaHasta={datetime.now().date()}") or []
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en iol_alertas.py:233", exc_info=True)
        return 0.0
    k = costo_lado(cfg)
    vistas = set(previo["ops"]) if previo else set()
    flujo = 0.0
    for o in ops:
        if o["numero"] in vistas or not o.get("montoOperado"):
            continue
        monto = float(o["montoOperado"])
        flujo += monto * (1 - k) if o["tipo"].lower().startswith("venta") else -monto * (1 + k)
    entrada = 0.0
    if previo:
        entrada = (caja["efectivo"] - previo["efectivo"]) - flujo
    umbral = max(cfg.get("depositos", {}).get("minimo", 5000), 0.02 * caja.get("total", 0))
    # Ojo: a veces una venta aparece en IOL antes de que la plata se acredite (o se acredita, desaparece y vuelve).
    # Eso se ve como "salió plata" y después "entró la misma plata": NO es un retiro ni un depósito (pasó: anotaba
    # dos depósitos fantasma por la misma venta). Por eso una salida queda pendiente unas horas: si vuelve a entrar lo mismo,
    # se cancelan; si no vuelve, recién ahí se anota como retiro.
    ahora = datetime.now(TZ)
    pend = list((previo or {}).get("pendientes", []))
    if previo and entrada >= umbral:
        par = next((p_ for p_ in pend if abs(entrada + p_["monto"]) <= max(50.0, 0.02 * abs(p_["monto"]))), None)
        if par:
            pend.remove(par)
            log(f"Entraron {plata(entrada)} que habían salido antes: era plata acreditándose, no un depósito")
            entrada = 0.0
    elif previo and entrada <= -umbral:
        pend.append({"monto": round(entrada, 2), "fecha": ahora.isoformat(timespec="minutes")})
        log(f"Salieron {plata(-entrada)} sin vender nada: si en unas horas no vuelven, lo anoto como retiro")
    confirmados = [p_ for p_ in pend if ahora - datetime.fromisoformat(p_["fecha"]) >= timedelta(hours=3)]
    if guardar:
        for p_ in confirmados:
            # retiro confirmado: se anota en negativo para que, si después la volvés a meter, no cuente como plata
            # nueva (metés 10.000, sacás 10.000, metés 10.000 = pusiste 10.000)
            log(f"Retiro: salieron {plata(-p_['monto'])} de la cuenta")
            registrar_deposito(p_["monto"], p_["fecha"])
        e["_caja"] = {"efectivo": caja["efectivo"], "ops": sorted(vistas | {o["numero"] for o in ops})[-300:],
                      "fecha": ahora.isoformat(timespec="minutes"),
                      "pendientes": [p_ for p_ in pend if p_ not in confirmados]}
        _guardar_estado(e)
    return entrada if entrada >= umbral else 0.0


def registrar_deposito(monto: float, fecha: str | None = None) -> None:
    """Anota plata que entró (positivo) o que retiraste (negativo) en registro/depositos.csv."""
    p = BASE / "registro" / "depositos.csv"
    nuevo = not p.exists()
    with p.open("a", newline="") as f_:
        w_ = csv.writer(f_)
        if nuevo:
            w_.writerow(["fecha", "monto"])
        w_.writerow([fecha or datetime.now(TZ).isoformat(timespec="minutes"), round(monto, 2)])


def piloto_al_mando(cfg: dict) -> bool:
    """¿El piloto automático opera con tu plata (modo real y sin pausa)? Entonces él te cuenta lo que hace y las
    recomendaciones se callan, para no recibir lo mismo dos veces (o "comprá X" de algo que el piloto ya compró)."""
    if es_prueba():
        return False
    try:
        import piloto as P
        c, _, ok = P.leer_control(os.environ.get("BOT_URL") or cfg.get("bot_url"), os.environ.get("DIARIO_CLAVE"),
                                  P.opciones(cfg)["modo_por_defecto"])
        return bool(ok and c["modo"] == "real" and not c.get("pausado"))
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en iol_alertas.py:297", exc_info=True)
        return False


MSJ_PILOTO_DEPOSITO = ("El piloto automático la invierte solo en la próxima señal de compra (CEDEARs, diversificando) "
                       "y te avisa cada orden. Si querés decidir vos, mandale /pausar al bot.")


def premercado(cfg: dict, dry: bool = False) -> None:
    """De 8 a 10 (lunes a viernes), antes de que abra BYMA: si entró plata te avisa enseguida, y la deja anotada
    para que la primera revisión con el mercado abierto te mande qué comprar con precios reales."""
    if not cfg.get("depositos", {}).get("activo", True):
        return
    iol = IOL(env("IOL_USER"), env("IOL_PASS"))
    caja = plata_disponible(iol)
    if not caja:
        return
    guardar = not (dry or es_prueba())
    entro = detectar_deposito(iol, caja, cfg, guardar=guardar)
    if not entro:
        log("Antes de la apertura: no entró plata.")
        return
    log(f"Antes de la apertura: entraron {plata(entro)}")
    if guardar:
        registrar_deposito(entro)
        e = _estado()
        e["_deposito_pendiente"] = float(e.get("_deposito_pendiente") or 0) + entro
        _guardar_estado(e)
    mandar_mail(f"💰 Entraron {plata(entro)} a tu cuenta",
                f"Detecté que entraron {plata(entro)} a tu cuenta de IOL. Disponible para operar: {plata(caja['disponible'])}.\n\n"
                "(Si no fue un depósito, puede ser un dividendo o renta que te pagaron.)\n\n"
                + (MSJ_PILOTO_DEPOSITO if piloto_al_mando(cfg) else
                   "Apenas abra el mercado te mando qué tiene respaldo para comprar con esa plata, con precios reales."))


def lineas_recientes(est: dict, cotiz: dict, disponible: float, tope: float, k: float, n: int = 5) -> list[str]:
    """Señales probadas de los últimos 10 días (vigentes primero), con precio y cuántas te entran, + 'Mi lectura'."""
    filas = []
    for sim, v in (est or {}).items():
        ss = v.get("senales_compra_ultimos_10_dias") or []
        if not ss:
            continue
        ult = min(ss, key=lambda x: x["ruedas_desde_la_senal"])
        filas.append((not any(x.get("vigente_para_comprar") for x in ss), ult["ruedas_desde_la_senal"], -len(ss), sim, ult))
    filas.sort()
    L, vig_entra = [], None
    usadas = 0
    for no_vig, ruedas, _, sim, ult in filas:
        if usadas >= n:
            break
        q = cotiz.get(sim) or {}
        precio = q.get("ask") or q.get("ultimo")
        if no_vig:
            continue  # solo señales del día: entrar días después no tiene respaldo
        if precio and ult.get("precio_senal") and float(precio) > ult["precio_senal"] * 1.03:
            continue  # ya subió más de 3% desde la señal: entrar ahora es comprar caro
        usadas += 1
        linea = (f"• {sim}: señal el {ult['fecha'][8:10]}/{ult['fecha'][5:7]} "
                 + ("y sigue vigente" if not no_vig else f"(ya pasó, hace {ruedas} ruedas)")
                 + f". {ult['regla']}. {ult['historial'][0].upper() + ult['historial'][1:]}.")
        if precio:
            c1 = float(precio) * (1 + k)
            cant = int(min(disponible, tope) // c1)
            linea += f" A {plata0(float(precio))}: " + (f"te entran {cant} ({plata0(cant * c1)} con comisión)." if cant else "no te entra ni una.")
            if not no_vig and cant and not vig_entra:
                vig_entra = (sim, cant, cant * c1)
        L.append(linea)
    if not L:
        return []
    L = ["Señales de hoy, según las reglas probadas:", ""] + L + [""]
    if vig_entra:
        L.append(f"Mi lectura: si querés entrar, {vig_entra[0]} es la que tiene señal vigente: hasta {vig_entra[1]} "
                 f"({plata0(vig_entra[2])}). Lo que sobre, a caución hasta la próxima señal.")
    else:
        L.append("Mi lectura: esperá con la plata en caución. Ninguna señal vigente te entra ahora, y entrar sin señal no tiene ventaja probada.")
    return L


def armar_mail_deposito(monto: float, caja: dict, compras: list[dict], cfg: dict, k: float, ref,
                        recientes: list[str] | None = None, venta: str | None = None) -> tuple[str, str]:
    """Qué comprar con plata nueva: un depósito, o lo que cobraste por una venta (venta = 'GCLA', 'GCLA y YPFD')."""
    ahora = datetime.now(TZ)
    tope = caja["total"] * cfg.get("tamano", {}).get("max_pct_por_titulo", 20) / 100
    # la venta puede tardar en acreditarse: se cuenta lo que cobraste aunque todavía no figure disponible
    disponible = max(caja["disponible"], monto) if venta else caja["disponible"]
    if venta:
        L = [f"Vendiste {venta} y cobraste {plata(monto)}, ya con comisiones (revisión de las {ahora:%H:%M}).",
             f"Plata para operar: {plata(disponible)}" + ("" if caja["disponible"] >= monto else
                                                           " (parte se acredita según el plazo de la venta)") + ".", ""]
    else:
        L = [f"Hola! Detecté que entraron {plata(monto)} a tu cuenta de IOL (revisión de las {ahora:%H:%M}).",
             f"Plata disponible para operar ahora: {plata(disponible)}.",
             "(Si no fue un depósito, puede ser un dividendo o renta que te pagaron.)", ""]
    alcanzables = [c for c in compras if c["precio_ejec"] * (1 + k) <= min(disponible, tope) or
                   c["precio_ejec"] * (1 + k) <= disponible]
    elegidas = []
    for c in alcanzables:  # ya vienen ordenadas por fuerza; una por título
        if c["simbolo"] not in {x["simbolo"] for x in elegidas}:
            elegidas.append(c)
        if len(elegidas) == cfg.get("depositos", {}).get("cuantas", 3):
            break
    if elegidas:
        L.append("🟢 Con esa plata, estas son las compras que HOY tienen respaldo en los datos:")
        L.append("")
        # reparto: primero 1 de cada una, después se van sumando de a 1 (por turnos) sin pasar el tope por título
        cant = {c["simbolo"]: 0 for c in elegidas}
        restante = disponible
        sumo = True
        while sumo:
            sumo = False
            for c in elegidas:
                precio = c["precio_ejec"] * (1 + k)
                if precio <= restante and (cant[c["simbolo"]] + 1) * precio <= tope:
                    cant[c["simbolo"]] += 1
                    restante -= precio
                    sumo = True
        for c in elegidas:
            precio = c["precio_ejec"] * (1 + k)
            n = cant[c["simbolo"]]
            if n == 0:
                continue
            tag = " (CEDEAR)" if c["grupo"] == "cedears" else ""
            L.append(f"• {c['simbolo']}{tag}: {n} a {plata(c['precio_ejec'])} ≈ {plata(n * precio)} con comisiones")
            L.append(f"   {c['porque'][0]}")
            L.append(f"   {c['porque'][1]}")
            if c.get("horizonte"):
                L.append(f"   Pensada para mantener unas {c['horizonte']} ruedas.")
            L.append("")
        L.append(f"Repartido así usarías {plata(disponible - restante)} y te quedarían {plata(restante)}.")
        L.append(f"Ninguna pasa del {cfg.get('tamano', {}).get('max_pct_por_titulo', 20)}% de tu cuenta, "
                 "para no depender de una sola (cada señal pierde más o menos 1 de cada 3 veces).")
    else:
        L.append("Hoy no hay ninguna compra con respaldo en los datos que entre en tu monto.")
        if recientes:
            L += [""] + recientes + [""]
        if ref and ref.caucion_hoy:
            g30 = ref.caucion_por_dias(30)
            L.append(f"Mientras tanto, una opción es dejarla en caución: hoy paga {str(ref.caucion_hoy).replace('.', ',')}% TNA "
                     f"(≈ {pct(g30)} en 30 días, {plata(disponible * g30 / 100)} sobre lo disponible).")
        L.append("Apenas aparezca una compra con respaldo te aviso, con cuánto poner según lo que tengas disponible.")
    L += ["", "Es un aviso automático basado en datos históricos, no una recomendación. Revisá antes de operar."]
    if venta:
        return f"💰 Vendiste {venta}: qué hacer con los {plata0(monto)}", "\n".join(L)
    return f"🟢 [COMPRA] Entraron {plata(monto)} a tu cuenta: qué podrías comprar", "\n".join(L)


# ---------------------------------------------------------------- fecha de compra de cada tenencia
def fechas_compra(iol, tenencia: dict) -> dict:
    """Fecha 'promedio' de compra de lo que tenés hoy (método FIFO sobre tus operaciones reales).
    Sirve para comparar tu resultado contra el dólar, la caución y la inflación del mismo período."""
    out = {}
    try:
        desde = (datetime.now() - timedelta(days=3 * 365)).date()
        ops = iol.get(f"/api/v2/operaciones?filtro.estado=terminadas&filtro.fechaDesde={desde}"
                      f"&filtro.fechaHasta={datetime.now().date()}") or []
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en iol_alertas.py:453", exc_info=True)
        return out
    for sim, pos in tenencia.items():
        movs = sorted((o for o in ops if o["simbolo"] == sim and o.get("cantidadOperada")),
                      key=lambda o: o["fechaOperada"])
        lotes = []  # [cantidad, fecha]
        for o in movs:
            q = float(o["cantidadOperada"])
            f = date.fromisoformat(o["fechaOperada"][:10])
            if o["tipo"].lower().startswith("compra"):
                lotes.append([q, f])
            else:
                while q > 0 and lotes:
                    usa = min(q, lotes[0][0])
                    lotes[0][0] -= usa
                    q -= usa
                    if lotes[0][0] <= 1e-9:
                        lotes.pop(0)
        tot = sum(l[0] for l in lotes)
        if tot:
            base = min(l[1] for l in lotes)
            prom = sum(l[0] * (l[1] - base).days for l in lotes) / tot
            out[sim] = base + timedelta(days=round(prom))
    return out


# ---------------------------------------------------------------- profundidad del libro
def precio_para(cantidad: float, libro: list[tuple[float, float]]) -> tuple[float | None, float]:
    """Precio PROMEDIO que conseguirías para 'cantidad' recorriendo el libro (las 5 mejores puntas que muestra IOL).
    Devuelve (precio_promedio, cantidad_cubierta)."""
    falta, plata_ = cantidad, 0.0
    for precio, disp in libro:
        usa = min(falta, disp)
        plata_ += usa * precio
        falta -= usa
        if falta <= 1e-9:
            break
    cubierta = cantidad - max(falta, 0)
    return (plata_ / cubierta if cubierta else None), cubierta


def texto_profundidad(q: dict, cantidad: float, lado: str = "venta") -> str | None:
    """Una línea simple: ¿alcanza la mejor punta para toda tu cantidad?"""
    libro = q.get("libro_compra" if lado == "venta" else "libro_venta") or []
    if not libro or not cantidad:
        return None
    mejor_p, mejor_q = libro[0]
    if mejor_q >= cantidad:
        return (f"A {plata(mejor_p)} hay compradores por {plata(mejor_p * mejor_q)}: alcanza para vender todo de una vez."
                if lado == "venta" else f"A {plata(mejor_p)} hay a la venta por {plata(mejor_p * mejor_q)}: alcanza.")
    prom, cub = precio_para(cantidad, libro)
    if lado == "venta":
        base = (f"A {plata(mejor_p)} solo compran por {plata(mejor_p * mejor_q)}; vendiendo todo de una vez "
                f"cobrarías en promedio {plata(prom)} por acción")
    else:
        base = f"A {plata(mejor_p)} solo hay {mejor_q:.0f}; comprando {cantidad:.0f} de una vez pagarías en promedio {plata(prom)}"
    if cub < cantidad:
        base += f" (y en las 5 mejores puntas solo hay para {cub:.0f})"
    return base + ". Con una orden a precio límite evitás que se ejecute más barato."


# ---------------------------------------------------------------- datos de precios
# ETFs apalancados o inversos: pierden valor con el tiempo, no sirven para mantener semanas
NO_SEGUIR = {"TQQQ", "SQQQ", "SPXL", "SPXS", "SOXL", "SOXS", "SH", "PSQ", "SDS", "QID", "UVXY", "VXX", "TNA", "TZA",
             "UPRO", "LABU", "LABD", "FAS", "FAZ", "NUGT", "DUST", "TECL", "TSLL", "NVDL", "CONL", "MSTU"}


def cedears_liquidos(iol, cfg: dict) -> list[str]:
    """Los CEDEARs que más se operan en BYMA (incluye los de nicho con volumen real), además de los de config.
    Se recalcula una vez por semana. Así el sistema mira más que las 50 grandes de siempre."""
    ca = cfg.get("cedears_auto", {"activo": True, "cuantos": 100})
    if not ca.get("activo", True):
        return []
    p = DATOS / "cedears_liquidos.json"
    try:
        c = json.loads(p.read_text()) if p.exists() else {}
        if c.get("fecha") and (datetime.now().date() - datetime.fromisoformat(c["fecha"]).date()).days < 7:
            return c["simbolos"]
        t = iol.get("/api/v2/Cotizaciones/cedears/argentina/Todos") or {}
        t = t.get("titulos", t) if isinstance(t, dict) else t
        orden = sorted((x for x in t if x.get("simbolo") and x["simbolo"].isalnum() and x["simbolo"] not in NO_SEGUIR),
                       key=lambda x: -(x.get("volumen") or 0) * (x.get("ultimoPrecio") or 0))
        sims = [x["simbolo"] for x in orden[:ca.get("cuantos", 100)]]
        if sims:
            DATOS.mkdir(exist_ok=True)
            p.write_text(json.dumps({"fecha": str(datetime.now().date()), "simbolos": sims}))
            log(f"CEDEARs con volumen: sigo {len(sims)} (además de los de config).")
        return sims
    except Exception as e:  # noqa: BLE001
        log(f"CEDEARs con volumen: no pude actualizarlos ({e})")
        return (json.loads(p.read_text()).get("simbolos", []) if p.exists() else [])


def panel_completo(iol, cfg: dict, extra: list[str], extra_cedears: list[str] = ()):
    """Historia diaria (caché) de acciones + CEDEARs, con la columna 'grupo'."""
    import modelo as M
    cedears = set(cfg.get("cedears", [])) | set(extra_cedears) | set(cedears_liquidos(iol, cfg))
    acciones = set(cfg["modelo"].get("universo") or M.UNIVERSO_DEFAULT)
    panel = M.bajar_historia(iol, sorted(acciones | cedears | set(extra)))
    panel["grupo"] = np.where(panel.simbolo.isin(cedears), "cedears", "acciones")
    return panel

def historia_con_hoy(panel, sim: str, q: dict | None):
    """Velas diarias hasta ayer (caché) + la vela de HOY armada con la cotización en vivo."""
    import pandas as pd
    g = panel[panel.simbolo == sim].set_index("fecha").sort_index()[["o", "h", "l", "c", "v"]].astype(float)
    hoy = pd.Timestamp(datetime.now(TZ).date())
    if q and q.get("ultimo") and q.get("hora") and q["hora"].date() == hoy.date() and q["operaciones"]:
        g = g[g.index < hoy]
        g.loc[hoy] = [q["apertura"] or q["ultimo"], q["maximo"] or q["ultimo"], q["minimo"] or q["ultimo"],
                      q["ultimo"], q["volumen"]]
    return g


# ---------------------------------------------------------------- backtest (reglas habilitadas)
def backtest_vigente(cfg: dict, panel) -> dict:
    import estrategias as E
    bt = E.cargar_backtest()
    p = DATOS / "backtest.json"
    edad = (datetime.now().timestamp() - p.stat().st_mtime) / 86400 if p.exists() else 999
    if bt is None or edad >= cfg["realismo"]["rebacktest_cada_dias"]:
        log("Backtest: recalculando qué reglas funcionan…")
        p.write_text(json.dumps(E.backtest(panel, cfg), indent=1, default=str))
        bt = E.cargar_backtest()
    return bt


NOMBRE_GRUPO = {"acciones": "acciones argentinas", "cedears": "CEDEARs"}


def reglas_activas(bt: dict, lado: str, grupo: str) -> dict:
    """{regla: horizonte} de las reglas que pasaron el backtest (selección + prueba ciega) en ese grupo,
    menos las que se apagaron porque con plata real no funcionaron."""
    R = bt["grupos"].get(grupo)
    off = reglas_apagadas()
    return {k: v["mejor"] for k, v in R[lado].items() if v.get("mejor") and k not in off} if R else {}


def reglas_relajadas(bt: dict, grupo: str, rc: dict) -> dict:
    """{regla: horizonte} de compra que NO pasaron el backtest estricto pero ganaron en las dos mitades del pasado (neto de
    comisiones y mejor que comprar cualquier día), sin la exigencia de significancia estadística. Solo las usa el piloto
    en los grupos que elegiste (piloto.reglas_relajadas_grupos): son menos confiables que las probadas."""
    import estrategias as E
    R = (bt.get("grupos") or {}).get(grupo)
    if not R:
        return {}
    off, out = reglas_apagadas(), {}
    for k, porh in R["compra"].items():
        if k not in E.REGLAS_COMPRA or porh.get("mejor") or k in off:
            continue
        buenos = [(min(x["sel"]["media"], x["ciega"]["media"]), h) for h, x in porh.items() if h != "mejor"
                  and x["sel"]["n"] >= rc.get("min_operaciones", 30) and x["ciega"]["n"] >= rc.get("min_operaciones_ciega", 15)
                  and x["sel"]["media"] > 0 and x["ciega"]["media"] > 0 and x["exceso_sel"] > 0 and x["exceso_ciega"] > 0]
        if buenos:
            out[k] = max(buenos)[1]
    return out


def evidencia(bt: dict, lado: str, regla: str, grupo: str, h: int | None = None) -> str:
    R = bt["grupos"][grupo]
    h = h or R[lado][regla]["mejor"]
    s, c = R[lado][regla][h]["sel"], R[lado][regla][h]["ciega"]
    corte = datetime.fromisoformat(bt["corte_seleccion"])
    if lado == "compra":
        return (f"Probada con {R['acciones']} {NOMBRE_GRUPO[grupo]}: entre {R['periodo'][0][:7]} y {corte:%Y-%m} apareció "
                f"{s['n']} veces y, comprando y manteniendo {h} ruedas, ganó en el {s['gana'] * 100:.0f}% de los casos "
                f"con un promedio de {pct(s['media'] * 100)} neto. En la prueba ciega (datos que no se usaron para elegirla) "
                f"apareció {c['n']} veces: ganó en el {c['gana'] * 100:.0f}%, promedio {pct(c['media'] * 100)} neto. "
                f"Las dos veces le ganó a comprar en cualquier día.")
    return (f"Probada con {R['acciones']} {NOMBRE_GRUPO[grupo]}: después de esta señal, en las {h} ruedas siguientes "
            f"a esos títulos les fue en promedio {pct(abs(R[lado][regla][h]['exceso_sel']) * 100)[1:]} peor que al resto "
            f"de su grupo, y en la prueba ciega {pct(abs(R[lado][regla][h]['exceso_ciega']) * 100)[1:]} peor.")


# ---------------------------------------------------------------- balances
_CAL_BALANCES = None
_DESCARTES: dict[str, list[str]] = {}  # por qué no hubo señal de compra (para el log)


def _descartar(motivo: str, sim: str) -> None:
    _DESCARTES.setdefault(motivo, []).append(sim)


def balance_proximo(sim: str, cfg: dict) -> dict | None:
    """Si el título presenta resultados dentro de los próximos días (config balances.dias_aviso)."""
    global _CAL_BALANCES
    try:
        import balances as B
        if _CAL_BALANCES is None:
            _CAL_BALANCES = B.proximos()
        info = B.fecha_de(sim, _CAL_BALANCES, set(cfg.get("cedears", [])))
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en iol_alertas.py:619", exc_info=True)
        return None
    if not info:
        return None
    dias = (datetime.fromisoformat(info["fecha"]).date() - datetime.now(TZ).date()).days
    return info if 0 <= dias <= cfg.get("balances", {}).get("dias_aviso", 7) else None


# ---------------------------------------------------------------- señales
def evaluar_titulo(sim: str, d, q: dict | None, pos: dict | None, bt: dict, cfg: dict,
                   ref=None, fecha_compra=None) -> list[dict]:
    """d: indicadores con la vela de hoy. Devuelve señales con precios ejecutables."""
    import estrategias as E
    r = cfg["realismo"]
    k = costo_lado(cfg)
    ventana = r["dias_validez_senal"]
    grupo = d.grupo.iloc[-1]
    out = []

    # ---------- COMPRA: solo reglas validadas, disparadas hace poco y sin haber subido de más
    activas_c = {kk: h for kk, h in reglas_activas(bt, "compra", grupo).items() if kk in E.REGLAS_COMPRA}
    relajadas = reglas_relajadas(bt, grupo, r) if grupo in (cfg.get("piloto") or {}).get("reglas_relajadas_grupos", []) else {}
    relajadas = {kk: h for kk, h in relajadas.items() if kk not in activas_c}
    activas_c = {**activas_c, **relajadas}
    if activas_c and not (q and q.get("ask")):
        _descartar("sin punta de venta", sim)
    elif activas_c and d.monto20.iloc[-1] < r["monto_minimo_diario"]:
        _descartar("poco volumen", sim)
    if activas_c and q and q.get("ask") and d.monto20.iloc[-1] >= r["monto_minimo_diario"]:
        disp = E.disparos(d, {kk: E.REGLAS_COMPRA[kk] for kk in activas_c})
        for regla in disp.columns:
            hits = disp[regla].tail(ventana)
            if not hits.any():
                continue
            _descartar(f"disparó {regla}", sim)
            precio_senal = float(d.c.loc[hits[hits].index[-1]])
            if (q["ask"] / precio_senal - 1) * 100 > r["max_desvio_desde_senal_pct"]:
                _descartar("ya subió desde la señal", sim)
                continue  # ya subió desde la señal: llegaste tarde
            if q["spread"] is not None and q["spread"] > r["spread_maximo_pct"]:
                _descartar("spread alto", sim)
                continue  # spread demasiado grande: entrar y salir cuesta de más
            info = E.REGLAS_COMPRA[regla]
            porh = bt["grupos"][grupo]["compra"][regla]
            # de los plazos que pasaron el backtest, el que más le gana a la caución
            # (fuerza = lo peor entre selección y prueba ciega: conservador)
            opciones = []
            relaj = regla in relajadas
            for h in (x for x in porh if x != "mejor" and (str(x) == str(relajadas[regla]) if relaj else porh[x]["ok"])):
                fz = min(porh[h]["sel"]["media"], porh[h]["ciega"]["media"]) * 100
                dc = round(h * 365 / 252)
                cu = ref.caucion_por_dias(dc) if ref else 0.0
                opciones.append((fz - cu, h, fz, dc, cu))
            if not opciones or max(opciones)[0] <= 0:
                _descartar("no le gana a la caución", sim)
                continue  # no le gana a dejar la plata en caución
            _, h, fuerza, dias_corridos, cau = max(opciones)
            s_bt = porh[h]
            gana = min(s_bt["sel"]["gana"], s_bt["ciega"]["gana"])
            extra = [f"Comparado con dejar la plata en caución {dias_corridos} días (TNA {ref.caucion_hoy or 0:.1f}% → "
                     f"{pct(cau)}), esta señal rindió en promedio {pct(fuerza - cau)} más.".replace(".", ",", 1)] if ref else []
            if ref and ref.inflacion_mensual_reciente() is not None:
                infl = ((1 + ref.inflacion_mensual_reciente() / 100) ** (dias_corridos / 30) - 1) * 100
                extra.append(f"Con la inflación al ritmo del último dato del INDEC ({str(ref.inflacion_mensual_reciente()).replace('.', ',')}% mensual), "
                             f"en ese plazo serían {pct(infl)}: en términos reales, el promedio histórico da {pct((1 + fuerza / 100) / (1 + infl / 100) * 100 - 100)}.")
            out.append({"tipo": "COMPRA", "regla": regla, "fuerza": fuerza,
                        "precio_ejec": q["ask"], "horizonte": int(h),
                        "rebote": bool(info.get("rebote")),
                        **({"relajada": True} if relaj else {}),
                        "porque": [f"{info['nombre']}: {info['explica']}.", evidencia(bt, "compra", regla, grupo, h)] + extra,
                        "riesgo": ("Regla menos probada: ganó en las dos mitades del pasado pero sin seguridad estadística. "
                                   if relaj else "") + "Que haya funcionado en el pasado no garantiza que funcione esta vez: "
                                  f"ganó en alrededor del {gana * 100:.0f}% de los casos, también perdió muchas veces."})

    # ---------- COMPRA con noticias (solo si el backtest las activó)
    activas_n = {kk: h for kk, h in reglas_activas(bt, "compra", grupo).items() if kk in E.REGLAS_NOTICIAS}
    if activas_n and q and q.get("ask") and d.monto20.iloc[-1] >= r["monto_minimo_diario"]:
        base = E.disparos(d, {kk: E.REGLAS_COMPRA[kk] for kk in E.BASE_REBOTE})
        if base.tail(ventana).any(axis=None) and not (q["spread"] or 0) > r["spread_maximo_pct"]:
            import noticias as N
            nv = N.buscar(sim, "", 2, idioma="en" if grupo == "cedears" else "es", usar_ia=False)
            for regla, h in activas_n.items():
                info = E.REGLAS_NOTICIAS[regla]
                if not info["cond"](nv["puntaje"]):
                    continue
                s_bt = bt["grupos"][grupo]["compra"][regla][h]
                fuerza = min(s_bt["sel"]["media"], s_bt["ciega"]["media"]) * 100
                out.append({"tipo": "COMPRA", "regla": regla, "fuerza": fuerza, "precio_ejec": q["ask"], "horizonte": h,
                            "rebote": True, "porque": [f"{info['nombre']}: {info['explica']}.",
                                                      evidencia(bt, "compra", regla, grupo, h)],
                            "riesgo": "Que haya funcionado en el pasado no garantiza que funcione esta vez."})

    # ---------- VENTA: solo si la tenés y, vendiendo a la punta compradora, ganás el mínimo neto
    if pos and q and q.get("bid"):
        ppc = float(pos["ppc"])
        cant = float(pos.get("cantidad") or 0)
        neta = ganancia_neta(q["bid"], ppc, k)
        neta_plata = cant * (q["bid"] * (1 - k) - ppc * (1 + k))
        resultado = (f"Compraste a {plata(ppc)}. Vendiendo ahora a la punta compradora ({plata(q['bid'])}), "
                     f"ya restadas las comisiones, ganás {pct(neta)} ({plata(neta_plata)} en total).")
        comparacion = []
        if ref and fecha_compra:
            import referencias as RF
            comparacion = RF.texto_comparacion(ref.comparar(neta, fecha_compra))
        if neta >= cfg["filtros"]["venta_ganancia_neta_min_pct"]:
            activas_v = {kk: h for kk, h in reglas_activas(bt, "venta", grupo).items() if kk in E.REGLAS_VENTA}
            if activas_v:
                disp = E.disparos(d, {kk: E.REGLAS_VENTA[kk] for kk in activas_v})
                for regla in disp.columns:
                    if not disp[regla].tail(ventana).any():
                        continue
                    info = E.REGLAS_VENTA[regla]
                    out.append({"tipo": "VENTA", "regla": regla, "fuerza": neta, "precio_ejec": q["bid"],
                                "horizonte": None, "porque": [
                                    f"{info['nombre']}: {info['explica']}.", evidencia(bt, "venta", regla, grupo), resultado],
                                "riesgo": "Podría seguir subiendo; podés vender solo una parte."})
            tp = cfg.get("objetivos_por_accion", {}).get(sim, cfg["reglas"]["resultado_posicion"]["take_profit_pct"])
            if neta >= tp:
                out.append({"tipo": "VENTA", "regla": "take_profit", "fuerza": neta, "precio_ejec": q["bid"],
                            "horizonte": None, "porque": [
                                resultado, f"Llegaste a tu objetivo de ganancia para {sim} ({tp}%). Vender asegura esa ganancia."],
                            "riesgo": "Si sigue subiendo, ganarías menos de lo que podrías. Podés vender solo una parte."})

    bal = balance_proximo(sim, cfg) if out else None
    for s in out:
        if s["tipo"] == "VENTA" and pos and q and q.get("bid"):
            ppc_, cant_ = float(pos["ppc"]), float(pos.get("cantidad") or 0)
            s.update(neta=ganancia_neta(q["bid"], ppc_, k), ganancia_plata=cant_ * (q["bid"] * (1 - k) - ppc_ * (1 + k)),
                     plata_puesta=cant_ * ppc_ * (1 + k), cobrarias=cant_ * q["bid"] * (1 - k))
        if s["tipo"] == "VENTA" and pos and q:
            t_ = texto_profundidad(q, float(pos.get("cantidad") or 0), "venta")
            if t_:
                s["porque"].append(t_)
        if bal:
            import balances as B
            s["riesgo_balance"] = B.texto(sim, bal)
            s["balance"] = bal
        if s["tipo"] == "VENTA" and pos and q and q.get("bid"):
            s["comparacion"] = comparacion
        s.update(simbolo=sim, ultimo=q.get("ultimo"), bid=q.get("bid"), ask=q.get("ask"),
                 spread=q.get("spread"), hora=q.get("hora"), tenes=bool(pos), grupo=grupo)
    return out


def explicar_con_ia(senales: list[dict]) -> None:
    """Desactivado para ahorrar el cupo gratis de IA: los avisos usan el motivo de la regla, que ya es claro."""
    return


def _explicar_con_ia_desactivado(senales: list[dict]) -> None:
    """(Versión con IA, por si algún día hay más cupo.)"""
    try:
        import noticias as N
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en iol_alertas.py:758", exc_info=True)
        return
    hechos = {}
    for s in senales:
        hechos.setdefault(s["simbolo"], []).append(s)
    for sim, grupo in hechos.items():
        s0 = grupo[0]
        datos = {"accion": sim, "tipo_de_aviso": s0["tipo"], "motivos": [x for g in grupo for x in g["porque"][:2]],
                 "noticias": s0.get("noticias", [])[:3], "precio_te_pagan": s0.get("bid"), "precio_te_venden": s0.get("ask"),
                 "ganancia_neta_si_vendes_pct": s0.get("neta"), "mantener_ruedas": s0.get("horizonte")}
        t = N.explicar_alerta(datos)
        if t:
            for x in grupo:
                x["ia_resumen"] = t


def contexto_noticias(s: dict, cfg: dict, desc: str = "") -> None:
    """Agrega titulares recientes como CONTEXTO (no deciden nada: no están validadas)."""
    if not cfg["noticias"]["activas"]:
        return
    try:
        import noticias as N
        idioma = "en" if s.get("grupo") == "cedears" else "es"
        nv = N.buscar(s["simbolo"], desc, cfg["noticias"]["dias"],
                      alias=cfg["noticias"].get("alias", {}).get(s["simbolo"]), idioma=idioma, usar_ia=False)
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en iol_alertas.py:783", exc_info=True)
        return
    if not nv["n"]:
        s["noticias"] = ["No encontré titulares recientes sobre esta empresa."]
        return
    s["noticias"] = [f"Tono de los últimos {cfg['noticias']['dias']} días: {N.etiqueta(nv['puntaje'])} "
                     f"({nv['n']} {'titular' if nv['n'] == 1 else 'titulares'})."]
    if nv.get("periodo"):
        s["noticias"][0] = (f"Tono de las noticias {nv['periodo']}: {N.etiqueta(nv['puntaje'])} "
                            f"({nv['n']} {'titular' if nv['n'] == 1 else 'titulares'}).")
    if nv.get("resumen_ia"):
        s["noticias"].insert(0, f"En pocas palabras: {nv['resumen_ia']}")
    s["noticias"] += [f"“{t['titulo']}” ({t['fuente']})" for t in nv["titulares"][:2]]
    compra = s["tipo"] == "COMPRA"
    if (compra and nv["puntaje"] <= -0.35) or (not compra and nv["puntaje"] >= 0.35):
        s["riesgo_noticias"] = ("Hay noticias negativas: revisalas antes de comprar."
                                if compra else "Hay noticias positivas: podría seguir subiendo.")


# ---------------------------------------------------------------- registro y seguimiento
REGISTRO = BASE / "registro" / "alertas.csv"  # se guarda en el repo: no se pierde nunca
REGISTRO.parent.mkdir(exist_ok=True)
CAMPOS = ["fecha", "simbolo", "tipo", "regla", "precio_ejec", "horizonte", "esperado_pct", "disponible"]
AVISOS_VENTA = BASE / "registro" / "avisos_venta.csv"  # avisos de precio (no son señales): para saber si después vendiste


def _agregar_filas(p: Path, filas: list[dict]) -> None:
    """Agrega filas a un CSV; si el archivo es de antes y le falta alguna columna, lo reescribe con todas."""
    viejas = list(csv.DictReader(p.open())) if p.exists() else []
    if viejas and set(CAMPOS) - set(viejas[0].keys()):
        with p.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=CAMPOS, extrasaction="ignore")
            w.writeheader()
            w.writerows(viejas)
    nuevo = not p.exists()
    with p.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CAMPOS, extrasaction="ignore")
        if nuevo:
            w.writeheader()
        w.writerows(filas)


def registrar(senales: list[dict], disponible: float | None = None) -> None:
    """Anota las alertas mandadas, con la plata que tenías para operar (para saber si te alcanzaba)."""
    _agregar_filas(REGISTRO, [{"fecha": datetime.now(TZ).isoformat(timespec="minutes"), "simbolo": s["simbolo"],
                               "tipo": s["tipo"], "regla": s["regla"], "precio_ejec": s["precio_ejec"],
                               "horizonte": s.get("horizonte") or "",
                               "esperado_pct": round(s["fuerza"], 2) if s["tipo"] == "COMPRA" else "",
                               "disponible": round(disponible, 2) if disponible is not None else ""} for s in senales])


def registrar_aviso_venta(sim: str, precio: float, regla: str) -> None:
    """Avisos de precio que sugieren vender: no son señales (no van a alertas.csv), pero sirven para saber si vendiste."""
    _agregar_filas(AVISOS_VENTA, [{"fecha": datetime.now(TZ).isoformat(timespec="minutes"), "simbolo": sim,
                                   "tipo": "VENTA", "regla": regla, "precio_ejec": round(precio, 2)}])


def seguimiento(iol, cfg: dict, cotiz: dict | None = None) -> list[str]:
    """Cómo les fue a las alertas anteriores, con precios ejecutables de ahora."""
    if not REGISTRO.exists():
        return []
    filas = list(csv.DictReader(REGISTRO.open()))
    k = costo_lado(cfg)
    cotiz = dict(cotiz or {})
    compras, ventas = [], []
    for f in filas:
        sim = f["simbolo"]
        if sim not in cotiz:
            cotiz[sim] = iol.cotizacion(sim)
        q = cotiz[sim]
        if not q:
            continue
        p0 = float(f["precio_ejec"])
        if f["tipo"] == "COMPRA" and q.get("bid"):
            compras.append(((q["bid"] * (1 - k)) / (p0 * (1 + k)) - 1) * 100)
        elif f["tipo"] == "VENTA" and q.get("ask"):
            ventas.append((q["ask"] / p0 - 1) * 100)  # negativo = bajó después de vender = bien vendida
    out = []
    if compras:
        gan = sum(1 for x in compras if x > 0)
        out.append(f"Compras sugeridas: {len(compras)}. Si las hubieras hecho y vendieras hoy: "
                   f"{gan} en ganancia, promedio {pct(sum(compras) / len(compras))} neto.")
    if ventas:
        bien = sum(1 for x in ventas if x < 0)
        out.append(f"Ventas sugeridas: {len(ventas)}. Después de vender, {bien} bajaron (bien vendidas); "
                   f"en promedio la acción se movió {pct(sum(ventas) / len(ventas))} desde la venta.")
    return out


# ---------------------------------------------------------------- estado (no repetir mails)
def _estado() -> dict:
    ruta = BASE / "estado.json"
    return json.loads(ruta.read_text()) if ruta.exists() else {}


def _guardar_estado(e: dict) -> None:
    (BASE / "estado.json").write_text(json.dumps(e, indent=2))


def filtrar_nuevas(senales: list[dict], dias_repetir: int) -> list[dict]:
    estado = _estado()
    hoy = datetime.now(TZ).date()
    nuevas = []
    for s in senales:
        clave = f"{s['simbolo']}|{s['regla']}"
        ultima = estado.get(clave)
        if ultima and (hoy - datetime.fromisoformat(ultima).date()).days < dias_repetir:
            continue
        nuevas.append(s)
        estado[clave] = hoy.isoformat()
    _guardar_estado(estado)
    return nuevas


# ---------------------------------------------------------------- mail
PRUEBA_AVISO = ("🧪 ESTO ES UNA PRUEBA: no es una alerta real, no hace falta que hagas nada.\n"
                "—————————————————————————————————————\n\n")


def es_prueba() -> bool:
    """Modo prueba: IOL_ALERTAS_PRUEBA=1 o --prueba. Marca el mail para que no se confunda con uno real."""
    return os.environ.get("IOL_ALERTAS_PRUEBA") == "1"


def mandar_mail(asunto: str, cuerpo: str, solo_mail: bool = False, botones: list | None = None) -> None:
    """Avisos (compra, venta, rotación, depósitos, precio, freno, etc.): por Telegram si está configurado.
    Con solo_mail=True (resúmenes, prueba de mail) o si Telegram no está/falla: por mail."""
    if es_prueba():
        asunto, cuerpo = "[PRUEBA] " + asunto, PRUEBA_AVISO + cuerpo
    if not solo_mail:
        try:
            import telegram as TG
            if TG.activo():
                TG.texto(f"{asunto}\n\n{cuerpo}", botones)
                return
        except Exception as e:  # noqa: BLE001
            log(f"Telegram falló ({e}); mando el aviso por mail.")
    usuario, clave, destino = env("SMTP_USER"), env("SMTP_PASS"), env("EMAIL_TO")
    msg = MIMEText(cuerpo, "plain", "utf-8")
    msg["Subject"], msg["From"], msg["To"] = asunto, usuario, destino
    host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    port = int(os.environ.get("SMTP_PORT", "465"))
    with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context()) as s:
        s.login(usuario, clave)
        s.send_message(msg)


def _telegram(asunto: str, cuerpo: str, imagenes: dict | None = None) -> None:
    """Copia del aviso por Telegram (si está configurado). Si falla, no frena nada."""
    try:
        import telegram as TG
        if not TG.activo():
            return
        TG.texto(f"{asunto}\n\n{cuerpo}")
        for png in (imagenes or {}).values():
            TG.foto(png)
    except Exception as e:  # noqa: BLE001
        log(f"Telegram: no pude enviar ({e})")


def mandar_mail_html(asunto: str, texto: str, html_: str, imagenes: dict[str, bytes]) -> None:
    """Mail con versión HTML + imágenes adentro (y texto plano por si tu lector no muestra HTML)."""
    from email.mime.image import MIMEImage
    from email.mime.multipart import MIMEMultipart
    if es_prueba():
        asunto = "[PRUEBA] " + asunto
        texto = PRUEBA_AVISO + texto
        html_ = ('<div style="background:#fff3cd;padding:8px 12px;border-radius:6px;margin-bottom:12px">'
                 "🧪 ESTO ES UNA PRUEBA: no es una alerta real, no hace falta que hagas nada.</div>") + html_
    usuario, clave, destino = env("SMTP_USER"), env("SMTP_PASS"), env("EMAIL_TO")
    raiz = MIMEMultipart("related")
    raiz["Subject"], raiz["From"], raiz["To"] = asunto, usuario, destino
    alt = MIMEMultipart("alternative")
    alt.attach(MIMEText(texto, "plain", "utf-8"))
    alt.attach(MIMEText(html_, "html", "utf-8"))
    raiz.attach(alt)
    for cid, datos in imagenes.items():
        img = MIMEImage(datos, "png")
        img.add_header("Content-ID", f"<{cid}>")
        img.add_header("Content-Disposition", "inline", filename=f"{cid}.png")
        raiz.attach(img)
    host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    port = int(os.environ.get("SMTP_PORT", "465"))
    with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context()) as s:
        s.login(usuario, clave)
        s.send_message(raiz)


def _bloque_precio(s: dict) -> list[str]:
    hora = f" (último operado a las {s['hora']:%H:%M})" if s.get("hora") else ""
    lineas = [f"  Precio ahora{hora}: último {plata(s['ultimo'])} · "
              f"te compran a {plata(s['bid']) if s['bid'] else '—'} · te venden a {plata(s['ask']) if s['ask'] else '—'}"]
    if s.get("spread") is not None:
        lineas.append(f"  Diferencia entre puntas (spread): {s['spread']:.1f}%".replace(".", ","))
    return lineas


def titulo_aviso(sim: str, grupo: list[dict]) -> str:
    """Título que se entiende desde la notificación del celular."""
    s0 = grupo[0]
    if s0["tipo"] == "VENTA":
        rot = next((x["rotacion"] for x in grupo if x.get("rotacion")), None)
        if rot and all(x.get("rotacion") for x in grupo):  # sin señal de venta propia: es una idea, no una venta
            return (f"🔄 [ROTACIÓN] Podés pasar {sim} ({pct(s0['neta'])}) a {rot}" if s0.get("neta") is not None
                    else f"🔄 [ROTACIÓN] Podés pasar {sim} a {rot}")
        base = f"🔴 [VENTA] Vender 100% de {sim} a {plata0(s0['precio_ejec'])}"
        if s0.get("neta") is not None:
            base += f" · {pct(s0['neta'])} ({'+' if s0['ganancia_plata'] >= 0 else ''}{plata0(s0['ganancia_plata'])})"
        return base + (f" → pasar a {rot}" if rot else "")
    base = f"🟢 [COMPRA] Comprar {sim} a {plata0(s0['precio_ejec'])}"
    if s0.get("monto_sugerido"):
        base += f" · hasta {plata0(s0['monto_sugerido'])}"
    return base + (" (rebote)" if any(x.get("rebote") for x in grupo) else "")


def _cuando_balance(bal: dict | None) -> str:
    if not bal:
        return ""
    d = datetime.fromisoformat(bal["fecha"]).date()
    dias = (d - datetime.now(TZ).date()).days
    return "hoy" if dias == 0 else "mañana" if dias == 1 else f"el {d:%d/%m}"


def lectura_alerta(s0: dict) -> str:
    """Qué haría, en una línea, según las reglas probadas (y si presenta balance pronto)."""
    bal = s0.get("balance")
    cuando = _cuando_balance(bal)
    if s0["tipo"] == "COMPRA":
        if bal:
            return (f"Mi lectura: esperá a que presente el balance ({cuando}). Ese día puede saltar para cualquier lado "
                    "y la regla no lo tiene en cuenta; si después sigue con señal, entrá.")
        if s0.get("monto_sugerido"):
            return f"Mi lectura: comprá, hasta {plata0(s0['monto_sugerido'])} (el 20% de tu cuenta como máximo)."
        return "Mi lectura: es buena señal, pero hoy no te entra: si querés entrar, vendé algo o cargá plata."
    neta = s0.get("neta")
    if s0.get("rotacion"):
        return (f"Mi lectura: es opcional. {s0.get('simbolo', 'Esta')} no tiene señal de venta; si querés asegurar parte de la ganancia "
                f"y te convence {s0['rotacion']}, pasá la mitad. Si no, conviene mantenerla.")
    if neta is not None and neta < 0:
        return "Mi lectura: tiene señal de venta, pero estás abajo y tu regla es no vender en pérdida. Si querés cortar, es ahora; si no, mantenela."
    extra = f" Además presenta balance {cuando}: vender antes te saca el riesgo del salto." if bal else ""
    return f"Mi lectura: vendé y asegurá la ganancia (o la mitad, si te tienta que siga).{extra}"


def plata0(x: float) -> str:
    """Plata sin centavos: $62.664"""
    return ("-$" if x < 0 else "$") + f"{abs(x):,.0f}".replace(",", ".")


def armar_telegram(sim: str, grupo: list[dict], alternativas: dict) -> str:
    """Versión corta para el celular: párrafos breves, plata en vez de unidades, lo esencial."""
    s0 = grupo[0]
    P = []
    if s0["tipo"] == "VENTA":
        if s0.get("plata_puesta"):
            g = s0["ganancia_plata"]
            P.append(f"Pusiste {plata0(s0['plata_puesta'])} y hoy cobrarías {plata0(s0['cobrarias'])}: "
                     f"{'ganás' if g >= 0 else 'perdés'} {plata0(abs(g))}.")
    if s0.get("ia_resumen"):
        P.append(f"💬 {s0['ia_resumen']}")
    motivo = s0["porque"][0]
    if s0["tipo"] == "COMPRA":
        if not s0.get("ia_resumen"):
            P.append(f"Por qué: {motivo}")
        porh = None
        for x in grupo:
            t = x["porque"][1] if len(x["porque"]) > 1 else ""
            if "prueba ciega" in t:
                import re as _re
                m = _re.search(r"prueba ciega.*?ganó en el (\d+)%, promedio ([+\-\d,]+%)", t)
                if m:
                    porh = f"En el pasado ganó {m.group(1)} de cada 100 veces, con un promedio de {m.group(2)} neto"
                    break
        if porh:
            meses = round((s0.get("horizonte") or 40) / 21)
            P.append(porh + f", manteniendo unos {meses} meses.")
        if s0.get("_caja"):
            pass
        if s0.get("monto_sugerido"):
            P.append(f"💵 Podés poner hasta {plata0(s0['monto_sugerido'])} (sin pasar el 20% de tu cuenta).")
        elif s0.get("plata_txt"):
            costo = s0["precio_ejec"] * (1 + 0.00665)
            P.append(f"💵 Hoy no tenés plata disponible para comprarla (cuesta {plata0(costo)} cada una). "
                     "Habría que vender algo antes.")
    else:
        motivos = [x for g_ in grupo for x in g_["porque"] if not x.startswith(("Compraste", "A $", "Probada con", "Con lo que cobrás"))]
        if motivos and not s0.get("ia_resumen"):
            P.append(f"Por qué: {motivos[0]}")
        extra = [x for x in s0["porque"] if x.startswith("A $") and "solo compran" in x]
        if extra:
            P.append("⚠️ " + extra[0].replace(",00", ""))
        alt = alternativas.get(sim)
        if alt:
            mismo, otro = alt
            nombres = [a["simbolo"] for a in (mismo or otro)][:3]
            if nombres:
                P.append(f"Con esa plata, hoy tienen señal de compra: {', '.join(nombres)}.")
    riesgo = s0.get("riesgo_balance") or s0.get("riesgo_noticias") or (
        "1 de cada 3 veces salió mal: no es seguro." if s0["tipo"] == "COMPRA" else s0.get("riesgo"))
    if riesgo:
        P.append(f"Ojo: {riesgo}")
    P.append(lectura_alerta(s0))
    return "\n\n".join(P)


def armar_mail(senales: list[dict], seguimiento_lineas: list[str], alternativas: dict) -> tuple[str, str]:
    por_titulo: dict[str, list[dict]] = {}
    for s in senales:
        por_titulo.setdefault(s["simbolo"], []).append(s)
    orden = sorted(por_titulo.items(), key=lambda kv: -max(x["fuerza"] for x in kv[1]))
    def _verbo(sim, g):
        r = next((x["rotacion"] for x in g if x.get("rotacion")), None)
        if r and all(x.get("rotacion") for x in g if x["tipo"] == "VENTA"):
            return f"rotar {sim} → {r}"
        return f"{'vender' if g[0]['tipo'] == 'VENTA' else 'comprar'} {sim}"
    asunto = (titulo_aviso(*orden[0]) if len(orden) == 1
              else "IOL: " + " · ".join(_verbo(sim, g) for sim, g in orden))

    ahora = datetime.now(TZ)
    L = [] if len(orden) == 1 else [f"Hola! Revisé el mercado a las {ahora:%H:%M} del {ahora:%d/%m} y encontré "
                                     f"{len(orden)} oportunidades con respaldo en datos.", ""]
    for sim, grupo in orden:
        s0 = grupo[0]
        if s0["tipo"] == "COMPRA":
            if any(s.get("rebote") for s in grupo):
                L.append(f"📉➡️📈 BAJÓ BASTANTE Y SUELE REBOTAR: {sim}" + (" (CEDEAR)" if s0["grupo"] == "cedears" else ""))
            L.append(f"🟢 COMPRAR {sim}" + (" (CEDEAR)" if s0["grupo"] == "cedears" else "")
                     + ("" if s0["tenes"] else " — no la tenés en cartera"))
            L.append(f"  Comprarías a {plata(s0['precio_ejec'])} (punta vendedora).")
        else:
            rot_a = next((x["rotacion"] for x in grupo if x.get("rotacion")), None)
            if rot_a:
                L.append(f"🔁 ROTAR: vender {sim} (en ganancia) y comprar {rot_a}")
            L.append(f"🔴 VENDER {sim}" + (" (CEDEAR)" if s0["grupo"] == "cedears" else ""))
            L.append(f"  Venderías a {plata(s0['precio_ejec'])} (punta compradora).")
        if s0["tipo"] == "VENTA" and s0.get("plata_puesta"):
            L.append(f"  💰 Pusiste {plata(s0['plata_puesta'])} · si vendés cobrás {plata(s0['cobrarias'])} · "
                     f"{'ganás' if s0['ganancia_plata'] >= 0 else 'perdés'} {plata(abs(s0['ganancia_plata']))}")
        L += _bloque_precio(s0)
        if s0.get("ia_resumen"):
            L += ["", f"  💬 En pocas palabras: {s0['ia_resumen']}"]
        L += ["", "¿Por qué?"]
        vistos = set()
        for s in grupo:
            for fr in s["porque"]:
                if fr not in vistos:
                    vistos.add(fr)
                    L.append(f"  • {fr}")
        for x in s0.get("plata_txt", []):
            L.append(f"  💵 {x}")
        if s0.get("horizonte"):
            L.append(f"  • Pensada para mantener unas {s0['horizonte']} ruedas (~{max(1, round(s0['horizonte'] / 21))} "
                     f"{'mes' if round(s0['horizonte'] / 21) <= 1 else 'meses'}). Antes de eso, la señal no dice nada.")
        if s0.get("comparacion"):
            L += ["", "¿Ganaste de verdad? (desde que compraste)"] + [f"  • {x}" for x in s0["comparacion"]]
        if s0.get("noticias"):
            L += ["", "Noticias (solo contexto, no deciden la alerta):"] + [f"  • {n}" for n in s0["noticias"]]
        riesgos = ({s["riesgo"] for s in grupo if s.get("riesgo")} | {s["riesgo_noticias"] for s in grupo if s.get("riesgo_noticias")}
                   | {"📅 " + s["riesgo_balance"] for s in grupo if s.get("riesgo_balance")})
        L += [f"  ⚠️ Ojo: {rz}" for rz in riesgos]
        if s0["tipo"] == "VENTA" and sim in alternativas:
            mismo, otro = alternativas[sim]
            L += ["", "🔄 ¿Qué comprar con esa plata?"]
            if mismo:
                for a in mismo:
                    L.append(f"  • {a['simbolo']} a {plata(a['precio_ejec'])}: {a['porque'][0]}")
            else:
                L.append(f"  Hoy ningún título del mismo tipo ({NOMBRE_GRUPO[s0['grupo']]}) tiene una señal de compra "
                         "con respaldo en el backtest.")
                if otro:
                    L.append(f"  En {NOMBRE_GRUPO[otro[0]['grupo']]} sí hay:")
                    for a in otro:
                        L.append(f"  • {a['simbolo']} a {plata(a['precio_ejec'])}: {a['porque'][0]}")
                else:
                    L.append("  Una opción es dejar la plata en pesos (por ejemplo caución o money market) "
                             "hasta que aparezca una.")
        L += ["", "—" * 30, ""]

    if seguimiento_lineas:
        L += ["📊 Cómo vienen mis alertas anteriores (con precios de ahora):"] + [f"  • {x}" for x in seguimiento_lineas] + [""]
    L.append("Todos los % tienen restadas comisión + derechos + IVA (según tu config.json) y usan las puntas reales.")
    L.append("Es un aviso automático basado en datos históricos, no una recomendación. Revisá antes de operar.")
    return asunto, "\n".join(L)


def armar_resumen(cartera: list[dict], cotiz: dict, bt: dict, seg: list[str], cfg: dict,
                  ref=None, fechas: dict | None = None, caja: dict | None = None,
                  medicion: list[str] | None = None) -> tuple[str, str]:
    import estrategias as E
    k = costo_lado(cfg)
    ahora = datetime.now(TZ)
    L = [f"Resumen semanal — {ahora:%d/%m/%Y}", "", "💼 Tu cartera (si vendieras ahora a la punta compradora):"]
    total = 0.0
    for a in cartera:
        sim = a["titulo"]["simbolo"]
        q = cotiz.get(sim) or {}
        bid = q.get("bid") or a.get("ultimoPrecio")
        ppc, cant = float(a["ppc"]), float(a["cantidad"])
        neta = ganancia_neta(bid, ppc, k)
        np_ = cant * (bid * (1 - k) - ppc * (1 + k))
        total += np_
        L.append(f"  • {sim}: {cant:.0f} compradas a {plata(ppc)}, hoy te pagan {plata(bid)} → {pct(neta)} ({plata(np_)})")
        if ref and fechas and sim in fechas:
            import referencias as RF
            c = ref.comparar(neta, fechas[sim])
            L += [f"      {x}" for x in RF.texto_comparacion(c)[1:]]
    L += [f"  Resultado neto si vendieras todo hoy: {plata(total)}"]
    if caja:
        L.append(f"  💵 Plata disponible para operar: {plata(caja['disponible'])} (total de la cuenta {plata(caja['total'])})")
    L.append("")
    if ref:
        L.append(f"📌 Referencias hoy: dólar MEP {plata(ref.mep_hoy() or 0)} · caución TNA "
                 f"{str(ref.caucion_hoy or '—').replace('.', ',')}% · inflación último mes "
                 f"{str(ref.inflacion_mensual_reciente()).replace('.', ',')}%")
        L.append("")
    L.append(f"🧪 Reglas activas (probadas con datos reales y prueba ciega; costo ida y vuelta "
             f"{str(bt['costo_ida_vuelta_pct']).replace('.', ',')}%):")
    for g in ("acciones", "cedears"):
        if g not in bt["grupos"]:
            continue
        ac, av = reglas_activas(bt, "compra", g), reglas_activas(bt, "venta", g)
        L.append(f"  {NOMBRE_GRUPO[g][0].upper() + NOMBRE_GRUPO[g][1:]}:")
        L.append("    Compra: " + (", ".join(E.REGLAS_COMPRA[x]["nombre"] for x in ac) if ac
                                  else "ninguna (ninguna le ganó a los costos de forma consistente)"))
        L.append("    Venta: " + (", ".join(E.REGLAS_VENTA[x]["nombre"] for x in av) if av else "ninguna")
                 + f" + tu objetivo de ganancia ({cfg['reglas']['resultado_posicion']['take_profit_pct']}%)")
    L.append("")
    if medicion:
        L += ["📏 Cómo viene el sistema (si hubieras seguido todas las alertas):"] + [f"  {x}" for x in medicion]
    else:
        L += ["📏 Todavía no hay alertas de compra registradas para medir el sistema."]
    if seg:
        L += [""] + ["📊 Ventas sugeridas:"] + [f"  • {x}" for x in seg if x.startswith("Ventas")]
    L += ["", "El sistema sigue revisando cada 15 minutos. Si no te llegan mails es porque no hubo nada con respaldo."]
    return f"IOL: resumen semanal {ahora:%d/%m}", "\n".join(L)


# ---------------------------------------------------------------- main
def mercado_abierto(cfg: dict, iol=None) -> bool:
    """El mercado está abierto si hubo operaciones hace poco en las acciones líderes.
    Así no depende de un horario fijo (si BYMA extiende o adelanta el horario, se adapta solo).
    Solo se consulta dentro de una ventana amplia (config horario_mercado) y de lunes a viernes."""
    ahora = datetime.now(TZ)
    if ahora.weekday() >= 5:
        return False
    ini, fin = cfg["horario_mercado"]
    if not (ini <= ahora.strftime("%H:%M") <= fin):
        return False
    if iol is None:
        return True
    try:
        t = iol.get("/api/v2/Cotizaciones/acciones/merval/argentina").get("titulos", [])
        for sim in ("GGAL", "YPFD", "PAMP", "BMA"):
            q = iol.get(f"/api/v2/bcba/Titulos/{sim}/Cotizacion")
            h = datetime.fromisoformat(q["fechaHora"]) if q.get("fechaHora") else None
            if h and h.tzinfo is None:
                h = h.replace(tzinfo=TZ)
            if h and (ahora - h).total_seconds() < cfg.get("minutos_sin_operaciones", 20) * 60:
                return True
        return False if t else True
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en iol_alertas.py:1243", exc_info=True)
        return True  # ante la duda, revisar


def toca_resumen() -> bool:
    ahora = datetime.now(TZ)
    return ahora.weekday() == 4 and ahora.strftime("%H:%M") >= "16:30" and _estado().get("_resumen") != str(ahora.date())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--forzar", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--resumen", action="store_true")
    ap.add_argument("--test-email", action="store_true")
    ap.add_argument("--prueba", action="store_true", help="marca todos los mails como PRUEBA")
    ap.add_argument("--medir", action="store_true", help="muestra cómo viene el sistema y sale")
    ap.add_argument("--diario", action="store_true", help="manda el resumen diario de profit general")
    ap.add_argument("--premercado", action="store_true", help="antes de la apertura: solo se fija si entró plata")
    ap.add_argument("--graficos", action="store_true", help="solo redibuja la torta de la cartera para el bot")
    ap.add_argument("--simular", action="store_true", help="manda una alerta de cada tipo, marcada [PRUEBA], para verificar")
    ap.add_argument("--mensual", action="store_true", help="manda el resumen mensual (mes anterior; si es fin de mes, el actual)")
    args = ap.parse_args()
    if args.prueba or args.test_email:
        os.environ["IOL_ALERTAS_PRUEBA"] = "1"

    cargar_env(BASE / ".env")
    cfg = json.loads((BASE / "config.json").read_text())
    if args.test_email:
        donde = "desde la nube (GitHub Actions)" if os.environ.get("GITHUB_ACTIONS") else "desde tu Mac"
        mandar_mail("IOL alertas: envío de mails", f"Si te llegó esto, el envío de mails {donde} funciona ✅", solo_mail=True)
        log("Mail de prueba enviado.")
        return
    if not (args.dry_run or args.medir or es_prueba()):
        try:
            revisar_bot(cfg)
        except Exception as e:  # noqa: BLE001
            log(f"Chequeo del bot: {e}")
    if args.graficos:
        solo_graficos(cfg)
        return
    if args.simular:
        os.environ["IOL_ALERTAS_PRUEBA"] = "1"
        simular(cfg)
        return
    if args.premercado:
        premercado(cfg, dry=args.dry_run)
        return
    if args.diario or args.mensual:
        resumen_diario(cfg, dry=args.dry_run, solo_mensual=args.mensual)
        return
    if not (args.forzar or args.resumen or args.medir) and not mercado_abierto(cfg):
        log("Fuera de la ventana de mercado, no hago nada.")
        return

    import estrategias as E

    iol = IOL(env("IOL_USER"), env("IOL_PASS"))
    if not (args.forzar or args.resumen or args.medir) and not mercado_abierto(cfg, iol):
        log("No hay operaciones en el mercado hace más de 20 minutos: está cerrado. No hago nada.")
        return
    actualizar_comisiones(iol, cfg)
    al_mando = False if (args.dry_run or args.medir or args.resumen) else piloto_al_mando(cfg)
    if al_mando:
        log("Piloto automático al mando: las recomendaciones no se mandan (el piloto avisa lo que hace).")
    cartera = [a for a in iol.portafolio() if a["titulo"].get("tipo") in set(cfg["tipos_incluidos"])]
    tenencia = {a["titulo"]["simbolo"]: a for a in cartera}
    ced_tenidos = [s_ for s_, a in tenencia.items() if a["titulo"].get("tipo") == "CEDEARS"]
    panel = panel_completo(iol, cfg, list(tenencia) + cfg.get("watchlist", []), ced_tenidos)  # velas hasta ayer
    bt = backtest_vigente(cfg, panel)
    grupos_compra = []
    for g in bt["grupos"]:
        ac, av = reglas_activas(bt, "compra", g), reglas_activas(bt, "venta", g)
        log(f"Reglas activas en {g} → compra: {list(ac) or 'ninguna'} | venta: {list(av) or 'ninguna'} + take-profit")
        # las relajadas (solo para el piloto) también necesitan que se miren los títulos del grupo
        rel = reglas_relajadas(bt, g, cfg["realismo"]) if g in (cfg.get("piloto") or {}).get("reglas_relajadas_grupos", []) else {}
        if rel:
            log(f"Reglas del piloto (menos probadas) en {g} → compra: {list(rel)}")
        if ac or rel:
            grupos_compra.append(g)

    # se monitorea SIEMPRE: tu cartera + todos los títulos de los grupos que tienen reglas de compra activas
    candidatas = set(tenencia) | set(cfg.get("watchlist", [])) | set(panel[panel.grupo.isin(grupos_compra)].simbolo)
    try:  # lo que tiene el piloto en simulado también se sigue (para saber cuándo venderlo)
        import piloto as P_
        candidatas |= set(P_.leer_simulada(P_.opciones(cfg))["posiciones"])
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en iol_alertas.py:1325", exc_info=True)
        pass
    cotiz = {sim: iol.cotizacion(sim) for sim in sorted(candidatas)}
    if not (args.dry_run or es_prueba()):
        guardar_puntas({s_: cotiz.get(s_) for s_ in tenencia})
    log(f"Monitoreando {len(candidatas)} títulos con cotización en vivo.")
    hoy = __import__("pandas").Timestamp(datetime.now(TZ).date())
    filas_hoy = []
    for sim in candidatas:
        q = cotiz.get(sim)
        g = panel[panel.simbolo == sim]
        if len(g) and q and q.get("ultimo") and q.get("hora") and q["hora"].date() == hoy.date() and q["operaciones"]:
            filas_hoy.append({"fecha": hoy, "simbolo": sim, "o": q["apertura"] or q["ultimo"], "h": q["maximo"] or q["ultimo"],
                              "l": q["minimo"] or q["ultimo"], "c": q["ultimo"], "v": q["volumen"], "grupo": g.grupo.iloc[-1]})
    panel_hoy = panel[panel.fecha < hoy]
    if filas_hoy:
        panel_hoy = __import__("pandas").concat([panel_hoy, __import__("pandas").DataFrame(filas_hoy)], ignore_index=True)
    import referencias as RF
    ref = RF.Referencias(iol)
    if args.medir:
        import medicion as MD
        print("\n".join(MD.texto(MD.medir(cfg, panel, cotiz, ref, costo_lado(cfg), iol), largo=True))
              or "Todavía no hay alertas de compra registradas.")
        return
    preparados = E.preparar(panel_hoy)
    fechas = fechas_compra(iol, tenencia)
    senales, senales_piloto = [], []  # las de reglas menos probadas (relajadas) son solo para el piloto, no avisos tuyos
    for sim in sorted(candidatas):
        if sim in preparados:
            for x in evaluar_titulo(sim, preparados[sim], cotiz.get(sim), tenencia.get(sim), bt, cfg, ref, fechas.get(sim)):
                (senales_piloto if x.get("relajada") else senales).append(x)
    if _DESCARTES:
        log("Compras evaluadas: " + " · ".join(f"{m}: {', '.join(sorted(set(v)))}" for m, v in _DESCARTES.items()))
    else:
        log("Compras evaluadas: ninguna regla de compra disparó en los últimos días en los títulos que miro.")

    k = costo_lado(cfg)
    for sim, a in tenencia.items():
        q = cotiz.get(sim) or {}
        if q.get("bid"):
            log(f"{sim}: último {q['ultimo']} · bid {q['bid']} · ask {q['ask']} · spread {q['spread']:.1f}% · "
                f"neto si vendés {ganancia_neta(q['bid'], float(a['ppc']), k):+.1f}%")
        else:
            log(f"{sim}: sin puntas ahora")

    caja = plata_disponible(iol)
    if caja:
        log(f"Plata disponible para operar: {plata(caja['disponible'])} de {plata(caja['total'])} en la cuenta")
        # solo compras realistas para tu monto: 1 unidad (con comisión) tiene que entrar en el tope por título
        if cfg.get("tamano", {}).get("solo_alcanzables", True):
            tope = caja["total"] * cfg.get("tamano", {}).get("max_pct_por_titulo", 20) / 100
            caras = [x["simbolo"] for x in senales if x["tipo"] == "COMPRA" and x["precio_ejec"] * (1 + k) > tope]
            if caras:
                log(f"Descarto compras que no entran en tu tope por título ({plata(tope)}): {', '.join(sorted(set(caras)))}")
            senales = [x for x in senales if not (x["tipo"] == "COMPRA" and x["precio_ejec"] * (1 + k) > tope)]
    compras = sorted([s for s in senales if s["tipo"] == "COMPRA"], key=lambda x: -x["fuerza"])

    # ---- ¿entró plata a la cuenta? → mail con qué comprar con esa plata
    if cfg.get("depositos", {}).get("activo", True) and caja:
        entro = detectar_deposito(iol, caja, cfg, guardar=not (args.dry_run or es_prueba()))
        e_pend = _estado()
        antes = 0.0 if (args.dry_run or es_prueba()) else float(e_pend.get("_deposito_pendiente") or 0)  # la prueba no lo usa
        if antes and not (args.dry_run or es_prueba()):
            e_pend.pop("_deposito_pendiente", None)
            _guardar_estado(e_pend)
        if antes:
            log(f"Plata que entró antes de la apertura: {plata(antes)}")
        if entro and not (args.dry_run or es_prueba()):
            registrar_deposito(entro)
        entro += antes
        if entro:
            log(f"Depósito detectado: {plata(entro)}")
            recientes = []
            try:
                tope_d = caja["total"] * cfg.get("tamano", {}).get("max_pct_por_titulo", 20) / 100
                recientes = lineas_recientes(estado_universo(preparados, bt), cotiz, caja["disponible"], tope_d, k)
            except Exception as e:  # noqa: BLE001
                log(f"Señales recientes para el depósito: {e}")
            asunto_d, cuerpo_d = armar_mail_deposito(entro, caja, compras, cfg, k, ref, recientes)
            if al_mando:
                asunto_d = f"💰 Entraron {plata(entro)} a tu cuenta"
                cuerpo_d = f"Disponible para operar: {plata(caja['disponible'])}.\n\n" + MSJ_PILOTO_DEPOSITO
            if args.dry_run:
                print(asunto_d, cuerpo_d, sep="\n")
            else:
                mandar_mail(asunto_d, cuerpo_d)
                log(f"Mail enviado: {asunto_d}")
    for c in compras:
        c["plata_txt"] = sugerir_monto(c, caja, cfg, k)

    # ---- protección de ganancia, niveles de precio y plazo cumplido (sobre lo que tenés)
    #      (con el piloto al mando no: él decide cuándo vender y te avisa)
    try:
        if not al_mando:
            avisos_de_precio(tenencia, cotiz, panel, cfg, k, args.dry_run or es_prueba(), args.dry_run)
    except Exception as e:  # noqa: BLE001
        log(f"Avisos de precio: error ({e})")
    try:
        if not al_mando:
            proteger_ganancias(tenencia, cotiz, cfg, k, args.dry_run or es_prueba(), args.dry_run)
    except Exception as e:  # noqa: BLE001
        log(f"Protección de ganancia: error ({e})")
    try:
        if not al_mando:
            plazos_cumplidos(iol, tenencia, cotiz, cfg, k, ref, args.dry_run or es_prueba(), args.dry_run)
    except Exception as e:  # noqa: BLE001
        log(f"Plazo cumplido: error ({e})")

    # ---- diario de operaciones: ¿por qué hiciste cada operación?
    ventas_nuevas = []
    try:
        ventas_nuevas = preguntar_motivos(iol, cfg, k, args.dry_run or es_prueba())
    except Exception as e:  # noqa: BLE001
        log(f"Diario de operaciones: error ({e})")
    # ---- vendiste algo: qué hacer con la plata (igual que con un depósito)
    if ventas_nuevas and caja and not (args.dry_run or es_prueba() or al_mando):
        try:
            cobrado = sum(m for _, m in ventas_nuevas)
            sims_v = sorted({s_ for s_, _ in ventas_nuevas})
            nombre = sims_v[0] if len(sims_v) == 1 else ", ".join(sims_v[:-1]) + " y " + sims_v[-1]
            tope_v = caja["total"] * cfg.get("tamano", {}).get("max_pct_por_titulo", 20) / 100
            rec_v = lineas_recientes(estado_universo(preparados, bt), cotiz, max(caja["disponible"], cobrado), tope_v, k)
            compras_v = [c for c in compras if c["simbolo"] not in sims_v]  # no te sugiere recomprar lo que vendiste
            asunto_v, cuerpo_v = armar_mail_deposito(cobrado, caja, compras_v, cfg, k, ref, rec_v, venta=nombre)
            mandar_mail(asunto_v, cuerpo_v)
            log(f"Aviso enviado: {asunto_v}")
        except Exception as e:  # noqa: BLE001
            log(f"Qué hacer con la plata de la venta: {e}")

    # ---- freno: si estás operando de más, aviso en el momento (una vez por día por cada tope)
    try:
        if not al_mando:  # las órdenes del piloto no son "operar de más" tuyo
            freno_en_el_dia(iol, cfg, args.dry_run)
    except Exception as e:  # noqa: BLE001
        log(f"Freno: no pude revisar tus operaciones ({e})")

    # ---- ROTACIÓN: tenés algo en ganancia y hay otra compra con respaldo → vender esto y comprar aquello
    rot = cfg.get("rotacion", {})
    if rot.get("activa") and compras:
        ya_venta = {s["simbolo"] for s in senales if s["tipo"] == "VENTA"}
        for sim, a in tenencia.items():
            q = cotiz.get(sim) or {}
            if sim in ya_venta or not q.get("bid"):
                continue
            ppc, cant = float(a["ppc"]), float(a.get("cantidad") or 0)
            neta = ganancia_neta(q["bid"], ppc, k)
            if neta < rot["ganancia_neta_min_pct"]:
                continue
            destino = next((c for c in compras if c["simbolo"] != sim), None)
            if not destino:
                continue
            neto_venta = cant * q["bid"] * (1 - k)
            n_nuevas = int((neto_venta + (caja or {}).get("disponible", 0)) // (destino["precio_ejec"] * (1 + k)))
            comp = []
            if fechas.get(sim):
                comp = RF.texto_comparacion(ref.comparar(neta, fechas[sim]))
            senales.append({
                "tipo": "VENTA", "regla": f"rotacion_{destino['simbolo']}", "rotacion": destino["simbolo"],
                "fuerza": neta + destino["fuerza"], "precio_ejec": q["bid"], "horizonte": None,
                "porque": [
                    f"Compraste a {plata(ppc)}. Vendiendo ahora a la punta compradora ({plata(q['bid'])}), ya restadas "
                    f"las comisiones, ganás {pct(neta)} ({plata(cant * (q['bid'] * (1 - k) - ppc * (1 + k)))} en total).",
                    f"Con lo que cobrás ({plata(neto_venta)}) más lo disponible ({plata((caja or {}).get('disponible', 0))}) "
                    f"podrías comprar ~{n_nuevas} de {destino['simbolo']} "
                    f"a {plata(destino['precio_ejec'])}, que hoy tiene una señal de compra con respaldo (detalle abajo).",
                    "Ojo: para "
                    f"{sim} no hay ninguna señal de venta; la idea es asegurar esta ganancia y pasar la plata a algo "
                    "que estadísticamente tiene más chances. Cambiar cuesta comisión al vender y al comprar "
                    "(ya está incluida en los números).",
                ],
                "riesgo": f"{sim} podría seguir subiendo después de que la vendas.",
                "comparacion": comp, "simbolo": sim, "ultimo": q.get("ultimo"), "bid": q.get("bid"),
                "ask": q.get("ask"), "spread": q.get("spread"), "hora": q.get("hora"), "tenes": True,
                "grupo": "cedears" if a["titulo"].get("tipo") == "CEDEARS" else "acciones"})
            log(f"Rotación posible: {sim} ({neta:+.1f}% neto) → {destino['simbolo']}")

    alternativas = {}
    for s in senales:
        if s["tipo"] == "VENTA":
            otras = [c for c in compras if c["simbolo"] != s["simbolo"]]
            alternativas[s["simbolo"]] = ([c for c in otras if c["grupo"] == s["grupo"]][:3],
                                          [c for c in otras if c["grupo"] != s["grupo"]][:3])

    # ---- gráficos para el bot (uno por cada cosa que tenés)
    try:
        import graficos as G
        carpeta = BASE / "bot_imgs"
        carpeta.mkdir(exist_ok=True)
        for sim, a in tenencia.items():
            g_ = panel[panel.simbolo == sim].sort_values("fecha").tail(60)
            nv_ = niveles_precio(sim, a, panel, cfg, k)
            png = G.grafico_accion(sim, list(zip(g_.fecha.dt.date, g_.c.astype(float))), float(a["ppc"]),
                                   nv_["minimo"], nv_["maximo"], (cotiz.get(sim) or {}).get("bid"))
            (carpeta / f"accion_{sim}.png").write_bytes(png)
        items = []
        for sim, a in tenencia.items():
            cant = float(a.get("cantidad") or 0)
            bid = (cotiz.get(sim) or {}).get("bid") or float(a.get("ultimoPrecio") or 0)
            # torta contra tu precio promedio de compra, al último precio (como IOL)
            ult = (cotiz.get(sim) or {}).get("ultimo") or float(a.get("ultimoPrecio") or 0) or bid
            items.append((sim, cant * ult, cant * float(a["ppc"])))
        items.sort(key=lambda x: -x[1])
        (carpeta / "cartera.png").write_bytes(G.grafico_cartera(items, (caja or {}).get("disponible", 0)))
    except Exception as e:  # noqa: BLE001
        log(f"Gráficos para el bot: {e}")

    # ---- foto para el bot de Telegram
    try:
        import estrategias as E_
        exportar_foto({
            "comisiones_por_operacion_pct": round(k * 100, 3),
            "referencias": {"dolar_mep": ref.mep_hoy(), "caucion_tna_pct": ref.caucion_hoy,
                            "inflacion_ultimo_mes_pct": ref.inflacion_mensual_reciente()},
            "reglas_activas": {g: {"compra": [E_.REGLAS_COMPRA[x]["nombre"] for x in reglas_activas(bt, "compra", g) if x in E_.REGLAS_COMPRA],
                                   "venta": [E_.REGLAS_VENTA[x]["nombre"] for x in reglas_activas(bt, "venta", g) if x in E_.REGLAS_VENTA]}
                               for g in bt["grupos"]},
            "senales_de_compra_con_respaldo_ahora": [
                {"simbolo": c["simbolo"], "grupo": c["grupo"], "precio_compra_punta_vendedora": c["precio_ejec"],
                 "por_que": c["porque"][:2], "mantener_ruedas": c.get("horizonte"), "rendimiento_esperado_neto_pct": round(c["fuerza"], 1)}
                for c in compras[:10]],
            "senales_de_venta_ahora": [{"simbolo": x["simbolo"], "por_que": x["porque"][:2]} for x in senales if x["tipo"] == "VENTA"],
            "estado_universo": estado_universo(preparados, bt),
            "historial_reglas": historial_reglas(bt),
            "argentinas_para_mirar": argentinas_para_mirar(preparados, cfg),
            "balances_proximos": balances_para_bot(set(tenencia) | set(preparados), cfg),
            "medicion": medicion_para_bot(cfg, panel, cotiz, ref, iol),
            "decisiones_alertas": decisiones_para_bot(iol, k),
            "rango_normal_semana": {sim: {k_: v_ for k_, v_ in niveles_precio(sim, a, panel, cfg, k).items()
                                          if k_ in ("minimo", "maximo")} for sim, a in tenencia.items()},
            "plata_disponible": caja,
            "tenencia_torta": {sim: float(a.get("cantidad") or 0) for sim, a in tenencia.items()},
            "notas": ["En acciones argentinas ninguna regla de compra le ganó a los costos en el backtest; en CEDEARs sí las de rebote.",
                      "Tocar el mínimo o máximo del rango no predijo rebote ni techo en el backtest: es información, no señal."],
        })
    except Exception as e:  # noqa: BLE001
        log(f"Foto para el bot: no pude armarla ({e})")

    # ---- piloto automático: opera solo con las señales (si falla, las alertas siguen igual)
    if not (args.dry_run or args.resumen or es_prueba()):
        try:
            import piloto as P
            import telegram as TG

            def _evaluar(sim_, pos_):
                return evaluar_titulo(sim_, preparados[sim_], cotiz.get(sim_), pos_, bt, cfg, ref) if sim_ in preparados else []

            def _avisar(t):
                if TG.activo():
                    TG.texto(t)
                else:
                    mandar_mail("IOL piloto automático", t, solo_mail=True)

            def _noticias(sim_):
                import noticias as N_
                ced = (tenencia.get(sim_) or {}).get("titulo", {}).get("tipo") == "CEDEARS"
                desc = (tenencia.get(sim_) or {}).get("titulo", {}).get("descripcion", "")
                return N_.buscar(sim_, desc, 4, idioma="en" if ced else "es", usar_ia=False)["puntaje"]

            def _preguntar(t, botones):
                if TG.activo():
                    TG.texto(t, botones)


            try:
                _cap = float((caja or {}).get("total") or 0) + float((caja or {}).get("dolares") or 0) * float(ref.mep_hoy() or 0)
                P.entrenar_si_toca(panel, cfg, k, ref=ref, log=log, capital=_cap)
            except Exception as e:  # noqa: BLE001
                log(f"Piloto: no pude entrenar ({e})")
            res_p = P.correr(iol=iol, cfg=cfg, senales=senales + senales_piloto, tenencia=tenencia, cotiz=cotiz, caja=caja, k=k,
                             evaluar=_evaluar, usuario=env("IOL_USER"), clave=env("IOL_PASS"),
                             url_bot=os.environ.get("BOT_URL") or cfg.get("bot_url"),
                             clave_bot=os.environ.get("DIARIO_CLAVE"), avisar=_avisar, preguntar=_preguntar,
                             noticias=_noticias, urgente=lambda t: TG.texto(t, urgente=True) if TG.activo()
                             else mandar_mail("🛑 Piloto automático", t, solo_mail=True), mep=ref.mep_hoy())
            exportar_foto({"piloto": res_p})
            log(f"Piloto ({res_p['modo']}{', pausado' if res_p.get('pausado') else ''}): "
                f"{len(res_p.get('hoy') or [])} órdenes hoy · API de órdenes: {res_p.get('api_ok')}")
        except Exception as e:  # noqa: BLE001
            log(f"Piloto: {e}")

    # ---- la cuenta ahora (para la billetera): el historial diario se escribe a la noche, esto la mantiene al día
    if not (args.dry_run or args.resumen or es_prueba()):
        try:
            import diario as D_
            cartera_ = [a for a in iol.portafolio() if a.get("cantidad")]
            puntas_ = {a["titulo"]["simbolo"]: cotiz.get(a["titulo"]["simbolo"]) or iol.cotizacion(a["titulo"]["simbolo"]) or {}
                       for a in cartera_}
            r_ = D_.calcular(iol, plata_disponible(iol) or {}, cartera_, puntas_, k, ref, cfg)
            exportar_foto({"cuenta_ahora": {"fecha": datetime.now(TZ).date().isoformat(),
                                            "hora": datetime.now(TZ).isoformat(timespec="minutes"),
                                            **{c: round(float(r_[c]), 2) for c in ("aportes", "valor_total", "profit", "realizado",
                                                                                   "comisiones", "valor_cierre", "profit_cierre")},
                                            # caución / dólar / inflación con lo depositado HOY incluido (si no, la billetera
                                            # usaba las de ayer y un depósito de hoy parecía ganarle a todo)
                                            **{c: round(float(v), 2) for c, v in (r_.get("vs") or {}).items()
                                               if c in ("caucion", "dolar", "inflacion") and v is not None}}})
            log(f"Cuenta ahora: {r_['valor_cierre']:,.0f} (ganancia {r_['profit_cierre']:,.0f})")
        except Exception as e:  # noqa: BLE001
            log(f"Cuenta ahora: no pude calcularla ({e})")

    if args.resumen or (not args.dry_run and toca_resumen()):
        import medicion as MD
        med = MD.texto(MD.medir(cfg, panel, cotiz, ref, costo_lado(cfg), iol), largo=True)
        asunto, cuerpo = armar_resumen(cartera, cotiz, bt, seguimiento(iol, cfg, cotiz), cfg, ref, fechas, caja, med)
        if args.dry_run:
            print(asunto, cuerpo, sep="\n")
        else:
            mandar_mail(asunto, cuerpo, solo_mail=True)
            e = _estado()
            e["_resumen"] = str(datetime.now(TZ).date())
            _guardar_estado(e)
            log(f"Aviso enviado: {asunto}")
        if args.resumen:
            return

    if args.dry_run:
        for s in senales:
            contexto_noticias(s, cfg, (tenencia.get(s["simbolo"]) or {}).get("titulo", {}).get("descripcion", ""))
        explicar_con_ia(senales)
        if not senales:
            print("Sin señales con respaldo ahora.")
        por_accion_ = {}
        for x in senales:
            por_accion_.setdefault(x["simbolo"], []).append(x)
        for sim_, g_ in sorted(por_accion_.items(), key=lambda kv: -max(x["fuerza"] for x in kv[1])):
            a_, _ = armar_mail(g_, [], alternativas)
            print("=" * 60, a_, "", armar_telegram(sim_, g_, alternativas), sep="\n")
        return

    # en modo prueba no se toca la memoria de alertas enviadas ni el registro (no ensucia la medición)
    nuevas = senales if es_prueba() else filtrar_nuevas(senales, cfg["no_repetir_por_dias"])
    if not nuevas:
        log(f"{len(senales)} señales, ninguna nueva. Sin mail.")
        return
    if al_mando:  # el piloto ya actuó sobre estas señales y avisó lo que hizo: no se mandan como recomendación
        registrar(nuevas, (caja or {}).get("disponible"))
        log(f"{len(nuevas)} señales nuevas: no se mandan, el piloto automático está al mando.")
        return
    for s in nuevas:
        contexto_noticias(s, cfg, (tenencia.get(s["simbolo"]) or {}).get("titulo", {}).get("descripcion", ""))
    explicar_con_ia(nuevas)
    import medicion as MD
    med_corta = MD.texto(MD.medir(cfg, panel, cotiz, ref, costo_lado(cfg), iol), largo=False)
    seg_v = [x for x in seguimiento(iol, cfg, cotiz) if x.startswith("Ventas")]
    por_accion: dict[str, list[dict]] = {}
    for s in nuevas:
        por_accion.setdefault(s["simbolo"], []).append(s)
    for i, (sim, grupo) in enumerate(sorted(por_accion.items(), key=lambda kv: -max(x["fuerza"] for x in kv[1]))):
        ultimo = i == len(por_accion) - 1
        asunto, cuerpo = armar_mail(grupo, (med_corta + seg_v) if ultimo else [], alternativas)
        try:
            import telegram as TG
            if TG.activo():
                cuerpo = armar_telegram(sim, grupo, alternativas)
        except Exception:  # noqa: BLE001
            _log.debug("ignorado en iol_alertas.py:1655", exc_info=True)
            pass
        mandar_mail(asunto, cuerpo, botones=botones_alerta(sim, grupo[0]))
        log(f"Aviso enviado: {asunto}")
    if not es_prueba():
        registrar(nuevas, (caja or {}).get("disponible"))


def botones_alerta(sim: str, s0: dict) -> list:
    """Solo botones para pedir información: lo que hiciste con la alerta (si compraste, vendiste o no) lo detecta
    solo el sistema cruzando la alerta con tus operaciones reales (decisiones.py)."""
    filas = [[("📊 Cómo viene", f"g:{sim}"), ("📰 Noticias", f"n:{sim}")], [("❓ Qué dice el sistema", f"p:{sim}")]]
    if s0["tipo"] == "COMPRA":
        filas.append([("🔀 Sugerime otra opción", f"o:{sim}")])
    return filas


def simular(cfg: dict) -> None:
    """Manda por Telegram (marcadas [PRUEBA]) una alerta de cada tipo, con precios reales, para verificar que todo
    llegue bien: compra, venta, rotación, depósito, plata de una venta, aviso de precio y la pregunta del diario.
    No guarda nada (ni registro, ni estado): los botones de los mensajes [PRUEBA] tampoco anotan nada."""
    iol = IOL(env("IOL_USER"), env("IOL_PASS"))
    k = costo_lado(cfg)
    caja = plata_disponible(iol) or {"disponible": 0, "total": 0, "efectivo": 0}
    cartera = [a for a in iol.portafolio() if a.get("cantidad")]
    import referencias as RF
    ref = RF.Referencias(iol)
    tenidos = {a["titulo"]["simbolo"] for a in cartera}
    destino = next((s_ for s_ in ("MU", "NVDA", "AMD", "MELI", "KO") if s_ not in tenidos), "SPY")
    qd = iol.cotizacion(destino) or {}
    precio_d = qd.get("ask") or qd.get("ultimo") or 1
    tope = caja["total"] * cfg.get("tamano", {}).get("max_pct_por_titulo", 20) / 100
    n = int(min(caja["disponible"], tope) // (precio_d * (1 + k)))
    compra = {"tipo": "COMPRA", "simbolo": destino, "regla": "simulada", "precio_ejec": precio_d, "horizonte": 60, "fuerza": 3,
              "ultimo": qd.get("ultimo"), "bid": qd.get("bid"), "ask": qd.get("ask"), "rebote": True,
              "monto_sugerido": n * precio_d * (1 + k) if n else 0,
              "porque": ["Señal SIMULADA para probar (no es real): cayó más de 15% en 2 semanas.",
                         "Probada con CEDEARs… En la prueba ciega (datos que no se usaron para elegirla) apareció 30 veces: ganó en el 55%, promedio +2,9% neto."]}
    mandar_mail(titulo_aviso(destino, [compra]), armar_telegram(destino, [compra], {}), botones=botones_alerta(destino, compra))
    log(f"Simulación: compra de {destino}")
    if cartera:
        a = cartera[0]
        sim = a["titulo"]["simbolo"]
        q = iol.cotizacion(sim) or {}
        bid = q.get("bid") or q.get("ultimo") or float(a.get("ultimoPrecio") or 1)
        ppc, cant = float(a["ppc"]), float(a["cantidad"])
        base = {"simbolo": sim, "precio_ejec": bid, "bid": bid, "ask": q.get("ask"), "ultimo": q.get("ultimo"), "horizonte": None,
                "neta": ganancia_neta(bid, ppc, k), "ganancia_plata": cant * (bid * (1 - k) - ppc * (1 + k)),
                "plata_puesta": cant * ppc * (1 + k), "cobrarias": cant * bid * (1 - k), "fuerza": 1,
                "riesgo": f"{sim} podría seguir subiendo después de que la vendas."}
        venta = {**base, "tipo": "VENTA", "regla": "simulada",
                 "porque": [f"Señal SIMULADA para probar (no es real): {sim} perdió su promedio de 200 días."]}
        mandar_mail(titulo_aviso(sim, [venta]), armar_telegram(sim, [venta], {}), botones=botones_alerta(sim, venta))
        rot = {**base, "tipo": "VENTA", "regla": f"rotacion_{destino}", "rotacion": destino,
               "porque": [f"SIMULADA: con lo que cobrás podrías comprar {destino}, que tiene señal de compra."]}
        mandar_mail(titulo_aviso(sim, [rot]), armar_telegram(sim, [rot], {}), botones=botones_alerta(sim, rot))
        mandar_mail(f"🟠 [ATENCIÓN] {sim} en la parte alta: te pagan {plata(bid)}",
                    "Aviso de precio SIMULADO para probar.\n\nMi lectura: si querés asegurar, vendé la mitad y dejá correr el resto.")
        log(f"Simulación: venta, rotación y aviso de precio de {sim}")
        a_v, c_v = armar_mail_deposito(base["cobrarias"], caja, [], cfg, k, ref, [], venta=sim)
        mandar_mail(a_v, c_v)
    a_d, c_d = armar_mail_deposito(50000, caja, [], cfg, k, ref, [])
    mandar_mail(a_d, c_d)
    log("Simulación: depósito y plata de la venta. Listo.")


# ---------------------------------------------------------------- diario de operaciones
# motivos distintos para compras y para ventas ("necesitaba la plata" no tiene sentido si compraste)
MOTIVOS_COMPRA = [[("📈 Señal del sistema", "senal"), ("📰 Una noticia", "noticia")],
                  [("🔮 Corazonada", "corazonada"), ("⚖️ Diversificar", "diversificar")],
                  [("🤷 Otro", "otro")]]
MOTIVOS_VENTA = [[("📈 Señal del sistema", "senal"), ("📰 Una noticia", "noticia")],
                 [("🎯 Llegó a mi objetivo", "objetivo"), ("💸 Necesitaba la plata", "plata")],
                 [("🔮 Corazonada", "corazonada"), ("🤷 Otro", "otro")]]
MOTIVOS_BOTONES = MOTIVOS_COMPRA + MOTIVOS_VENTA  # compatibilidad


def preguntar_motivos(iol, cfg: dict, k: float, sin_guardar: bool) -> list[tuple[str, float]]:
    """Operaciones nuevas: devuelve las ventas (para decirte qué hacer con esa plata). Ya no pregunta el motivo:
    si seguiste una alerta o fue por tu cuenta lo detecta solo decisiones.py."""
    import telegram as TG
    if not TG.activo():
        return []
    e = _estado()
    vistas = set(e.get("_ops_diario", []))
    ventas_nuevas = []
    ops = iol.get(f"/api/v2/operaciones?filtro.estado=terminadas&filtro.fechaDesde={(datetime.now() - timedelta(days=5)).date()}"
                  f"&filtro.fechaHasta={datetime.now().date()}") or []
    primera_vez = "_ops_diario" not in e
    for o in sorted(ops, key=lambda x: x.get("fechaOperada") or ""):
        n = str(o["numero"])
        if n in vistas or not o.get("cantidadOperada"):
            continue
        vistas.add(n)
        if primera_vez:  # la primera vez solo se anotan las que ya existían, sin preguntar
            continue
        compra = o["tipo"].lower().startswith("compra")
        monto = float(o.get("montoOperado") or 0)
        if not compra:
            ventas_nuevas.append((o["simbolo"], monto * (1 - k)))
        # ya no pregunta "¿por qué lo hiciste?": si seguiste una alerta o fue por tu cuenta lo detecta decisiones.py
    if not sin_guardar:
        e["_ops_diario"] = sorted(vistas)[-500:]
        _guardar_estado(e)
    return ventas_nuevas


def decisiones_para_bot(iol, k: float) -> list[dict]:
    try:
        import decisiones as DS
        return DS.para_bot(iol, k)["decisiones"]
    except Exception as e:  # noqa: BLE001
        log(f"Decisiones con las alertas: no pude cruzarlas ({e})")
        return []


def motivos_mes(r: dict, k: float, cfg: dict) -> dict:
    """Por qué compraste cada cosa: lo detecta solo (alerta seguida o por tu cuenta); si antes lo contestaste en los
    botones del diario, vale lo que contestaste."""
    try:
        import decisiones as DS
        auto = DS.cruzar(DS.leer_alertas(), r["ops"], k)[1]
    except Exception as e:  # noqa: BLE001
        log(f"Motivos automáticos: {e}")
        auto = {}
    return {**auto, **motivos_guardados(cfg)}


def motivos_guardados(cfg: dict) -> dict:
    """Lo que contestaste en los botones del diario (lo guarda el bot de Cloudflare)."""
    url, clave = os.environ.get("BOT_URL") or cfg.get("bot_url"), os.environ.get("DIARIO_CLAVE")
    if not url or not clave:
        return {}
    try:
        req = urllib.request.Request(f"{url}/diario", headers={**UA, "X-Clave": clave})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en iol_alertas.py:1793", exc_info=True)
        return {}


# ---------------------------------------------------------------- reglas que no funcionan en la vida real
def revisar_reglas_reales(cfg: dict, panel, cotiz: dict, ref, k: float, iol, sin_guardar: bool) -> list[str]:
    """Con las alertas reales ya cerradas (se cumplió el plazo), si una regla lleva ≥ N y en promedio perdió plata,
    se apaga sola (registro/reglas_apagadas.json) y te avisa. Devuelve líneas para el resumen."""
    import medicion as MD
    m = MD.medir(cfg, panel, cotiz, ref, k, iol)
    if not m:
        return []
    minimo = cfg.get("reglas_reales", {}).get("minimo_cerradas", 10)
    p = BASE / "registro" / "reglas_apagadas.json"
    apagadas = json.loads(p.read_text()) if p.exists() else {}
    por_regla: dict[str, list[float]] = {}
    for o in m["ops"]:
        if o["estado"] == "cerrada":
            por_regla.setdefault(o["regla"], []).append(o["neto"])
    lineas = []
    for regla, netos in sorted(por_regla.items()):
        prom = sum(netos) / len(netos)
        g = sum(1 for x in netos if x > 0)
        lineas.append(f"{regla}: {len(netos)} cerradas, {g} ganadoras, promedio {pct(prom)}")
        if len(netos) >= minimo and prom < 0 and regla not in apagadas and not sin_guardar:
            apagadas[regla] = {"fecha": str(datetime.now(TZ).date()), "cerradas": len(netos), "promedio": round(prom, 2)}
            p.write_text(json.dumps(apagadas, indent=1))
            mandar_mail(f"🟠 [ATENCIÓN] Apagué la regla '{regla}'",
                        f"Con plata real, sus últimas {len(netos)} alertas cerradas dieron en promedio {pct(prom)}.\n\n"
                        "En el backtest funcionaba, pero en la vida real no: la dejo de usar hasta que vuelva a probarse.")
    return lineas


def reglas_apagadas() -> set[str]:
    p = BASE / "registro" / "reglas_apagadas.json"
    return set(json.loads(p.read_text())) if p.exists() else set()


# ---------------------------------------------------------------- freno a operar de más
def _redondo(x: float, arriba: bool) -> float:
    """Redondea a un número 'lindo' según el precio (para niveles fáciles de recordar)."""
    import math as _m
    paso = 1 if x < 50 else 5 if x < 500 else 10 if x < 2000 else 50 if x < 20000 else 100
    return (_m.ceil(x / paso) if arriba else _m.floor(x / paso)) * paso


def niveles_precio(sim: str, a: dict, panel, cfg: dict, k: float) -> dict:
    """Rango NORMAL de la semana para una acción (8 de cada 10 semanas se queda adentro), recalculado
    cada día desde el último cierre con lo que se movió los últimos 3 meses. Más los niveles manuales
    que pongas en config.json → objetivos_precio. Todo en precio que te pagan (punta compradora).
    El backtest mostró que tocar el mínimo/máximo NO predice rebote ni techo: es información, no señal."""
    import numpy as _np
    ppc = float(a["ppc"])
    g = panel[panel.simbolo == sim].sort_values("fecha")
    hoy = datetime.now(TZ).date()
    g = g[g.fecha.dt.date < hoy].tail(61)
    if len(g) > 20:
        r = _np.log(g.c.astype(float)).diff().dropna()
        sig = float(r.std())
        base = float(g.c.iloc[-1])
    else:
        sig, base = 0.03, float(a.get("ultimoPrecio") or ppc)
    ancho = 1.2816 * sig * _np.sqrt(cfg.get("rango", {}).get("ruedas", 5))
    man = cfg.get("objetivos_precio", {}).get(sim, {})
    return {"minimo": _redondo(base * _np.exp(-ancho), False), "maximo": _redondo(base * _np.exp(ancho), True),
            "manual_suba": sorted(man.get("suba", [])), "manual_baja": sorted(man.get("baja", []), reverse=True),
            "ancho_pct": (float(_np.exp(ancho)) - 1) * 100, "base": base,
            "equilibrio": ppc * (1 + k) / (1 - k)}


def avisos_de_precio(tenencia: dict, cotiz: dict, panel, cfg: dict, k: float, sin_guardar: bool, dry: bool) -> None:
    """Avisa cuando lo que te pagan toca el máximo o el mínimo del rango del día (una vez por día),
    o uno de tus niveles manuales (una vez, se rearma si el precio se aleja)."""
    e = _estado()
    hechos = e.get("_niveles", {})
    hoy = str(datetime.now(TZ).date())
    piso = cfg["filtros"]["venta_ganancia_neta_min_pct"]
    for sim, a in tenencia.items():
        q = cotiz.get(sim) or {}
        bid = q.get("bid")
        if not bid:
            continue
        ppc = float(a["ppc"])
        cant = float(a.get("cantidad") or 0)
        nv = niveles_precio(sim, a, panel, cfg, k)
        reg = hechos.get(sim, {})
        if reg.get("dia") != hoy:
            reg = {"dia": hoy, "avisados": [x for x in reg.get("avisados", []) if x.startswith("m")]}
        neta = ganancia_neta(bid, ppc, k)
        en_plata = cant * (bid * (1 - k) - ppc * (1 + k))

        bal = balance_proximo(sim, cfg)
        cuando = _cuando_balance(bal)
        nota_bal = f" Presenta balance {cuando}: si no querés el riesgo del salto, vendé antes." if bal else ""

        def mandar(asunto, L, vender=False):
            if dry:
                print(asunto, "\n".join(L), sep="\n")
            else:
                mandar_mail(asunto, "\n".join(L))
                if vender:
                    registrar_aviso_venta(sim, bid, "aviso_rango")
                log(f"Aviso enviado: {asunto}")

        # máximo del rango: solo si estás en ganancia (tu regla)
        if bid >= nv["maximo"] and neta >= piso and "max" not in reg["avisados"]:
            mandar(f"🟠 [ATENCIÓN] {sim} en la parte alta: te pagan {plata(bid)} · {pct(neta)} ({'+' if en_plata >= 0 else ''}{plata(en_plata)})", [
                f"Hola! Por {sim} te están pagando {plata(bid)}: llegó al máximo de su rango normal de hoy "
                f"({plata(nv['minimo'])} – {plata(nv['maximo'])}).", "",
                f"Si vendés ahora ganás {pct(neta)} neto, unos {plata(en_plata)} ya restadas las comisiones.",
                "Ojo: en el pasado, tocar el máximo del rango no significó que dejara de subir. Te aviso porque "
                "es un buen precio para lo que suele moverse esta acción.", "",
                f"Mi lectura: si querés asegurar, vendé la mitad y dejá correr el resto.{nota_bal}"], vender=True)
            reg["avisados"].append("max")
        # mínimo del rango: informativo
        if bid <= nv["minimo"] and "min" not in reg["avisados"]:
            mandar(f"🟠 [ATENCIÓN] {sim} tocó su mínimo normal: te pagan {plata(bid)}", [
                f"Hola! {sim} bajó hasta el mínimo de su rango normal de hoy ({plata(nv['minimo'])} – {plata(nv['maximo'])}).",
                f"Compraste a {plata(ppc)}: si vendieras ahora quedarías en {pct(neta)} neto.", "",
                "Tampoco es señal de compra: en el pasado, tocar el mínimo no aseguró un rebote.", "",
                ("Mi lectura: mantenela (tu regla: no vender en pérdida) y revisá si pasó algo con la empresa (/noticias)."
                 if neta < 0 else "Mi lectura: mantenela; sigue en ganancia y tocar el mínimo no predijo más caída.")
                + (f" Ojo: presenta balance {cuando}." if bal else "")])
            reg["avisados"].append("min")
        # niveles manuales
        for nivel in nv["manual_suba"]:
            if bid >= nivel and f"ms{nivel}" not in reg["avisados"]:
                mandar(f"🔴 [VENTA] {sim} llegó a tu objetivo: te pagan {plata(bid)} · {pct(neta)}", [
                    f"Hola! Por {sim} ya te pagan {plata(bid)}: llegó a tu objetivo ({plata(nivel)}).",
                    f"Si vendés ahora quedás en {pct(neta)} neto ({plata(en_plata)}).", "",
                    ("Mi lectura: vendé, llegó a lo que te propusiste." if neta >= 0 else
                     "Mi lectura: llegó a tu objetivo pero estás abajo por comisiones: mantenela un poco más.")], vender=neta >= 0)
                reg["avisados"].append(f"ms{nivel}")
        for nivel in nv["manual_baja"]:
            if bid <= nivel and f"mb{nivel}" not in reg["avisados"]:
                mandar(f"🟠 [ATENCIÓN] {sim} bajó a tu nivel de {plata(nivel)}", [
                    f"Hola! {sim} bajó a {plata(bid)} (tu nivel de aviso era {plata(nivel)}).",
                    f"Si vendieras ahora quedarías en {pct(neta)} neto.", "",
                    ("Mi lectura: mantenela (tu regla: no vender en pérdida)." if neta < 0 else
                     "Mi lectura: si este nivel era tu piso, vendé y asegurá lo que queda.")], vender=neta >= 0)
                reg["avisados"].append(f"mb{nivel}")
        reg["avisados"] = [c for c in reg["avisados"] if not c.startswith(("ms", "mb")) or
                           (c.startswith("ms") and bid >= float(c[2:]) * 0.97) or
                           (c.startswith("mb") and bid <= float(c[2:]) * 1.03)]
        hechos[sim] = reg
    for sim in list(hechos):
        if sim not in tenencia:
            hechos.pop(sim)
    if not sin_guardar:
        e["_niveles"] = hechos
        _guardar_estado(e)


def proteger_ganancias(tenencia: dict, cotiz: dict, cfg: dict, k: float, sin_guardar: bool, dry: bool) -> None:
    """Sigue la mejor ganancia neta (a la punta compradora) de cada cosa que tenés. Si llegó a estar bien
    arriba y devolvió una parte importante, avisa MIENTRAS SIGAS EN POSITIVO, para que decidas si asegurarla.
    No es una predicción: es para que no se te escape una ganancia sin darte cuenta."""
    pg = cfg.get("proteccion_ganancia", {})
    if not pg.get("activa", True):
        return
    minimo_pico = pg.get("pico_minimo_pct", 4)          # tiene que haber llegado al menos a +4% neto
    devolucion = pg.get("devolver_pct_del_pico", 40)    # y haber devuelto 40% de esa ganancia
    piso = cfg["filtros"]["venta_ganancia_neta_min_pct"]
    e = _estado()
    picos = e.get("_picos", {})
    for sim, a in tenencia.items():
        q = cotiz.get(sim) or {}
        if not q.get("bid"):
            continue
        ppc = float(a["ppc"])
        neta = ganancia_neta(q["bid"], ppc, k)
        p = picos.get(sim)
        if not p or abs(p.get("ppc", 0) - ppc) > 0.01:  # posición nueva o cambió el precio promedio
            p = {"ppc": ppc, "pico": neta, "bid_pico": q["bid"], "avisado": False}
        if neta > p["pico"]:
            p.update(pico=neta, bid_pico=q["bid"], avisado=False)
        perdido = p["pico"] - neta
        if (p["pico"] >= minimo_pico and not p["avisado"] and neta >= piso
                and perdido >= p["pico"] * devolucion / 100):
            cant = float(a.get("cantidad") or 0)
            hoy_plata = cant * (q["bid"] * (1 - k) - ppc * (1 + k))
            texto = [
                f"Hola! {sim} llegó a dejarte {pct(p['pico'])} neto (te pagaban {plata(p['bid_pico'])}) "
                f"y ahora estás en {pct(neta)} (te pagan {plata(q['bid'])}).",
                "",
                f"Todavía estás en ganancia: si vendés ahora te quedan unos {plata(hoy_plata)} ya restadas las comisiones.",
                "Ya devolviste una parte importante de lo que habías ganado. Nadie sabe si vuelve a subir o sigue bajando.",
                "",
                f"Mi lectura: vendé y asegurá esos {plata(hoy_plata)} antes de que se conviertan en pérdida."
                + (f" Además presenta balance {_cuando_balance(balance_proximo(sim, cfg))}." if balance_proximo(sim, cfg) else ""),
            ]
            asunto = f"🟠 [ATENCIÓN] {sim} devuelve ganancia: {pct(p['pico'])} → {pct(neta)} ({plata(hoy_plata)})"
            if dry:
                print(asunto, "\n".join(texto), sep="\n")
            else:
                mandar_mail(asunto, "\n".join(texto))
                registrar_aviso_venta(sim, q["bid"], "aviso_devuelve_ganancia")
                log(f"Aviso enviado: {asunto}")
            p["avisado"] = True
        picos[sim] = p
    for sim in list(picos):
        if sim not in tenencia:
            picos.pop(sim)
    if not sin_guardar:
        e["_picos"] = picos
        _guardar_estado(e)


def plazos_cumplidos(iol, tenencia: dict, cotiz: dict, cfg: dict, k: float, ref, sin_guardar: bool, dry: bool) -> None:
    """Si compraste algo después de una alerta de compra, avisa cuando se cumple el plazo de esa señal
    (el mismo que se usó en el backtest para medirla)."""
    if not REGISTRO.exists() or not tenencia:
        return
    import diario as D
    alertas = [f for f in csv.DictReader(REGISTRO.open()) if f["tipo"] == "COMPRA" and f.get("horizonte")]
    if not alertas:
        return
    ops = D.operaciones(iol)
    e = _estado()
    avisados = set(e.get("_plazos", []))
    hoy = datetime.now(TZ).date()
    for f in alertas:
        sim = f["simbolo"]
        if sim not in tenencia:
            continue
        dia_alerta = datetime.fromisoformat(f["fecha"]).date()
        compra = next((o for o in ops if o["simbolo"] == sim and o["tipo"] == "compra"
                       and dia_alerta <= o["fecha"].date() <= dia_alerta + timedelta(days=5)), None)
        if not compra or compra["numero"] in avisados:
            continue
        ruedas = sum(1 for i in range((hoy - compra["fecha"].date()).days)
                     if (compra["fecha"].date() + timedelta(days=i + 1)).weekday() < 5)
        h = int(f["horizonte"])
        if ruedas < h:
            continue
        q = cotiz.get(sim) or {}
        if not q.get("bid"):
            continue
        ppc = float(tenencia[sim]["ppc"])
        neta = ganancia_neta(q["bid"], ppc, k)
        L = [f"Hola! Se cumplió el plazo de la señal por la que compraste {sim} el {compra['fecha']:%d/%m} "
             f"({h} ruedas, el mismo plazo con el que se probó la regla).", ""]
        L.append(f"Hoy te pagan {plata(q['bid'])}: {'ganás' if neta >= 0 else 'estás en'} {pct(neta)} neto.")
        if ref:
            import referencias as RF
            L += RF.texto_comparacion(ref.comparar(neta, compra["fecha"].date()))[1:]
        L.append("")
        if neta >= cfg["filtros"]["venta_ganancia_neta_min_pct"]:
            L.append("En el backtest, la estrategia vendía en este momento. Si querés seguir la regla al pie de la letra, "
                     "este es el punto de salida.")
        else:
            L.append("Estás por debajo de tu mínimo de ganancia, así que no te sugiero vender (respetando tu regla). "
                     "La señal ya cumplió su plazo: a partir de acá, la estadística de esa regla no dice nada más.")
        L += ["", "Es un aviso automático, no una recomendación."]
        asunto = f"⏱️ [PLAZO] Se cumplió el plazo de {sim}: {pct(neta)}"
        if dry:
            print(asunto, "\n".join(L), sep="\n")
        else:
            mandar_mail(asunto, "\n".join(L))
            log(f"Aviso enviado: {asunto}")
        avisados.add(compra["numero"])
    if not sin_guardar:
        e["_plazos"] = sorted(avisados)
        _guardar_estado(e)


def freno_en_el_dia(iol, cfg: dict, dry: bool = False) -> None:
    import diario as D
    ops = D.operaciones(iol)
    _, ventas = D.fifo(ops)
    hoy = datetime.now(TZ).date()
    fr = D.freno(ops, ventas, 0.0, cfg)
    fr["avisos"] = [a for a in fr["avisos"] if not a.startswith(("Las comisiones", "Antes de comisiones"))]
    apuradas_hoy = [v for v in fr["apuradas"] if v["fecha"].date() == hoy]
    lim = fr["limite"]
    escalon = fr["ops_hoy"] // lim if lim else 0
    e = _estado()
    marca = e.get("_freno", {})
    if marca.get("fecha") != str(hoy):
        marca = {"fecha": str(hoy), "escalon": 0, "apuradas": []}
    nuevas_apuradas = [v["numero"] for v in apuradas_hoy if v["numero"] not in marca["apuradas"]]
    if escalon <= marca["escalon"] and not nuevas_apuradas:
        return
    L = [f"Hola! Te freno un segundo 🚦 ({datetime.now(TZ):%H:%M})", ""]
    if escalon > marca["escalon"]:
        L.append(f"• Hoy ya hiciste {fr['ops_hoy']} operaciones y pagaste {plata(fr['com_hoy'])} de comisiones.")
    for v in apuradas_hoy:
        if v["numero"] in nuevas_apuradas:
            L.append(f"• Vendiste {v['simbolo']} a los {v['dias']:.0f} días de comprarla: entrar y salir te costó "
                     f"{plata(v['comisiones_ida_vuelta'])} y el resultado fue {plata(v['resultado'])}.")
    L += ["", f"En los últimos 7 días: {fr['ops_semana']} operaciones · comisiones del mes: {plata(fr['com_mes'])}.", "",
          "No es un error ni una prohibición: es un recordatorio. Las señales con respaldo del sistema funcionan "
          "manteniendo 2–3 meses, y cada compra + venta cuesta ~1,3% más el spread. Antes de la próxima operación, "
          "preguntate si tiene una razón con datos o si es impulso.", "",
          "El resumen de las 20:30 te va a mostrar si hoy terminaste ganando o perdiendo."]
    asunto = f"🚦 [FRENO] {fr['ops_hoy']} operaciones hoy y {plata(fr['com_hoy'])} en comisiones" if escalon > marca["escalon"] \
        else "🚦 [FRENO] Vendiste muy rápido"
    if dry:
        print(asunto, "\n".join(L), sep="\n")
        return
    mandar_mail(asunto, "\n".join(L))
    log(f"Aviso enviado: {asunto}")
    marca["escalon"] = max(marca["escalon"], escalon)
    marca["apuradas"] = marca["apuradas"] + nuevas_apuradas
    e["_freno"] = marca
    _guardar_estado(e)


def balances_para_bot(simbolos: set, cfg: dict) -> dict:
    """{símbolo: {'fecha', 'momento'}} de los que presentan balance en los próximos días (para 'Mi lectura')."""
    out = {}
    for sim in sorted(simbolos):
        try:
            b = balance_proximo(sim, cfg)
        except Exception:  # noqa: BLE001
            _log.debug("ignorado en iol_alertas.py:2107", exc_info=True)
            b = None
        if b:
            out[sim] = b
    return out


def solo_graficos(cfg: dict) -> None:
    """Redibuja la torta de la cartera al toque (lo pide el bot cuando ve que compraste o vendiste desde la última)."""
    iol = IOL(env("IOL_USER"), env("IOL_PASS"))
    caja = plata_disponible(iol) or {}
    tipos = set(cfg["tipos_incluidos"])
    cartera = [a for a in iol.portafolio() if a.get("cantidad") and a["titulo"].get("tipo") in tipos]
    abierto = mercado_abierto(cfg, iol)
    guardadas = json.loads((DATOS / "puntas.json").read_text()) if (DATOS / "puntas.json").exists() else {}
    items = []
    for a in cartera:
        sim = a["titulo"]["simbolo"]
        q = iol.cotizacion(sim) or {}
        # con el mercado cerrado, las puntas que quedan no sirven: última punta real del día o último precio
        bid = q.get("bid") if abierto else (guardadas.get(sim) or {}).get("bid")
        bid = bid or q.get("ultimo") or float(a.get("ultimoPrecio") or 0)
        cant = float(a.get("cantidad") or 0)
        # torta contra tu precio promedio de compra, al último precio (como IOL)
        ult = q.get("ultimo") or float(a.get("ultimoPrecio") or 0) or bid
        items.append((sim, cant * ult, cant * float(a["ppc"])))
    items.sort(key=lambda x: -x[1])
    import graficos as G
    (BASE / "bot_imgs").mkdir(exist_ok=True)
    (BASE / "bot_imgs" / "cartera.png").write_bytes(G.grafico_cartera(items, caja.get("disponible", 0)))
    exportar_foto({"tenencia_torta": {a["titulo"]["simbolo"]: float(a["cantidad"]) for a in cartera}})
    log(f"Torta redibujada con {len(items)} títulos.")


def argentinas_para_mirar(preparados: dict, cfg: dict, n: int = 3) -> list[dict]:
    """Acciones argentinas líquidas más castigadas (RSI bajo y lejos de su máximo de 3 meses).
    NO es una señal: en acciones argentinas ninguna regla de compra le ganó a las comisiones. Es para seguir de cerca."""
    out = []
    try:
        minimo = cfg["realismo"]["monto_minimo_diario"]
        for sim, d in preparados.items():
            if d.grupo.iloc[-1] != "acciones" or len(d) < 60:
                continue
            u = d.iloc[-1]
            if not (u.monto20 >= minimo) or u.rsi != u.rsi:  # poco líquida o sin datos
                continue
            out.append({"simbolo": sim, "rsi": round(float(u.rsi)), "caida_3m_pct": round(float(u.dd60) * 100, 1),
                        "vs_sma200_pct": round(float(u.c / u.sma200 - 1) * 100, 1) if u.sma200 == u.sma200 else None,
                        "ultimo": float(u.c), "fecha": str(d.index[-1].date())})
        out.sort(key=lambda x: (x["rsi"], x["caida_3m_pct"]))
    except Exception as e:  # noqa: BLE001
        log(f"Argentinas para mirar: {e}")
    return out[:n]


def historial_reglas(bt: dict) -> list[dict]:
    """Cómo le fue en el backtest a cada regla de compra activa (lo peor entre selección y prueba ciega)."""
    import estrategias as E
    out = []
    try:
        for g in bt["grupos"]:
            for regla, h in reglas_activas(bt, "compra", g).items():
                if regla not in E.REGLAS_COMPRA:
                    continue
                st = bt["grupos"][g]["compra"][regla][h]
                out.append({"grupo": g, "regla": E.REGLAS_COMPRA[regla]["nombre"], "ruedas": h,
                            "gana": round(min(st["sel"]["gana"], st["ciega"]["gana"]) * 100),
                            "media": round(min(st["sel"]["media"], st["ciega"]["media"]) * 100, 1)})
    except Exception as e:  # noqa: BLE001
        log(f"Historial de reglas: {e}")
    return out


def medicion_para_bot(cfg: dict, panel, cotiz: dict, ref, iol) -> list[str]:
    """Cómo vienen las alertas reales (solo si ya hubo alguna; si no, no gasta nada)."""
    reg = BASE / "registro" / "alertas.csv"
    try:
        if not reg.exists() or len(reg.read_text().strip().splitlines()) < 2:
            return []
        import medicion as MD
        return MD.texto(MD.medir(cfg, panel, cotiz, ref, costo_lado(cfg), iol), largo=True)
    except Exception as e:  # noqa: BLE001
        log(f"Medición para el bot: {e}")
        return []


# una señal vale para comprar solo el día que se dispara (config realismo.dias_validez_senal)
VALIDEZ = json.loads((BASE / "config.json").read_text())["realismo"].get("dias_validez_senal", 1)


def estado_universo(preparados: dict, bt: dict) -> dict:
    """Para cada acción/CEDEAR que sigue el sistema: qué reglas probadas se dispararon en los últimos 10 días,
    con su historial en el backtest. Lo usa el bot cuando le preguntás por cualquier título."""
    import estrategias as E
    out = {}
    for sim, d in preparados.items():
        g = d.grupo.iloc[-1]
        info = {"grupo": g}
        for lado, reglas in (("compra", E.REGLAS_COMPRA), ("venta", E.REGLAS_VENTA)):
            activas = {k_: h for k_, h in reglas_activas(bt, lado, g).items() if k_ in reglas}
            if not activas:
                continue
            disp = E.disparos(d.tail(15), {k_: reglas[k_] for k_ in activas})
            hits = []
            for regla in disp.columns:
                f_ = disp[regla].tail(10)
                if f_.any():
                    h = activas[regla]
                    st = bt["grupos"][g][lado][regla][h]
                    ruedas = int(len(f_) - 1 - list(f_.index).index(f_[f_].index[-1]))
                    hits.append({"regla": reglas[regla]["nombre"], "fecha": str(f_[f_].index[-1].date()),
                                 "precio_senal": round(float(d.c.loc[f_[f_].index[-1]]), 2),
                                 "ruedas_desde_la_senal": ruedas,
                                 "vigente_para_comprar": ruedas < VALIDEZ if lado == "compra" else None,
                                 "historial": (f"en el pasado ganó {min(st['sel']['gana'], st['ciega']['gana']) * 100:.0f} de cada 100 "
                                               f"veces, promedio {min(st['sel']['media'], st['ciega']['media']) * 100:+.1f}% neto en {h} ruedas")
                                 if lado == "compra" else "después de esta señal, en el pasado le fue peor que al resto"})
            if hits:
                info[f"senales_{lado}_ultimos_10_dias"] = hits
        out[sim] = info
    return out


# ---------------------------------------------------------------- foto del sistema para el bot de Telegram
def exportar_foto(extra: dict) -> None:
    """Guarda bot_estado.json (lo sube GitHub Actions a la rama bot-estado para que lo lea el bot).
    Se va completando: cada corrida pisa solo las partes que conoce."""
    p = BASE / "bot_estado.json"
    try:
        foto = json.loads(p.read_text()) if p.exists() else {}
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en iol_alertas.py:2237", exc_info=True)
        foto = {}
    foto.update(extra)
    foto["actualizado"] = datetime.now(TZ).isoformat(timespec="minutes")
    p.write_text(json.dumps(foto, ensure_ascii=False, default=str, indent=1))


# ---------------------------------------------------------------- resumen diario (20:30)
def guardar_puntas(cotiz: dict) -> None:
    p = DATOS / "puntas.json"
    viejas = json.loads(p.read_text()) if p.exists() else {}
    for sim, q in cotiz.items():
        if q and q.get("bid"):
            viejas[sim] = {"bid": q["bid"], "ask": q.get("ask"), "hora": q["hora"].isoformat() if q.get("hora") else None}
    p.write_text(json.dumps(viejas, indent=1))


def guardar_historial_noticias(cfg: dict) -> None:
    """Una vez por día: tono de las noticias de TODO el universo (sin IA, para que sea parejo y gratis).
    Con ~60 días de historia, el backtest puede probar si las noticias mejoran las señales."""
    import modelo as M
    import noticias as N
    p = BASE / "registro" / "noticias_historial.csv"
    hoy = str(datetime.now(TZ).date())
    if p.exists() and hoy in p.read_text():
        return
    ced = set(cfg.get("cedears", []))
    universo = sorted(set(cfg["modelo"].get("universo") or M.UNIVERSO_DEFAULT) | ced)
    filas = []
    for sim in universo:
        try:
            nv = N.buscar(sim, "", 2, alias=cfg["noticias"].get("alias", {}).get(sim),
                          idioma="en" if sim in ced else "es", usar_ia=False)
            filas.append([hoy, sim, nv["n"], nv["puntaje"]])
        except Exception:  # noqa: BLE001
            _log.debug("ignorado en iol_alertas.py:2271", exc_info=True)
            continue
    nuevo = not p.exists()
    with p.open("a", newline="") as f:
        w = csv.writer(f)
        if nuevo:
            w.writerow(["fecha", "simbolo", "n", "puntaje"])
        w.writerows(filas)
    log(f"Historial de noticias: guardé {len(filas)} títulos.")


def resumen_diario(cfg: dict, dry: bool = False, solo_mensual: bool = False) -> None:
    import diario as D
    import referencias as RF
    # una sola vez por día: lo disparan GitHub y el bot (de respaldo), y no queremos dos mails
    hoy_txt = str(datetime.now(TZ).date())
    real = not dry and not solo_mensual and not es_prueba()
    previo = str(_estado().get("_diario_enviado") or "")
    # cuenta como mandado solo si salió a la noche (un respaldo de GitHub que llega tarde a la mañana no lo reemplaza)
    if real and previo.startswith(hoy_txt) and len(previo) > 10 and int(previo[11:13]) >= 20:
        log("El resumen diario de hoy ya se mandó. No lo repito.")
        return
    mensual_ya = real and previo.startswith(hoy_txt)  # el mensual del día 1 ya salió hoy
    iol = IOL(env("IOL_USER"), env("IOL_PASS"))
    actualizar_comisiones(iol, cfg)
    k = costo_lado(cfg)
    caja = plata_disponible(iol)
    cartera = [a for a in iol.portafolio() if a.get("cantidad")]
    guardadas = json.loads((DATOS / "puntas.json").read_text()) if (DATOS / "puntas.json").exists() else {}
    puntas = {}
    # Con el mercado cerrado, las puntas que muestra IOL son ofertas viejas que quedaron colgadas (a veces muy por
    # debajo del cierre): NO sirven para valuar. Se usa la última punta real del día (la guardan las revisiones de
    # cada 15 min) y, si no hay, el último precio operado.
    cerrado = not mercado_abierto(cfg, iol)
    for a in cartera:
        sim = a["titulo"]["simbolo"]
        q = iol.cotizacion(sim) or {}
        g = guardadas.get(sim) or {}
        g_hora = datetime.fromisoformat(g["hora"]) if g.get("hora") else None
        g_reciente = g.get("bid") and g_hora and (datetime.now(g_hora.tzinfo) - g_hora).days < 4
        if (cerrado or not q.get("bid")) and g_reciente:
            q = {"bid": g["bid"], "ask": g.get("ask"), "hora": g_hora, "ultimo": q.get("ultimo")}
        elif cerrado:
            q = {**q, "bid": None}  # sin punta real del día: se valúa al último precio
        puntas[sim] = q
    ref = RF.Referencias(iol)
    r = D.calcular(iol, caja, cartera, puntas, k, ref, cfg)
    import balances as B
    r["balances"] = [B.texto(a["titulo"]["simbolo"], b) for a in cartera
                     if (b := balance_proximo(a["titulo"]["simbolo"], cfg))]
    # noticias de lo que tenés (solo si dicen algo: positivas o negativas)
    r["noticias"] = []
    if cfg["noticias"]["activas"]:
        import noticias as N
        for a in cartera:
            sim = a["titulo"]["simbolo"]
            ced = a["titulo"].get("tipo") == "CEDEARS"
            try:
                nv = N.buscar(sim, a["titulo"].get("descripcion", ""), cfg["noticias"]["dias"],
                              alias=cfg["noticias"].get("alias", {}).get(sim), idioma="en" if ced else "es")
            except Exception:  # noqa: BLE001
                _log.debug("ignorado en iol_alertas.py:2331", exc_info=True)
                continue
            if nv["n"] and nv.get("resumen_ia") and abs(nv["puntaje"]) >= 0.35:
                txt = nv["resumen_ia"] + (f" (noticias {nv['periodo']})" if nv.get("periodo") else "")
                r["noticias"].append((sim, "positivas" if nv["puntaje"] > 0 else "negativas", txt))

    # niveles de aviso de cada cosa que tenés (para mostrarlos en una línea)
    r["niveles"] = []
    panel_n = None
    try:
        panel_n = panel_completo(iol, cfg, [a["titulo"]["simbolo"] for a in cartera])
        for a in cartera:
            sim = a["titulo"]["simbolo"]
            nv = niveles_precio(sim, a, panel_n, cfg, k)
            r["niveles"].append((sim, nv))
    except Exception as e:  # noqa: BLE001
        log(f"Niveles: no pude calcularlos ({e})")
    guardar = not (dry or es_prueba())
    if guardar:
        n = D.reconstruir_historia(iol, r, k, ref)
        if n:
            log(f"Resumen diario: reconstruí {n} días anteriores con precios de cierre.")
        anterior = D.guardar_historia(r)
        historia = D.leer_historia()
    else:  # prueba: se arma en memoria sin tocar el registro
        import shutil
        import tempfile
        tmp = Path(tempfile.mkdtemp())
        if (D.REG / "diario.csv").exists():
            shutil.copy(D.REG / "diario.csv", tmp / "diario.csv")
        reg_orig, D.REG = D.REG, tmp
        D.reconstruir_historia(iol, r, k, ref)
        anterior = D.guardar_historia(r)
        historia = D.leer_historia()
        D.REG = reg_orig
    try:
        r["portfolio"] = D.calcular_portfolio(r, anterior, historia)
    except Exception as e:  # noqa: BLE001
        log(f"Valor de la cartera: {e}")
    # proyección del bonsái (la billetera la muestra con el proyector; el resumen mensual la compara con lo real)
    try:
        import proyeccion as PR
        PR.nocturna(cfg, r, historia, panel_n, ref, iol, guardar=guardar, log=log)
    except Exception as e:  # noqa: BLE001
        log(f"Proyección: {e}")
    import consejos as C
    mercado = C.mercado_hoy(iol)
    mercado_txt = C.texto_mercado(mercado)
    spreads = {}
    for sim, q in puntas.items():
        ask = q.get("ask") or (guardadas.get(sim) or {}).get("ask")
        if q.get("bid") and ask:
            spreads[sim] = (ask - q["bid"]) / ((ask + q["bid"]) / 2) * 100
    cons = C.generar(r, cfg, spreads, mercado)
    try:
        import piloto as P_
        r["piloto"] = P_.texto_mail(ref)
    except Exception as e:  # noqa: BLE001
        log(f"Piloto en el mail: {e}")
    asunto, cuerpo = D.armar_mail(r, anterior, ref, cons, mercado_txt)
    try:
        exportar_foto({"resumen_diario": {
            "fecha": str(datetime.now(TZ).date()), "ganancia_realizada_total": round(r["realizado"], 2),
            "cobrarias_si_vendes_todo": round(r["valor_total"], 2), "aportes": round(r["aportes"], 2),
            "comisiones_pagadas": round(r["comisiones"], 2), "vs_caucion": (round(r["valor_total"] - r["vs"]["caucion"], 2)
                                                                             if r.get("vs", {}).get("caucion") else None),
            "consejos": cons, "noticias_de_lo_que_tenes": r.get("noticias", []), "mercado_hoy": mercado_txt,
            "balances_proximos": r.get("balances", [])}})
    except Exception as e:  # noqa: BLE001
        log(f"Foto para el bot: {e}")
    imagenes = {}
    try:
        import graficos as G
        imagenes = {}
        if len(G._habiles(historia)) >= 2:
            imagenes["plata"] = G.grafico_plata(historia[-60:])
        dias_png = G.grafico_dias(historia[-16:], "Tus últimas 3 semanas, día por día")
        if dias_png:
            imagenes["dias"] = dias_png
        if r["ventas"]:
            imagenes["operaciones"] = G.grafico_operaciones(r["ventas"])
        imagenes["acumulado"] = G.grafico_profit(historia)
    except Exception as e:  # noqa: BLE001
        log(f"Gráficos: no pude armarlos ({e}); mando solo texto.")
    if dry and not solo_mensual:
        print(asunto, cuerpo, sep="\n")
        for cid, datos in imagenes.items():
            (DATOS / f"grafico_{cid}.png").write_bytes(datos)
        h = D.html_diario(r, cons, mercado_txt, list(imagenes))
        for cid in imagenes:
            h = h.replace(f"cid:{cid}", f"grafico_{cid}.png")
        (DATOS / "vista_diario.html").write_text(h)
        print("Vista previa: datos/vista_diario.html")
    if not dry and not solo_mensual and not es_prueba() and datetime.now(TZ).weekday() < 5:
        try:
            guardar_historial_noticias(cfg)
        except Exception as e:  # noqa: BLE001
            log(f"Historial de noticias: error ({e})")
    if not dry and not solo_mensual:
        try:  # copias para el bot de Telegram
            (BASE / "bot_imgs").mkdir(exist_ok=True)
            for cid, png in imagenes.items():
                (BASE / "bot_imgs" / f"{cid}.png").write_bytes(png)
        except Exception:  # noqa: BLE001
            _log.debug("ignorado en iol_alertas.py:2427", exc_info=True)
            pass
        try:  # torta de la cartera con los precios del cierre (si no, de noche quedaba la de la última revisión)
            import graficos as G
            items = []
            for a in cartera:
                sim = a["titulo"]["simbolo"]
                cant = float(a.get("cantidad") or 0)
                bid = (puntas.get(sim) or {}).get("bid") or float(a.get("ultimoPrecio") or 0)
                # torta contra tu precio promedio de compra, al último precio (como IOL)
                ult = (puntas.get(sim) or {}).get("ultimo") or float(a.get("ultimoPrecio") or 0) or bid
                items.append((sim, cant * ult, cant * float(a["ppc"])))
            items.sort(key=lambda x: -x[1])
            (BASE / "bot_imgs").mkdir(exist_ok=True)
            (BASE / "bot_imgs" / "cartera.png").write_bytes(G.grafico_cartera(items, (caja or {}).get("disponible", 0)))
            exportar_foto({"tenencia_torta": {a["titulo"]["simbolo"]: float(a.get("cantidad") or 0) for a in cartera}})
        except Exception as e:  # noqa: BLE001
            log(f"Torta para el bot: {e}")
        # la semana hasta hoy (texto y gráfico): la pide el bot con /semana, y los viernes sale sola por Telegram
        png_s = None
        try:
            import graficos as G
            png_s = G.grafico_semana(historia, r.get("posiciones", []))
            if png_s:
                (BASE / "bot_imgs" / "semana.png").write_bytes(png_s)
            a_x, c_x = D.armar_semanal(r, historia, cierre=False)
            exportar_foto({"resumen_semanal": {"fecha": hoy_txt, "titulo": a_x, "texto": c_x}})
        except Exception as e:  # noqa: BLE001
            log(f"Semana para el bot: {e}")
        mandar_mail_html(asunto, cuerpo, D.html_diario(r, cons, mercado_txt, list(imagenes)), imagenes)
        log(f"Aviso enviado: {asunto}")
        if datetime.now(TZ).weekday() == 4:  # viernes
            try:
                a_s, c_s = D.armar_semanal(r, historia)
                if real:
                    import telegram as TG
                    if png_s:
                        try:
                            TG.foto(png_s, a_s)
                        except Exception as e:  # noqa: BLE001
                            log(f"Gráfico semanal: {e}")
                    TG.texto(c_s if png_s else f"{a_s}\n\n{c_s}", resumen=True)
                    log(f"Telegram enviado: {a_s}")
                else:
                    print(a_s, c_s, sep="\n")
            except Exception as e:  # noqa: BLE001
                log(f"Resumen semanal: {e}")
        if real:
            e_ = _estado()
            e_["_diario_enviado"] = datetime.now(TZ).isoformat(timespec="minutes")
            _guardar_estado(e_)

    # ---- resumen mensual: el día 1 (del mes que terminó); con --mensual se puede pedir a mano
    hoy_ = datetime.now(TZ).date()
    if solo_mensual or (hoy_.day == 1 and not mensual_ya):
        ref_mes = hoy_ - timedelta(days=hoy_.day) if hoy_.day <= 3 else hoy_
        lineas_reglas = []
        try:
            panel_m = panel_completo(iol, cfg, [a["titulo"]["simbolo"] for a in cartera])
            lineas_reglas = revisar_reglas_reales(cfg, panel_m, puntas, ref, k, iol, dry or es_prueba())
        except Exception as e:  # noqa: BLE001
            log(f"Reglas reales: {e}")
        lineas_proy = []
        try:  # ¿el bonsái proyectado se cumplió? y se recalibra sola con lo que venció
            import proyeccion as PR
            cal = PR.calibrar(historia, guardar=not (dry or es_prueba()))
            lineas_proy = PR.lineas_mensual(historia, ref_mes.year, ref_mes.month, cal)
        except Exception as e:  # noqa: BLE001
            log(f"Proyección mensual: {e}")
        a_m, c_m, v_m = D.armar_mensual(r, historia, ref_mes.year, ref_mes.month, motivos_mes(r, costo_lado(cfg), cfg), lineas_reglas,
                                        lineas_proy)
        imgs_m = {}
        try:
            import graficos as G
            if v_m:
                imgs_m["operaciones_mes"] = G.grafico_operaciones(
                    v_m, maximo=30, titulo=f"Tus ventas de {D.MESES[ref_mes.month - 1]} (con comisiones)")
            filas_m = [f for f in historia if f["fecha"][:7] == f"{ref_mes.year}-{ref_mes.month:02d}"]
            nombre_m = D.MESES[ref_mes.month - 1]
            previas_m = [f for f in historia if f["fecha"] < f"{ref_mes.year}-{ref_mes.month:02d}"]
            if len(G._habiles(previas_m[-1:] + filas_m)) >= 2:
                imgs_m["plata_mes"] = G.grafico_plata(previas_m[-1:] + filas_m, f"Tu plata en {nombre_m}")
            dias_m = G.grafico_dias(previas_m[-1:] + filas_m, f"Tu cartera en {nombre_m}, día por día")
            if dias_m:
                imgs_m["dias_mes"] = dias_m
            if filas_m:
                imgs_m["acumulado_mes"] = G.grafico_profit(filas_m, f"Ganancia en {nombre_m}: lo vendido y el total")
        except Exception as e:  # noqa: BLE001
            log(f"Gráficos mensuales: no pude armarlos ({e})")
        if dry:
            print("\n" + a_m, c_m, sep="\n")
            for cid, datos in imgs_m.items():
                (DATOS / f"grafico_{cid}.png").write_bytes(datos)
        else:
            res_m = sum(x["resultado"] for x in v_m) if v_m else None
            mandar_mail_html(a_m, c_m, D.html_mensual(c_m, D.MESES[ref_mes.month - 1], res_m, list(imgs_m)), imgs_m)
            log(f"Mail enviado: {a_m}")
            if not es_prueba() and (imgs_m.get("plata_mes") or imgs_m.get("dias_mes")):
                try:  # el gráfico del mes también por Telegram, con el titular (el detalle está en el mail)
                    import telegram as TG
                    TG.foto(imgs_m.get("plata_mes") or imgs_m["dias_mes"], f"🗓️ {a_m}\n\nEl detalle del mes te llegó por mail.")
                    if imgs_m.get("plata_mes") and imgs_m.get("dias_mes"):
                        TG.foto(imgs_m["dias_mes"], "")
                except Exception as e:  # noqa: BLE001
                    log(f"Gráfico mensual por Telegram: {e}")


# ---------------------------------------------------------------- ¿el bot de Telegram anda?
FALLAS_BOT = {
    "ia": "La IA no pudo contestar", "iol": "No pudo entrar a IOL", "demora": "Tardó demasiado y Cloudflare lo cortó",
    "error": "Se rompió contestando", "github": "No pudo arrancar las alertas",
}


def revisar_bot(cfg: dict) -> None:
    """Prueba cada pieza del bot (IOL, IA, memoria, Telegram, Cloudflare) y te avisa POR TELEGRAM qué falla
    (directo a Telegram, sin pasar por el bot: anda aunque el bot esté caído; si Telegram falla, por mail).
    Cada problema se avisa una vez por día, y cuando se arregla te avisa que volvió."""
    url, clave = os.environ.get("BOT_URL") or cfg.get("bot_url"), os.environ.get("DIARIO_CLAVE")
    if not url:
        return
    problemas: dict[str, str] = {}
    try:
        req = urllib.request.Request(f"{url}/salud?completo=1", headers={**UA, "X-Clave": clave or ""})
        with urllib.request.urlopen(req, timeout=40) as r:
            s_ = json.load(r)
        if "problemas" not in s_:  # clave que no coincide: solo se sabe que responde
            log("Chequeo del bot: responde, pero DIARIO_CLAVE no coincide con WEBHOOK_SECRET; no puedo ver el detalle.")
            s_ = {"problemas": [], "fallas_hoy": {}}
        else:
            log(f"Chequeo del bot: {len(s_['problemas'])} problemas en vivo, fallas de hoy: {list(s_.get('fallas_hoy') or {})}")
        for p_ in s_["problemas"]:
            problemas[p_.split(":")[0]] = p_
        for tipo, f in (s_.get("fallas_hoy") or {}).items():
            ya = {"ia": "IA", "iol": "IOL"}.get(tipo) in problemas  # si el chequeo en vivo ya lo dice, no repetir
            por_minuto = "por minuto" in str(f.get("detalle", ""))  # se arregla solo en segundos: no amerita aviso
            if not ya and not por_minuto and (tipo == "github" or f.get("veces", 0) >= 2):  # una falla suelta tampoco
                problemas[f"hoy_{tipo}"] = (f"{FALLAS_BOT.get(tipo, tipo)} {f['veces']} {'vez' if f['veces'] == 1 else 'veces'} hoy. "
                                            f"Última: {f.get('detalle', '')}")
    except urllib.error.HTTPError as e:
        cuerpo = e.read().decode(errors="ignore")[:2000]
        if e.code == 429 or "1027" in cuerpo:
            problemas["cloudflare"] = ("Cloudflare: el bot se quedó sin pedidos del plan gratis por hoy (100.000 por día). "
                                       "Vuelve solo a las 21 (medianoche UTC).")
        elif e.code in (500, 502, 503, 504, 520, 521, 522, 524) or "1101" in cuerpo or "1102" in cuerpo:
            problemas["cloudflare"] = (f"Cloudflare: el bot se cae al arrancar (error {e.code}"
                                       f"{', se pasó del tiempo de procesador del plan gratis' if '1102' in cuerpo else ''}).")
        else:
            problemas["cloudflare"] = f"Cloudflare: el bot contesta con error {e.code}."
    except Exception as e:  # noqa: BLE001
        problemas["cloudflare"] = f"Cloudflare: el bot no responde ({str(e)[:150]})."

    e_ = _estado()
    hoy = str(datetime.now(TZ).date())
    avisados = e_.get("_bot_avisos", {})
    nuevos = {k: v for k, v in problemas.items() if avisados.get(k) != hoy}
    arreglados = [k for k in avisados if k not in problemas and not k.startswith("hoy_")]
    if nuevos:
        mandar_mail("⚠️ El bot de Telegram tiene problemas",
                    "Esto es lo que falla:\n\n" + "\n\n".join(f"• {v}" for v in nuevos.values()) +
                    "\n\nLas alertas y los resúmenes siguen andando (los manda GitHub, no el bot), salvo que diga lo contrario.")
        log("Bot con problemas: " + " | ".join(nuevos.values()))
    elif arreglados:
        mandar_mail("✅ El bot volvió a andar", "Lo que fallaba ya está bien: " +
                    ", ".join({"IA": "la IA", "cloudflare": "Cloudflare", "Memoria de Cloudflare": "la memoria"}.get(k, k) for k in arreglados) + ".")
    e_["_bot_avisos"] = {k: (avisados.get(k) if k not in nuevos else hoy) for k in problemas}
    _guardar_estado(e_)


# ---------------------------------------------------------------- avisos de error
def notificacion_mac(titulo: str, texto: str) -> None:
    """Plan B si no se puede mandar mail: notificación en la Mac."""
    import platform
    import subprocess
    if platform.system() != "Darwin":
        return
    t = texto.replace('"', "'")[:200]
    subprocess.run(["osascript", "-e", f'display notification "{t}" with title "{titulo}" sound name "Basso"'],
                   check=False, capture_output=True)


def clasificar_error(ex: Exception) -> tuple[str, str, str, int]:
    """(clave, título, explicación y qué hacer, cuántas fallas seguidas antes de avisar)"""
    import smtplib as _s
    import urllib.error as ue
    import traceback
    tb = "".join(traceback.format_exception(type(ex), ex, ex.__traceback__))[-1500:]
    if isinstance(ex, _s.SMTPAuthenticationError):
        return ("gmail", "Gmail rechazó la contraseña de aplicación",
                "No puedo mandar mails. Creá una contraseña de aplicación nueva en "
                "myaccount.google.com/apppasswords y pegala en SMTP_PASS del archivo .env.", 1)
    if isinstance(ex, ue.HTTPError) and "/token" in (getattr(ex, "filename", "") or ""):
        return ("login", "No puedo entrar a IOL",
                f"IOL rechazó el usuario o la clave (error {ex.code}). Si cambiaste la clave de IOL, "
                "actualizala en IOL_PASS del archivo .env. Si dice 403, IOL puede estar bloqueando el acceso automático.", 1)
    if isinstance(ex, ue.HTTPError):
        return (f"http{ex.code}", f"IOL respondió con error {ex.code}",
                f"Falló un pedido a la API de IOL ({getattr(ex, 'filename', '')}). Si se repite, puede que IOL haya cambiado algo.\n\n{tb}", 3)
    if isinstance(ex, (ue.URLError, TimeoutError, ConnectionError, OSError)):
        return ("red", "Sin conexión con IOL",
                "No pude conectarme (internet caído o IOL fuera de servicio). "
                "Te aviso porque pasó varias veces seguidas.", 4)
    return (f"bug:{type(ex).__name__}", f"Error inesperado ({type(ex).__name__})",
            f"Algo falló en el programa. Detalle técnico:\n\n{tb}", 2)


def reportar_falla(ex: Exception) -> None:
    clave, titulo, detalle, umbral = clasificar_error(ex)
    e = _estado()
    fallas = e.setdefault("_fallas", {})
    fallas[clave] = fallas.get(clave, 0) + 1
    avisados = e.setdefault("_avisado", {})
    ahora = datetime.now(TZ)
    ultimo = avisados.get(clave)
    reciente = ultimo and (ahora - datetime.fromisoformat(ultimo)).total_seconds() < 6 * 3600
    log(f"ERROR [{clave}] {titulo}: {ex}")
    if fallas[clave] >= umbral and not reciente:
        cuerpo = (f"{titulo}.\n\n{detalle}\n\n"
                  f"Pasó {fallas[clave]} {'vez' if fallas[clave] == 1 else 'veces'} seguidas "
                  f"(última: {ahora:%d/%m %H:%M}). Mientras tanto NO estoy revisando tu cartera.\n"
                  "Cuando vuelva a funcionar te aviso. Si se repite, no te escribo de nuevo por 6 horas.\n\n"
                  f"Registro completo: {BASE / 'alertas.log'}")
        try:
            if clave == "gmail":
                raise RuntimeError("no se puede mandar mail")
            mandar_mail(f"⚠️ IOL alertas: {titulo}", cuerpo, solo_mail=True)
            _telegram(f"⚠️ IOL alertas: {titulo}", cuerpo)
            log("Aviso de error enviado por mail.")
        except Exception:  # noqa: BLE001
            _log.debug("ignorado en iol_alertas.py:2647", exc_info=True)
            notificacion_mac("IOL alertas: " + titulo, detalle)
            log("No pude mandar el mail de error; mostré una notificación en la Mac.")
        avisados[clave] = ahora.isoformat()
        e["_caido_desde"] = e.get("_caido_desde") or ahora.isoformat()
    _guardar_estado(e)


def reportar_ok() -> None:
    e = _estado()
    if e.get("_caido_desde") and e.get("_avisado"):
        try:
            _telegram("✅ IOL alertas: volvió a funcionar", "Ya estoy revisando tu cartera de nuevo.")
            mandar_mail("✅ IOL alertas: volvió a funcionar",
                        f"El sistema volvió a funcionar a las {datetime.now(TZ):%H:%M} del {datetime.now(TZ):%d/%m}. "
                        "Ya estoy revisando tu cartera de nuevo.", solo_mail=True)
            log("Aviso de recuperación enviado.")
        except Exception:  # noqa: BLE001
            _log.debug("ignorado en iol_alertas.py:2664", exc_info=True)
            return
    if e.get("_fallas") or e.get("_caido_desde"):
        for k in ("_fallas", "_avisado", "_caido_desde"):
            e.pop(k, None)
        _guardar_estado(e)


if __name__ == "__main__":
    # IOL_DEBUG=1 muestra también los errores que el programa ignora a propósito (datos que faltan, redes caídas, etc.)
    logging.basicConfig(level=logging.DEBUG if os.environ.get("IOL_DEBUG") else logging.WARNING, format="%(name)s: %(message)s")
    try:
        main()
    except SystemExit as se:
        if se.code not in (0, None):  # falta una variable en .env, etc.
            reportar_falla(RuntimeError(str(se.code)))
            sys.exit(3)
        raise
    except Exception as ex:  # noqa: BLE001
        reportar_falla(ex)
        sys.exit(3)  # 3 = error ya avisado (correr.sh no vuelve a avisar)
    else:
        reportar_ok()
