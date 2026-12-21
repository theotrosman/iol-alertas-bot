"""Pruebas del sistema de alertas (Python). Corren solas en GitHub con cada cambio.
Correr a mano:  python pruebas.py
No tocan IOL, mails ni Telegram: usan datos de ejemplo."""
from __future__ import annotations

import sys
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import diario as D  # noqa: E402
import graficos as G  # noqa: E402
import iol_alertas as A  # noqa: E402

PRUEBAS = []


def prueba(f):
    PRUEBAS.append(f)
    return f


@prueba
def torta_con_muchas_acciones():
    for n in (1, 2, 5, 8):
        items = [(f"T{i}", 10000 + i * 1000, 10500) for i in range(n)]
        png = G.grafico_cartera(items, 5000)
        assert png[:4] == b"\x89PNG", n


@prueba
def lectura_de_alertas():
    hoy = datetime.now(A.TZ).date()
    c = {"tipo": "COMPRA", "precio_ejec": 77900, "porque": ["x: y"], "monto_sugerido": 76405, "horizonte": 60, "fuerza": 3}
    assert A.lectura_alerta(c).startswith("Mi lectura: comprá")
    assert "balance" in A.lectura_alerta({**c, "balance": {"fecha": str(hoy + timedelta(days=2)), "momento": ""}})
    v = {"tipo": "VENTA", "neta": 4.2, "ganancia_plata": 2100, "plata_puesta": 50000, "cobrarias": 52100,
         "porque": ["Perdió su promedio de 200 días: x"], "precio_ejec": 5800, "riesgo": "x"}
    assert A.lectura_alerta(v).startswith("Mi lectura: vendé")
    assert "no vender en pérdida" in A.lectura_alerta({**v, "neta": -2})
    assert "Mi lectura" in A.armar_telegram("YPFD", [v], {})


@prueba
def valor_de_la_cartera_sin_contar_depositos():
    r = {"valor_total": 171500, "profit": -1300, "profit_pct": -1.1, "no_realizado": -2537, "realizado": 1237,
         "valor_cierre": 176000, "profit_cierre": 3200, "ventas": [], "ops": [], "posiciones": []}
    hoy = date.today()
    ayer = {"fecha": str(hoy - timedelta(days=1)), "profit": "-1800", "valor_total": "114000",
            "profit_cierre": "2700", "valor_cierre": "118500"}
    pf = D.calcular_portfolio(r, ayer, [ayer])
    assert round(pf["dia"]) == 500, pf  # 57.000 de depósito NO cuentan como ganancia
    sin_cierre = {"fecha": str(hoy - timedelta(days=1)), "profit": "-1800", "valor_total": "114000", "estimado": ""}
    assert D.calcular_portfolio(r, sin_cierre, [sin_cierre]).get("dia") is None  # no inventa
    assert any("subió" in x for x in D.lineas_portfolio(pf))


@prueba
def resumen_semanal():
    r = {"portfolio": {"semana": 1500, "semana_pct": 1.2, "total": -1300, "total_pct": -1.1}, "ventas": [],
         "ops": [{"fecha": datetime.now()}], "posiciones": [{"simbolo": "GCLA", "valor": 61508, "resultado": -1156, "resultado_pct": -1.8}],
         "profit": -1300, "profit_pct": -1.1}
    a, t = D.armar_semanal(r)
    assert "Tu semana" in a and "subió $1.500" in t and "GCLA" in t


def _historia_ejemplo(dias=12):
    """Cierres de ejemplo en días hábiles (sin sábados ni domingos), terminando hoy."""
    out, d, v = [], date.today(), 200000.0
    while len(out) < dias:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    filas = []
    for i, f in enumerate(sorted(out)):
        v += (-1) ** i * 900 + 150
        filas.append({"fecha": str(f), "aportes": "200000", "valor_total": str(v), "profit": str(v - 200000),
                      "realizado": str(100 * i), "comisiones": "0", "caucion": str(200000 + 60 * i),
                      "dolar": str(200000 - 40 * i), "inflacion": str(200000 + 70 * i), "estimado": "",
                      "valor_cierre": str(v), "profit_cierre": str(v - 200000)})
    return filas


@prueba
def graficos_nuevos_y_mejorados():
    h = _historia_ejemplo()
    pos = [{"simbolo": "AMD", "valor": 90000, "costo": 85000, "resultado": 5000, "resultado_pct": 5.9},
           {"simbolo": "GCLA", "valor": 61508, "costo": 62664, "resultado": -1156, "resultado_pct": -1.8}]
    for png in (G.grafico_plata(h), G.grafico_profit(h), G.grafico_dias(h), G.grafico_semana(h, pos),
                G.grafico_plata(h[:2], "Tu plata en el mes"), G.grafico_semana(h, [])):
        assert png and png[:4] == b"\x89PNG"
    cambios = G.cambios_por_dia(h)
    assert len(cambios) == len(h) - 1 and round(cambios[0][1]) == round(float(h[1]["profit_cierre"]) - float(h[0]["profit_cierre"]))
    assert G.grafico_dias(h[:1]) is None  # con un solo día no hay cambio que mostrar
    # un día sin precio de cierre no inventa un cambio
    hueco = [dict(x) for x in h]
    hueco[3]["profit_cierre"] = hueco[3]["valor_cierre"] = ""
    assert all(c[0] != date.fromisoformat(hueco[3]["fecha"]) for c in G.cambios_por_dia(hueco))
    v = [{"simbolo": "AMD", "fecha": datetime.now(), "resultado": 2300, "resultado_pct": 7.7, "dias": 12}]
    assert G.grafico_operaciones(v)[:4] == b"\x89PNG"
    filas = [(date.today() - timedelta(days=60 - i), 100.0 + i) for i in range(60)]
    assert G.grafico_accion("AMD", filas, 120, 150, 165, 161)[:4] == b"\x89PNG"


@prueba
def resumen_semanal_con_dia_por_dia():
    h = _historia_ejemplo()
    r = {"portfolio": {"total": 1300, "total_pct": 0.6}, "ventas": [], "ops": [], "profit": 1300, "profit_pct": 0.6,
         "valor_total": 201000, "balances": ["AMD presenta balance el martes"],
         "posiciones": [{"simbolo": "AMD", "valor": 90000, "costo": 85000, "resultado": 5000, "resultado_pct": 5.9}]}
    a, t = D.armar_semanal(r, h)
    assert "Tu semana" in a and "🟢 AMD" in t and "de la cuenta" in t and "Lo que viene" in t
    if date.today().weekday() < 5:
        assert "📊 Día por día" in t and "caución" in t
    assert "Buen finde" not in D.armar_semanal(r, h, cierre=False)[1]


@prueba
def resumen_mensual_con_cartera_y_alternativas():
    h = _historia_ejemplo(25)
    hoy = date.today()
    r = {"ventas": [{"fecha": datetime.now(), "simbolo": "AMD", "resultado": 500, "resultado_pct": 3.0, "dias": 10},
                    {"fecha": datetime.now(), "simbolo": "KO", "resultado": -100, "resultado_pct": -1.0, "dias": 5}],
         "ops": []}
    a, t, v = D.armar_mensual(r, h, hoy.year, hoy.month)
    assert "La mejor: AMD" in t and "La peor: KO" in t and len(v) == 2
    if len([f for f in h if f["fecha"][:7] == f"{hoy:%Y-%m}"]) >= 2:
        assert "días arriba" in t and "caución" in t
    html = D.html_mensual(t, "diciembre", 400, ["plata_mes", "operaciones_mes"])
    assert html.index("cid:plata_mes") < html.index("cid:operaciones_mes")


@prueba
def mail_diario_con_tabla_de_lo_que_tenes():
    r = {"valor_total": 200000, "ventas": [], "ops": [], "realizado": 0,
         "posiciones": [{"simbolo": "AMD", "valor": 90000, "costo": 85000, "resultado": 5000, "resultado_pct": 5.9},
                        {"simbolo": "GCLA", "valor": 61508, "costo": 62664, "resultado": -1156, "resultado_pct": -1.8}]}
    t = D.tabla_posiciones(r)
    assert "AMD" in t and "45%" in t and "Total" in t
    html = D.html_diario(r, [], "", ["plata", "operaciones"])
    assert html.index("cid:plata") < html.index("Lo que tenés") < html.index("cid:operaciones")


@prueba
def lo_que_tenes_contra_el_precio_promedio_de_compra():
    """Lo que gana o pierde cada título se mide como en IOL: último precio contra el precio promedio de compra.
    Lo que quedaría en mano si vendés ya (con comisiones y la oferta del comprador) va aparte, en chico."""
    class IOLx:
        def operaciones(self, *a, **k):
            return []
    import diario as D_
    orig = D_.operaciones
    D_.operaciones = lambda iol: []
    try:
        cartera = [{"titulo": {"simbolo": "AAPL"}, "cantidad": 10, "ppc": 1000, "ultimoPrecio": 990}]
        r = D_.calcular(IOLx(), {"efectivo": 0}, cartera, {"AAPL": {"bid": 985}}, 0.006655)
    finally:
        D_.operaciones = orig
    x = r["posiciones"][0]
    assert round(x["res_ppc"]) == -100 and round(x["res_ppc_pct"], 2) == -1.0, x
    assert x["resultado"] < x["res_ppc"]  # en mano es menos: comisiones y punta
    t = D_.tabla_posiciones(r)
    assert "-$100" in t and "Vs. tu compra" in t and "compraste a $1.000 promedio, hoy $990" in t.lower()
    assert "🔴 AAPL: -$100 (-1,0%)" in "\n".join(D_.lineas_posiciones(r))


@prueba
def aviso_de_deposito_con_senales_recientes():
    h = "en el pasado ganó 55 de cada 100 veces, promedio +2.9% neto en 60 ruedas"
    est = {"AMD": {"senales_compra_ultimos_10_dias": [{"regla": "Cayó", "fecha": "2026-11-26", "ruedas_desde_la_senal": 2,
                                                       "vigente_para_comprar": True, "historial": h}]}}
    lineas = A.lineas_recientes(est, {"AMD": {"ask": 10000}}, 57715, 35000, 0.00665)
    assert any("Mi lectura" in x for x in lineas) and any("te entran 3" in x for x in lineas), lineas


@prueba
def no_sugiere_las_que_ya_rebotaron():
    h = "en el pasado ganó 55 de cada 100 veces, promedio +2.9% neto en 60 ruedas"
    est = {"JMIA": {"senales_compra_ultimos_10_dias": [{"regla": "Cayó", "fecha": "2026-11-18", "ruedas_desde_la_senal": 9,
                                                        "vigente_para_comprar": False, "historial": h, "precio_senal": 8000}]}}
    assert A.lineas_recientes(est, {"JMIA": {"ultimo": 10000}}, 57715, 35000, 0.00665) == []


@prueba
def que_hacer_con_la_plata_de_una_venta():
    class R:
        caucion_hoy = 13.5

        def caucion_por_dias(self, d):
            return 1.1
    rec = ["Lo más cerca que hay, según las reglas probadas:", "", "• AMD: ...", "", "Mi lectura: esperá con la plata en caución."]
    a, c = A.armar_mail_deposito(55000, {"disponible": 1472, "total": 185000}, [], {}, 0.00665, R(), rec, venta="VALE")
    assert a.startswith("💰 Vendiste VALE") and "cobraste" in c and "Mi lectura" in c and "se acredita" in c, (a, c)


@prueba
def rotacion_no_es_una_venta():
    r = {"tipo": "VENTA", "rotacion": "MSTR", "simbolo": "GCLA", "neta": 5.0, "ganancia_plata": 3000, "plata_puesta": 60000,
         "cobrarias": 63000, "precio_ejec": 1840, "porque": ["x"], "riesgo": "x"}
    assert A.titulo_aviso("GCLA", [r]).startswith("🔄 [ROTACIÓN]")
    assert A.lectura_alerta(r).startswith("Mi lectura: es opcional")


@prueba
def motivos_segun_compra_o_venta():
    compra = [v for fila in A.MOTIVOS_COMPRA for _, v in fila]
    venta = [v for fila in A.MOTIVOS_VENTA for _, v in fila]
    assert "plata" not in compra and "objetivo" not in compra
    assert "plata" in venta and "objetivo" in venta



@prueba
def meter_sacar_y_volver_a_meter_cuenta_una_sola_vez():
    """Metés 10.000, los sacás y los volvés a meter: pusiste 10.000, no 20.000. Y una venta que se acredita tarde
    (la plata 'sale' y vuelve) no se anota como retiro + depósito. Un retiro que se mantiene sí se anota."""
    estado, anotados = {}, []
    orig = A._estado, A._guardar_estado, A.registrar_deposito, A.log
    A._estado, A._guardar_estado = (lambda: estado), (lambda e: estado.update(e))
    A.registrar_deposito, A.log = (lambda m, f=None: anotados.append(m)), (lambda *_: None)

    class SinOps:
        def get(self, _):
            return []
    try:
        cfg = {"depositos": {"minimo": 5000}, "comisiones": {"comision_pct": 0.5, "derechos_mercado_pct": 0.05, "iva_pct": 21}}

        def correr(efectivo):
            entro = A.detectar_deposito(SinOps(), {"efectivo": efectivo, "total": efectivo}, cfg)
            if entro:
                A.registrar_deposito(entro)  # como hacen premercado() y la revisión
        for efectivo in (0, 10000, 0, 10000):
            correr(efectivo)
        assert sum(anotados) == 10000, anotados
        assert anotados == [10000], anotados  # la salida y la vuelta de lo mismo se cancelan
        # un retiro que no vuelve: queda pendiente y a las 3 horas se anota
        correr(2000)
        assert anotados == [10000] and estado["_caja"]["pendientes"][0]["monto"] == -8000
        estado["_caja"]["pendientes"][0]["fecha"] = (datetime.now(A.TZ) - timedelta(hours=4)).isoformat(timespec="minutes")
        correr(2000)
        assert anotados == [10000, -8000], anotados
        assert estado["_caja"]["pendientes"] == []
    finally:
        A._estado, A._guardar_estado, A.registrar_deposito, A.log = orig


@prueba
def alertas_solo_con_botones_de_informacion():
    def datos(b):
        return [d for fila in b for _, d in fila]
    compra = datos(A.botones_alerta("MU", {"tipo": "COMPRA", "precio_ejec": 1234.5}))
    venta = datos(A.botones_alerta("MU", {"tipo": "VENTA", "precio_ejec": 1234.5}))
    for d in compra + venta:  # nada de "la compré / decidí no / no tengo plata": eso lo detecta solo
        assert d.split(":")[0] in ("g", "n", "p", "o"), d
    assert "o:MU" in compra and "o:MU" not in venta


@prueba
def detecta_solo_que_hiciste_con_cada_alerta():
    import decisiones as DS
    t = datetime(2026, 12, 1, 11, 0)
    alertas = [
        {"fecha": t, "simbolo": "MU", "tipo": "COMPRA", "regla": "r", "precio": 1000, "disponible": 50000},   # la compró
        {"fecha": t, "simbolo": "AMD", "tipo": "COMPRA", "regla": "r", "precio": 80000, "disponible": 50000},  # no le alcanzaba
        {"fecha": t, "simbolo": "KO", "tipo": "COMPRA", "regla": "r", "precio": 1000, "disponible": 50000},   # no la compró
        {"fecha": t, "simbolo": "GCLA", "tipo": "VENTA", "regla": "r", "precio": 1800, "disponible": None},   # la vendió
        {"fecha": t, "simbolo": "YPFD", "tipo": "VENTA", "regla": "r", "precio": 6000, "disponible": None},   # no la vendió
        {"fecha": datetime(2026, 12, 6, 11, 0), "simbolo": "NVDA", "tipo": "COMPRA", "regla": "r", "precio": 1, "disponible": 9},
    ]
    op = lambda n, sim, tipo, dia, precio: {"numero": n, "simbolo": sim, "tipo": tipo, "fecha": datetime(2026, 12, dia, 14, 0),  # noqa: E731
                                            "precio": precio, "cantidad": 1}
    ops = [op("1", "MU", "compra", 2, 1010), op("2", "GCLA", "venta", 1, 1795), op("3", "BBAR", "compra", 3, 7000),
           op("4", "KO", "compra", 20, 900)]  # KO: mucho después de la alerta → por su cuenta
    dec, motivos = DS.cruzar(alertas, ops, 0.0066, ahora=datetime(2026, 12, 7, 12, 0))
    por = {(d["sim"], d["accion"]) for d in dec}
    assert ("MU", "compra") in por and ("AMD", "sin_plata") in por and ("KO", "no_compra") in por, por
    assert ("GCLA", "venta") in por and ("YPFD", "no_venta") in por, por
    assert ("BBAR", "compra_propia") in por and ("KO", "compra_propia") in por, por
    assert not any(d["sim"] == "NVDA" for d in dec), "todavía está en plazo: no se da por no comprada"
    assert next(d for d in dec if d["sim"] == "MU")["precio"] == 1010  # su precio real
    assert motivos["1"]["motivo"] == "senal" and motivos["3"]["motivo"] == "propia"



# ---------------------------------------------------------------- piloto automático (IOL de mentira: nunca opera)
def _piloto_aislado():
    import tempfile
    import piloto as P
    d = Path(tempfile.mkdtemp())
    P.REG, P.BASE = d / "registro", d
    return P


class _BrokerFalso:
    def __init__(self):
        self.ordenes, self.estimadas = [], []

    def estimar(self, *a):
        self.estimadas.append(a)
        return {"amount": 1}

    def ordenar(self, lado, sim, cant, precio, plazo, clave):
        self.ordenes.append((lado, sim, cant, precio, clave))
        return {"order_id": f"X{len(self.ordenes)}", "successful_purchase": True, "messages": []}

    def operaciones_de_hoy(self):
        return [{"order_id": "X1", "status": "completed", "executed": {"qty": 2, "price": 10000}}]


def _correr(P, control, senales, tenencia=None, cotiz=None, caja=None, broker=None, pedidos=(), extra=None, preguntar=None, **kw):
    original = P.leer_control
    P.leer_control = lambda url, clave, defecto: (dict({"pausado": False, "no_comprar": [], "no_vender": []}, **control),
                                                 list(pedidos), True)
    avisos = []
    cfg = {"piloto": {"capital_simulado": 100000, "monto_minimo": 1000, "tope_titulo_pct": 20, "max_compra_por_dia_pct": 40,
                      "venta_min_pct": 0,
                      "avisar_simulado": True, **(extra or {})}}
    try:
        r = P.correr(iol=None, cfg=cfg, senales=senales, tenencia=tenencia or {}, cotiz=cotiz or {}, caja=caja, k=0.0067,
                     usuario="u" if broker else "", clave="c", avisar=avisos.append, broker=broker, preguntar=preguntar, **kw)
    finally:
        P.leer_control = original
    return r, avisos


def _compra(sim, precio, fuerza=5, regla="rebote"):
    return {"tipo": "COMPRA", "simbolo": sim, "precio_ejec": precio, "fuerza": fuerza, "regla": regla, "horizonte": 20}


@prueba
def piloto_simulado_compra_con_topes_y_sin_caucion():
    P = _piloto_aislado()
    r, avisos = _correr(P, {"modo": "simulado"}, [_compra("AMD", 10000), _compra("MU", 3000, fuerza=3)],
                        cotiz={"AMD": {"bid": 9950}, "MU": {"bid": 2990}})
    hoy = r["hoy"]
    assert [o["simbolo"] for o in hoy] == ["AMD", "MU"], hoy
    # 20% de 100.000 por título: AMD a 10.000 + comisión → 1 sola
    assert int(hoy[0]["cantidad"]) == 1 and int(hoy[1]["cantidad"]) == 6, hoy
    assert all("simulado" in a for a in avisos) and not any("cauci" in a.lower() for a in avisos), avisos
    # la misma revisión otra vez el mismo día no repite
    r2, avisos2 = _correr(P, {"modo": "simulado"}, [_compra("AMD", 10000)], cotiz={"AMD": {"bid": 9950}})
    assert len(r2["hoy"]) == 2 and not avisos2, (r2["hoy"], avisos2)


@prueba
def piloto_usa_tus_dolares_y_los_devuelve_en_dolares_solo_ganando():
    P = _piloto_aislado()
    hoy = P.ahora().date().isoformat()
    usd_q = {"AMD": {"ask": 10.0, "bid": 9.9}}
    # simulado: 100.000 pesos ficticios y US$ 200 (los mismos que en la cuenta); MEP 1000 → compra con dólares
    r, avisos = _correr(P, {"modo": "simulado"}, [_compra("AMD", 10000)], cotiz={"AMD": {"bid": 9950}},
                        caja={"dolares": 200}, mep=1000, cotizar_usd=lambda s: usd_q.get(s))
    assert r["hoy"] and int(r["hoy"][0]["cantidad"]) == 5, r["hoy"]  # tope 20% de 300.000 (pesos + dólares al MEP) → 5
    assert any("con dólares" in a for a in avisos), avisos
    assert r["simulado"]["efectivo"] == 100000 and r["simulado"]["efectivo_usd"] < 200, r["simulado"]
    assert r["dolares"]["comprado_en_dolares"]["AMD"]["cantidad"] == 5, r["dolares"]
    assert abs(r["simulado"]["efectivo_usd"] - (200 - 5 * 10 * 1.0067)) < .01, r["simulado"]
    # si el precio en dólares da un MEP muy distinto (poca liquidez), compra en pesos
    P2 = _piloto_aislado()
    r, avisos = _correr(P2, {"modo": "simulado"}, [_compra("AMD", 10000)], cotiz={"AMD": {"bid": 9950}},
                        caja={"dolares": 200}, mep=1000, cotizar_usd=lambda s: {"ask": 12.0, "bid": 11.9})
    assert r["hoy"] and not any("con dólares" in a for a in avisos) and r["simulado"]["efectivo"] < 100000, (r["hoy"], avisos)
    # real: lo comprado con dólares se vende con la especie D, y solo si en dólares también gana lo mínimo
    P3 = _piloto_aislado()
    P3._guardar_lotes_usd({"real": {"AMD": {"cant": 4, "costo_usd": 40.0}}})
    P3._guardar_estado_api({"fecha": hoy, "ok": True})
    ten = {"AMD": {"cantidad": 4, "ppc": 9000, "titulo": {"simbolo": "AMD"}}}
    venta = {"tipo": "VENTA", "simbolo": "AMD", "regla": "take_profit", "precio_ejec": 11000, "fuerza": 20, "neta": 20}
    b = _BrokerFalso()
    # en pesos gana 20% pero en dólares no (el dólar subió): no la vende
    _correr(P3, {"modo": "real"}, [venta], ten, {"AMD": {"bid": 11000}}, {"disponible": 0, "total": 100000, "dolares": 0}, b,
            extra={"venta_min_pct": 5}, mep=1100, cotizar_usd=lambda s: {"bid": 10.1, "ask": 10.2})
    assert not b.ordenes, b.ordenes
    # en dólares también gana: vende las 4 con la especie en dólares
    _correr(P3, {"modo": "real"}, [venta], ten, {"AMD": {"bid": 11000}}, {"disponible": 0, "total": 100000, "dolares": 0}, b,
            extra={"venta_min_pct": 5}, mep=1000, cotizar_usd=lambda s: {"bid": 11.0, "ask": 11.1})
    assert b.ordenes and b.ordenes[0][:4] == ("venta", "AMDD", 4, 11.0), b.ordenes
    assert any(e[1] == "AMDD" for e in b.estimadas), "valida la especie en dólares antes de mandarla"
    assert "AMD" not in P3._leer_lotes_usd().get("real", {})


@prueba
def piloto_nunca_vende_en_perdida_solo():
    P = _piloto_aislado()
    ten = {"VALE": {"cantidad": 24, "ppc": 8991.25, "ultimoPrecio": 8915, "titulo": {"simbolo": "VALE"}}}
    caja = {"disponible": 0, "total": 215000}
    b = _BrokerFalso()
    P._guardar_estado_api({"fecha": P.ahora().date().isoformat(), "ok": True})
    venta_mala = {"tipo": "VENTA", "simbolo": "VALE", "regla": "take_profit", "precio_ejec": 8845, "fuerza": -1.6}
    r, _ = _correr(P, {"modo": "real"}, [venta_mala], ten, {"VALE": {"bid": 8845}}, caja, b)
    assert not b.ordenes, b.ordenes
    venta_buena = dict(venta_mala, precio_ejec=9300, neta=2.1)
    r, avisos = _correr(P, {"modo": "real"}, [venta_buena], ten, {"VALE": {"bid": 9300}}, caja, b)
    assert b.ordenes and b.ordenes[0][:3] == ("venta", "VALE", 24), b.ordenes
    assert any("mandé la orden" in a for a in avisos), avisos


@prueba
def piloto_obedece_pausa_y_no_compres():
    P = _piloto_aislado()
    r, avisos = _correr(P, {"modo": "simulado", "pausado": True}, [_compra("AMD", 10000)], cotiz={"AMD": {"bid": 9950}})
    assert not r["hoy"] and not avisos
    r, avisos = _correr(P, {"modo": "simulado", "no_comprar": ["AMD"]}, [_compra("AMD", 10000), _compra("MU", 3000)],
                        cotiz={"AMD": {"bid": 9950}, "MU": {"bid": 2990}})
    assert [o["simbolo"] for o in r["hoy"]] == ["MU"], r["hoy"]
    r, avisos = _correr(P, {"modo": "apagado"}, [_compra("KO", 2000)])
    assert not r["hoy"] and not avisos


@prueba
def piloto_real_manda_orden_limite_y_sigue_su_estado():
    P = _piloto_aislado()
    b = _BrokerFalso()
    caja = {"disponible": 50000, "total": 200000}
    r, avisos = _correr(P, {"modo": "real"}, [_compra("AMD", 10000)], {}, {"AMD": {"bid": 9950, "ask": 10000}}, caja, b)
    assert b.estimadas, "valida la API con una estimación antes de operar"
    assert b.ordenes == [("compra", "AMD", 3, 10000.0, f"{P.ahora().date().isoformat()}:compra:AMD")], b.ordenes
    assert any("ejecutó" in a for a in avisos), avisos  # el broker falso dice que se completó
    assert r["hoy"][0]["estado"] == "ejecutada", r["hoy"]
    # el pedido explícito tuyo se hace aunque esté pausado (y vende aunque pierda, porque lo pediste vos)
    ten = {"VALE": {"cantidad": 10, "ppc": 9000, "titulo": {"simbolo": "VALE"}}}
    r, avisos = _correr(P, {"modo": "real", "pausado": True}, [], ten, {"VALE": {"bid": 8800}}, caja, b,
                        pedidos=[{"id": "p1", "lado": "venta", "simbolo": "VALE", "cantidad": 4, "acepta": ["perdida"]}])
    assert b.ordenes[-1][:3] == ("venta", "VALE", 4), b.ordenes


@prueba
def piloto_hace_tus_pedidos_del_chat_pero_vuelve_a_chequearlos():
    P = _piloto_aislado()
    hechos = []
    original = P.pedidos_hechos
    P.pedidos_hechos = lambda url, clave, ids: hechos.extend(ids)
    try:
        # simulado: "comprá XROX" (monto elegido por el bot) y después "vendé la mitad", aceptando la pérdida
        r, avisos = _correr(P, {"modo": "simulado"}, [], cotiz={"XROX": {"ask": 910, "bid": 906}},
                            pedidos=[{"id": "a", "lado": "compra", "simbolo": "XROX", "monto": 18000, "modo": "simulado",
                                      "precio_ref": 906}])
        assert [(o["lado"], o["simbolo"], int(o["cantidad"])) for o in r["hoy"]] == [("compra", "XROX", 19)], r["hoy"]
        assert r["simulado"]["posiciones"]["XROX"]["cantidad"] == 19 and hechos == ["a"], (r["simulado"], hechos)
        assert any("pedido tuyo" in a for a in avisos), avisos
        r, avisos = _correr(P, {"modo": "simulado"}, [], cotiz={"XROX": {"ask": 880, "bid": 870}},
                            pedidos=[{"id": "b", "lado": "venta", "simbolo": "XROX", "proporcion": 0.5, "modo": "simulado"}])
        assert not any(o["lado"] == "venta" for o in r["hoy"]), "sin aceptar la pérdida no vende"
        assert any("pérdida" in a for a in avisos) and "b" in hechos, avisos
        r, _ = _correr(P, {"modo": "simulado"}, [], cotiz={"XROX": {"ask": 880, "bid": 870}},
                       pedidos=[{"id": "c", "lado": "venta", "simbolo": "XROX", "proporcion": 0.5, "modo": "simulado",
                                 "acepta": ["perdida"]}])
        assert [(o["lado"], int(o["cantidad"])) for o in r["hoy"] if o["lado"] == "venta"] == [("venta", 9)], r["hoy"]
        # confirmado en simulado y ahora está en real: no opera con tu plata
        b = _BrokerFalso()
        P._guardar_estado_api({"fecha": P.ahora().date().isoformat(), "ok": True})
        r, avisos = _correr(P, {"modo": "real"}, [], {}, {"AMD": {"ask": 10000, "bid": 9900}}, {"disponible": 50000, "total": 200000}, b,
                            pedidos=[{"id": "d", "lado": "compra", "simbolo": "AMD", "monto": 20000, "modo": "simulado"}])
        assert not b.ordenes and any("ahora está en real" in a for a in avisos), (b.ordenes, avisos)
        # el precio se fue más de 5% arriba desde que confirmaste: no compra
        r, avisos = _correr(P, {"modo": "real"}, [], {}, {"AMD": {"ask": 10600, "bid": 10500}}, {"disponible": 50000, "total": 200000}, b,
                            pedidos=[{"id": "e", "lado": "compra", "simbolo": "AMD", "monto": 20000, "modo": "real", "precio_ref": 10000}])
        assert not b.ordenes and any("se movió" in a for a in avisos), avisos
        # con el mercado cerrado (sin precio) espera: no lo da por hecho
        hechos.clear()
        r, avisos = _correr(P, {"modo": "real"}, [], {}, {}, {"disponible": 50000, "total": 200000}, b,
                            pedidos=[{"id": "f", "lado": "compra", "simbolo": "AMD", "monto": 20000, "modo": "real",
                                      "creado": P.ahora().isoformat()}])
        assert not b.ordenes and "f" not in hechos and not avisos, (hechos, avisos)
        # bien: compra en real con orden límite
        r, avisos = _correr(P, {"modo": "real"}, [], {}, {"AMD": {"ask": 10000, "bid": 9900}}, {"disponible": 50000, "total": 200000}, b,
                            pedidos=[{"id": "g", "lado": "compra", "simbolo": "AMD", "cantidad": 2, "modo": "real", "precio_ref": 9950}])
        assert b.ordenes and b.ordenes[0][:4] == ("compra", "AMD", 2, 10000.0), b.ordenes
    finally:
        P.pedidos_hechos = original


@prueba
def piloto_respeta_tus_preferencias_del_chat():
    P = _piloto_aislado()
    # tope tuyo por título: 5% de 100.000 → con AMD a 1.000, 4 (no 19 con el tope normal de 20%)
    r, _ = _correr(P, {"modo": "simulado", "topes": {"AMD": 5}}, [_compra("AMD", 1000)], cotiz={"AMD": {"bid": 995}})
    assert [int(o["cantidad"]) for o in r["hoy"]] == [4], r["hoy"]
    # "no compres más CEDEARs": no compra CEDEARs; "comprá también acciones argentinas": entran las señales de argentinas
    P = _piloto_aislado()
    arg = dict(_compra("GGAL", 5000), grupo="acciones")
    ced = dict(_compra("KO", 2000), grupo="cedears")
    r, _ = _correr(P, {"modo": "simulado"}, [arg, ced], cotiz={"GGAL": {"bid": 4990}, "KO": {"bid": 1990}})
    assert [o["simbolo"] for o in r["hoy"]] == ["KO"], "por defecto solo CEDEARs"
    P = _piloto_aislado()
    r, _ = _correr(P, {"modo": "simulado", "evitar_grupos": ["cedears"], "incluir_grupos": ["acciones"]}, [arg, ced],
                   cotiz={"GGAL": {"bid": 4990}, "KO": {"bid": 1990}})
    assert [o["simbolo"] for o in r["hoy"]] == ["GGAL"], r["hoy"]
    # "pausate hasta el lunes": pausado hasta ese día, ese día vuelve solo
    c = {"modo": "simulado", "pausado": False, "pausado_hasta": "2026-12-21", "topes": {"amd": "10"}}
    assert P.aplicar_preferencias(c, date(2026, 12, 18))["pausado"] is True
    assert P.aplicar_preferencias(c, date(2026, 12, 21))["pausado"] is False
    assert P.aplicar_preferencias(c, date(2026, 12, 18))["topes"] == {"AMD": 10.0}


@prueba
def piloto_usa_las_mejores_reglas_de_argentinas_solo_si_ganaron_en_las_dos_mitades():
    st = lambda n, m: {"n": n, "media": m, "gana": .55, "t": 0.5}
    porh = lambda s, c, es, ec, ok=False: {"sel": st(100, s), "ciega": st(100, c), "exceso_sel": es, "exceso_ciega": ec, "ok": ok}
    bt = {"grupos": {"acciones": {"compra": {
        "entra_sobreventa": {20: porh(-.01, .02, .01, .01), 60: porh(.05, .15, .04, .16), "mejor": None},  # gana en las dos (60)
        "momentum_6m": {60: porh(-.03, -.05, -.04, -.04), "mejor": None},                                 # pierde: afuera
        "ruptura_maximos": {40: porh(.02, -.04, .03, -.04), "mejor": None},                               # solo en una mitad
        "cruce_alcista": {60: porh(.05, .01, .04, .02, ok=True), "mejor": 60}}}}}                       # ya es estricta
    assert A.reglas_relajadas(bt, "acciones", {"min_operaciones": 30, "min_operaciones_ciega": 15}) == {"entra_sobreventa": 60}
    assert A.reglas_relajadas(bt, "acciones", {"min_operaciones": 300, "min_operaciones_ciega": 15}) == {}, "con pocas veces no"
    assert A.reglas_relajadas(bt, "cedears", {}) == {}


@prueba
def piloto_compra_argentinas_y_diversifica_entre_grupos():
    P = _piloto_aislado()
    arg = dict(_compra("GGAL", 5000, fuerza=4, regla="entra_sobreventa"), grupo="acciones", relajada=True)
    ced = dict(_compra("KO", 2000, fuerza=8), grupo="cedears")
    # ya tiene mucho en CEDEARs: aunque la señal del CEDEAR es más fuerte, primero la argentina
    pos = {"AMD": {"cantidad": 40, "ppc": 1000, "valor": 40000, "grupo": "cedears"}}
    o = P.decidir([ced, arg], pos, 60000, 100000, {"modo": "simulado"}, {**P.DEFECTO, "monto_minimo": 1000}, 0.0067,
                  set(), 0, 0, {}, "2026-12-17")
    assert [x["simbolo"] for x in o] == ["GGAL", "KO"] and o[0]["grupo"] == "acciones" and o[0]["relajada"], o
    # sin nada en la cuenta manda la fuerza
    o = P.decidir([arg, ced], {}, 60000, 100000, {"modo": "simulado"}, {**P.DEFECTO, "monto_minimo": 1000}, 0.0067,
                  set(), 0, 0, {}, "2026-12-17")
    assert [x["simbolo"] for x in o] == ["KO", "GGAL"], o
    # en la simulación compra la argentina con el grupo agregado y avisa que es una regla menos probada
    r, avisos = _correr(P, {"modo": "simulado"}, [arg], cotiz={"GGAL": {"bid": 4990}}, extra={"grupos": ["cedears", "acciones"]})
    assert [x["simbolo"] for x in r["hoy"]] == ["GGAL"] and any("menos probada" in a for a in avisos), (r["hoy"], avisos)
    assert P.leer_simulada(P.opciones({}))["posiciones"]["GGAL"]["grupo"] == "acciones"


@prueba
def piloto_sin_poder_leer_tus_ordenes_nunca_usa_plata_real():
    import piloto as P
    c, _, ok = P.leer_control(None, None, "real")
    assert c["modo"] == "simulado" and not ok
    c, _, ok = P.leer_control("http://127.0.0.1:9", "x", "real")
    assert c["modo"] == "simulado" and not ok


@prueba
def piloto_apaga_reglas_que_pierden_de_verdad():
    P = _piloto_aislado()
    reg = [{"lado": "venta", "regla": "rebote", "resultado_pct": v, "estado": "simulada"} for v in (-2, -1, 1, -3, -0.5)]
    assert set(P.reglas_bloqueadas(reg, 5)) == {"rebote"}
    assert not P.reglas_bloqueadas(reg[:4], 5), "con menos de 5 cerradas todavía no se juzga"
    sen = P.decidir([_compra("AMD", 1000, regla="rebote"), _compra("MU", 1000, regla="otra")], {}, 50000, 100000,
                    {"modo": "simulado"}, P.opciones({}) | {"monto_minimo": 1000}, 0.0067, set(), 0, 0, {"rebote": -1.1}, "2026-12-11")
    assert [o["simbolo"] for o in sen] == ["MU"], sen


@prueba
def piloto_orden_a_iol_con_formato_correcto():
    import json as J
    import piloto as P
    vistos = []

    class R:
        def __init__(self, d):
            self.d = d

        def read(self):
            return J.dumps(self.d).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def abrir(req, timeout=30):
        vistos.append(req)
        if req.full_url.endswith("/auth/token"):
            return R({"access_token": "T"})
        return R({"data": {"order_id": "9", "successful_purchase": True}})

    b = P.Broker("u", "c", base="https://x", abrir=abrir)
    r = b.ordenar("compra", "AMD", 3, 10000, "T1", "2026-12-11:compra:AMD")
    req = vistos[-1]
    cuerpo = J.loads(req.data)
    assert r["order_id"] == "9" and req.full_url == "https://x/broker/orders" and req.get_method() == "POST"
    assert cuerpo["order_type"] == "limit" and cuerpo["side"] == "buy" and cuerpo["quantity"] == 3, cuerpo
    assert cuerpo["limit_price"] == 10000 and req.get_header("Content-type") == "application/json", "IOL pide números en JSON"
    assert req.get_header("X-idempotency-key"), "sin clave de idempotencia IOL podría duplicar la orden"
    k1 = req.get_header("X-idempotency-key")
    b.ordenar("compra", "AMD", 3, 10000, "T1", "2026-12-11:compra:AMD")
    assert vistos[-1].get_header("X-idempotency-key") == k1, "el reintento tiene que llevar la misma clave"


@prueba
def piloto_solo_cedears_y_aprende_del_entrenamiento():
    P = _piloto_aislado()
    acc = dict(_compra("YPFD", 5000), grupo="acciones")
    r, _ = _correr(P, {"modo": "simulado"}, [acc, dict(_compra("MU", 3000), grupo="cedears")], cotiz={"MU": {"bid": 2990}})
    assert [o["simbolo"] for o in r["hoy"]] == ["MU"], "en acciones argentinas no compra (perdía en el entrenamiento)"
    P = _piloto_aislado()
    (P.BASE / "datos").mkdir()
    (P.BASE / "datos" / "piloto_entrenamiento.json").write_text('{"fecha": "2026-12-11", "reglas_que_pierden": {"rebote": -2.0}, '
                                                               '"take_profit_elegido": 10, "resultado_pct": 5}')
    r, _ = _correr(P, {"modo": "simulado"}, [_compra("AMD", 1000), _compra("MU", 1000, regla="otra")],
                   cotiz={"AMD": {"bid": 990}, "MU": {"bid": 990}})
    assert [o["simbolo"] for o in r["hoy"]] == ["MU"], r["hoy"]
    assert r["entrenamiento"]["resultado_pct"] == 5


@prueba
def piloto_el_dia_elegido_pregunta_con_boton_y_no_pasa_a_real_solo():
    P = _piloto_aislado()
    b = _BrokerFalso()
    preguntas = []
    ten = {"VALE": {"cantidad": 10, "ppc": 9000, "titulo": {"simbolo": "VALE"}}}
    hoy = P.ahora().date().isoformat()
    args = dict(tenencia=ten, cotiz={"VALE": {"bid": 8800}}, caja={"disponible": 0, "total": 90000}, broker=b,
                extra={"pedir_real_el": hoy}, preguntar=lambda t, bt: preguntas.append((t, bt)))
    r, _ = _correr(P, {"modo": "simulado"}, [], **args)
    assert len(preguntas) == 1 and preguntas[0][1][0][0][1] == "pr:si", preguntas
    assert r["modo"] == "simulado" and not b.ordenes, "pregunta, pero no opera con tu plata hasta que toques el botón"
    _correr(P, {"modo": "simulado"}, [], **args)
    assert len(preguntas) == 1, "pregunta una sola vez"


@prueba
def piloto_entrenamiento_con_el_pasado_nunca_vende_en_perdida():
    import numpy as np
    import pandas as pd
    import piloto_historia as H
    rng = np.random.default_rng(1)
    fechas = pd.bdate_range("2023-01-02", periods=600)
    filas = []
    for i, sim in enumerate(["AAA", "BBB", "CCC", "DDD"]):
        c = 1000 * np.exp(np.cumsum(rng.normal(0.0005, 0.02, len(fechas))))
        filas.append(pd.DataFrame({"fecha": fechas, "simbolo": sim, "o": c * (1 + rng.normal(0, 0.003, len(c))), "h": c * 1.01,
                                   "l": c * 0.99, "c": c, "v": 1e6, "grupo": "cedears"}))
    panel = pd.concat(filas, ignore_index=True)
    cfg = A.json.loads((A.BASE / "config.json").read_text())
    cfg["realismo"]["min_operaciones"] = 5
    e = H.entrenar(panel, cfg, 0.0067)
    assert "error" not in e and e["final"] > 0, e
    assert e["venta_elegida"]["nombre"] in e["estrategias_probadas"] and len(e["estrategias_probadas"]) >= 5
    assert set(e["ajustes"]) == {"tope_titulo_pct", "una_accion_hasta_pct", "max_sector_pct", "venta_min_pct", "promediar_tope_pct", "max_trabado_pct", "tamano_confianza"}, e["ajustes"]
    assert all(x["resultado_pct"] > 0 for x in e["ultimas"]), "el piloto solo cierra operaciones ganando"
    assert H.texto(e) and "sin mirar el futuro" in H.texto(e)[0]


@prueba
def piloto_compra_una_accion_cara_hasta_el_otro_tope():
    P = _piloto_aislado()
    op = P.opciones({}) | {"monto_minimo": 1000}
    d = P.decidir([_compra("AMD", 30000)], {}, 100000, 100000, {"modo": "real"}, op, 0.0, set(), 0, 0, {}, "2026-12-14")
    assert d == [], "una acción de $30.000 en una cuenta de $100.000 pasa el 20%: no compra"
    d = P.decidir([_compra("AMD", 18000)], {}, 100000, 100000, {"modo": "real"}, op, 0.0, set(), 0, 0, {}, "2026-12-14")
    assert d and d[0]["cantidad"] == 1, "$18.000 pasa el 15% pero no el 20%: compra una"
    d = P.decidir([_compra("AMD", 18000)], {}, 100000, 100000, {"modo": "real"}, op | {"una_accion_hasta_pct": 0}, 0.0, set(), 0, 0, {}, "2026-12-14")
    assert d == [], "con la opción apagada, no"


@prueba
def piloto_entrena_con_lo_que_vale_tu_cuenta():
    import pandas as pd
    import piloto_historia as H
    P = _piloto_aislado()
    vistos, orig = [], H.entrenar
    H.entrenar = lambda panel, cfg, k, ref=None: vistos.append(P.opciones(cfg)["capital_entrenamiento"]) or {"error": "x"}
    try:
        panel = pd.DataFrame({"grupo": ["cedears"]})
        P.entrenar_si_toca(panel, {"piloto": {}}, 0.0067, log=lambda *_: None, capital=1_234_567)
        P.entrenar_si_toca(panel, {"piloto": {}}, 0.0067, log=lambda *_: None, capital=None)  # no se pudo leer la cuenta
    finally:
        H.entrenar = orig
    assert vistos == [1_230_000, 250_000], vistos


@prueba
def validacion_por_ventanas_no_mira_el_futuro():
    import warnings
    import numpy as np
    import pandas as pd
    import validacion as V
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    rng = np.random.default_rng(3)
    fechas = pd.bdate_range("2022-01-03", periods=900)
    filas = []
    for i in range(12):
        c = 1000 * np.exp(np.cumsum(rng.normal(0.0003, 0.02, len(fechas))))
        filas.append(pd.DataFrame({"fecha": fechas, "simbolo": f"S{i}", "o": c, "h": c * 1.01, "l": c * 0.99, "c": c,
                                   "v": 1e6, "grupo": "cedears"}))
    panel = pd.concat(filas, ignore_index=True)
    cfg = A.json.loads((A.BASE / "config.json").read_text())
    cfg["realismo"]["min_operaciones"] = 5
    S, _, _ = V.dataset(panel, cfg)
    assert (S.fin > S.fecha).all(), "el resultado de cada señal es posterior a la señal"
    r = V.validar(panel, cfg)
    assert r["bloques"], r
    ds = [b["desde"] for b in r["bloques"]]
    assert ds == sorted(ds) and r["bloques"][-1]["hasta"] <= r["intocable_desde"], "los bloques van en orden y antes del tramo intocable"
    assert isinstance(r["lasso_mejora_al_sistema"], bool) and "Veredicto" in V.texto(r)


@prueba
def piloto_programado_arranca_solo_ese_dia_y_avisa():
    P = _piloto_aislado()
    import json as J
    import urllib.request as U
    hoy = P.ahora().date().isoformat()

    class R:
        def __init__(self, d):
            self.d = d

        def read(self):
            return J.dumps(self.d).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    orig = U.urlopen
    try:
        U.urlopen = lambda req, timeout=20: R({"control": {"modo": "simulado", "real_desde": "2099-01-01"}, "pedidos": []})
        assert P.leer_control("https://bot", "x", "simulado")[0]["modo"] == "simulado", "antes del día, sigue en simulado"
        U.urlopen = lambda req, timeout=20: R({"control": {"modo": "simulado", "real_desde": hoy}, "pedidos": []})
        c, _, ok = P.leer_control("https://bot", "x", "simulado")
        assert ok and c["modo"] == "real" and c["programado"], c
        U.urlopen = lambda req, timeout=20: R({"control": {"modo": "apagado", "real_desde": hoy}, "pedidos": []})
        assert P.leer_control("https://bot", "x", "simulado")[0]["modo"] == "apagado", "si lo apagaste, no arranca"
    finally:
        U.urlopen = orig
    b = _BrokerFalso()
    r, avisos = _correr(P, {"modo": "real", "programado": True, "real_desde": hoy}, [_compra("AMD", 10000)], {},
                        {"AMD": {"bid": 9950, "ask": 10000}}, {"disponible": 50000, "total": 200000}, b)
    assert any("arranqué con tu plata" in a for a in avisos) and b.ordenes, (avisos, b.ordenes)
    _, avisos = _correr(P, {"modo": "real", "programado": True, "real_desde": hoy}, [], {}, {}, {"disponible": 0, "total": 1}, b)
    assert not any("arranqué" in a for a in avisos), "el aviso de arranque sale una sola vez"


@prueba
def piloto_promedia_a_la_baja_solo_si_es_rebote_sin_noticias_malas():
    P = _piloto_aislado()
    op = P.opciones({}) | {"monto_minimo": 1000}
    pos = {"AMD": {"cantidad": 10, "ppc": 1000, "valor": 9000}}  # 9% de la cuenta, compraste a 1000, hoy 900
    reb = dict(_compra("AMD", 900), rebote=True)
    otra = _compra("MU", 1000, fuerza=50)
    d = P.decidir([otra, reb], pos, 50000, 100000, {"modo": "real"}, op, 0.0067, set(), 0, 0, {}, "2026-12-14")
    assert d[0]["simbolo"] == "AMD" and d[0]["motivo"] == "promediar", "promediar va primero aunque otra señal sea más fuerte"
    assert d[0]["ppc_despues"] < 1000 and 9000 + d[0]["monto"] <= 20000 + 1, d[0]
    # con noticias malas, o si la señal no es de rebote, no suma más de lo que está perdiendo
    for s_ in (dict(reb, noticias_malas=True), _compra("AMD", 900)):
        d = P.decidir([s_], pos, 50000, 100000, {"modo": "real"}, op, 0.0067, set(), 0, 0, {}, "2026-12-14")
        assert not d, d
    # correr consulta las noticias solo para lo que tenés abajo
    b = _BrokerFalso()
    ten = {"AMD": {"cantidad": 10, "ppc": 1000, "titulo": {"simbolo": "AMD"}}}
    pedidas = []
    P.leer_control = (lambda o: o)(P.leer_control)
    import piloto as P_
    orig = P_.leer_control
    P_.leer_control = lambda *a: ({"modo": "real", "pausado": False, "no_comprar": [], "no_vender": []}, [], True)
    try:
        avisos = []
        P_.correr(iol=None, cfg={"piloto": {"monto_minimo": 1000}}, senales=[reb], tenencia=ten,
                  cotiz={"AMD": {"bid": 895, "ask": 900}}, caja={"disponible": 50000, "total": 100000}, k=0.0067,
                  usuario="u", clave="c", avisar=avisos.append, broker=b, noticias=lambda s_: pedidas.append(s_) or -0.6)
        assert pedidas == ["AMD"] and not b.ordenes, (pedidas, b.ordenes)
        P_.correr(iol=None, cfg={"piloto": {"monto_minimo": 1000}}, senales=[dict(reb)], tenencia=ten,
                  cotiz={"AMD": {"bid": 895, "ask": 900}}, caja={"disponible": 50000, "total": 100000}, k=0.0067,
                  usuario="u", clave="c", avisar=avisos.append, broker=b, noticias=lambda s_: 0.1)
        assert b.ordenes and b.ordenes[0][:2] == ("compra", "AMD"), b.ordenes
        assert any("promediar a la baja" in a for a in avisos), avisos
    finally:
        P_.leer_control = orig


@prueba
def piloto_diversifica_vendiendo_el_excedente_solo_ganando_y_compra_otras():
    P = _piloto_aislado()
    op = P.opciones({}) | {"monto_minimo": 1000}
    # VALE con ganancia chica (+3,6% neto): con el mínimo de 5% todavía no se vende
    assert not P.ventas_por_diversificar({"VALE": {"cantidad": 24, "ppc": 8991.25}}, {"VALE": {"bid": 9400}}, 0.0067,
                                         24 * 9400 + 26, op)
    op = op | {"venta_min_pct": 1}
    pos = {"VALE": {"cantidad": 24, "ppc": 8991.25, "valor": 24 * 8845}}
    total = 24 * 8845 + 26
    assert not P.ventas_por_diversificar(pos, {"VALE": {"bid": 8845}}, 0.0067, total, op), "en pérdida no vende"
    v = P.ventas_por_diversificar(pos, {"VALE": {"bid": 9400}}, 0.0067, 24 * 9400 + 26, op)
    assert v and v[0]["regla"] == "diversificar" and 0 < v[0]["cantidad"] < 24, v
    resto = 24 - v[0]["cantidad"]
    assert resto * 9400 / (24 * 9400 + 26) <= 0.2 + 1e-9, "queda en 20% o menos"
    d = P.decidir(v, {"VALE": dict(pos["VALE"], valor=24 * 9400)}, 26, 24 * 9400 + 26, {"modo": "real"}, op, 0.0067,
                  set(), 0, 0, {}, "2026-12-14")
    assert d[0]["cantidad"] == v[0]["cantidad"], "vende solo el excedente, no todo"
    # compras: primero lo que no tenés
    d = P.decidir([_compra("AMD", 1000, fuerza=9), _compra("MU", 1000, fuerza=2)], {"AMD": {"cantidad": 1, "ppc": 900, "valor": 1000}},
                  50000, 100000, {"modo": "real"}, op, 0.0067, set(), 0, 0, {}, "2026-12-14")
    assert d[0]["simbolo"] == "MU", d


@prueba
def con_el_piloto_al_mando_no_llegan_recomendaciones_repetidas():
    import os
    import piloto as P_
    orig, prueba_ = P_.leer_control, os.environ.pop("IOL_ALERTAS_PRUEBA", None)
    try:
        for control, ok, esperado in (({"modo": "real", "pausado": False}, True, True),
                                      ({"modo": "real", "pausado": True}, True, False),   # pausado: vuelven las recomendaciones
                                      ({"modo": "simulado", "pausado": False}, True, False),
                                      ({"modo": "real", "pausado": False}, False, False)):  # sin poder leer el bot
            P_.leer_control = lambda *a, c=control, o=ok: (c, [], o)
            assert A.piloto_al_mando({}) is esperado, (control, ok)
    finally:
        P_.leer_control = orig
        if prueba_ is not None:
            os.environ["IOL_ALERTAS_PRUEBA"] = prueba_
    src = (A.BASE / "iol_alertas.py").read_text()
    for llamada in ("avisos_de_precio(tenencia", "proteger_ganancias(tenencia", "plazos_cumplidos(iol", "freno_en_el_dia(iol"):
        i = src.index("        " + llamada if llamada != "freno_en_el_dia(iol" else "freno_en_el_dia(iol, cfg, args")
        assert "if not al_mando" in src[i - 120:i], llamada


@prueba
def piloto_ventas_automaticas_solo_con_5_por_ciento_neto():
    P = _piloto_aislado()
    op = P.opciones({})
    assert op["venta_min_pct"] == 5
    pos = {"AMD": {"cantidad": 10, "ppc": 1000, "valor": 10400}}
    for neta, vende in ((3.9, False), (5.2, True)):
        d = P.decidir([{"tipo": "VENTA", "simbolo": "AMD", "regla": "plazo_cumplido", "precio_ejec": 1040, "neta": neta}],
                      pos, 0, 100000, {"modo": "real"}, op, 0.0067, set(), 0, 0, {}, "2026-12-14")
        assert bool(d) is vende, (neta, d)


@prueba
def piloto_venta_por_partes_cuando_el_entrenamiento_la_elige():
    P = _piloto_aislado()
    op = P.opciones({}) | {"escalonado": True, "tramos": [[10, 0.5], [20, 1.0]], "trailing_pts": 999}
    assert P.tramo({"cantidad": 10, "tramos": 0, "pico": 9}, 9, op) is None, "no llegó al primer tramo"
    assert P.tramo({"cantidad": 10, "tramos": 0, "pico": 11}, 11, op) == (5, "tramo_1")
    assert P.tramo({"cantidad": 5, "tramos": 1, "pico": 15}, 15, op) is None, "el resto espera al +20%"
    assert P.tramo({"cantidad": 5, "tramos": 1, "pico": 21}, 21, op) == (5, "tramo_2")
    op2 = P.opciones({}) | {"escalonado": True, "tramos": [[10, 0.5]], "trailing_pts": 3}
    assert P.tramo({"cantidad": 5, "tramos": 1, "pico": 18}, 14, op2) == (5, "se_dio_vuelta")
    assert P.tramo({"cantidad": 5, "tramos": 1, "pico": 7}, 4, op2) is None, "nunca por debajo del mínimo de 5%"
    # en vivo: con la venta por partes elegida, vende la mitad al +10% y después espera
    (P.BASE / "datos").mkdir()
    (P.BASE / "datos" / "piloto_entrenamiento.json").write_text(
        '{"fecha": "2026-12-11", "venta_elegida": {"nombre": "x", "tipo": "escalonado", "tramos": [[10, 0.5], [20, 1.0]], "trailing_pts": 999}}')
    ten = {"AMD": {"cantidad": 10, "ppc": 1000, "titulo": {"simbolo": "AMD"}}}
    b = _BrokerFalso()
    P._guardar_estado_api({"fecha": P.ahora().date().isoformat(), "ok": True})
    _, avisos = _correr(P, {"modo": "real"}, [], ten, {"AMD": {"bid": 1125}}, {"disponible": 0, "total": 100000}, b)
    assert b.ordenes and b.ordenes[0][:3] == ("venta", "AMD", 5), b.ordenes
    assert any("venta por partes" in a for a in avisos), avisos
    assert P._leer_tramos()["AMD"]["tramos"] == 1


@prueba
def no_molestar_guarda_las_alertas_y_no_las_manda_ni_por_mail():
    import os
    import telegram as TG
    viejo = {k_: os.environ.get(k_) for k_ in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")}
    os.environ.update(TELEGRAM_BOT_TOKEN="x", TELEGRAM_CHAT_ID="1")
    guardadas, orig_g = [], TG.guardar_pendiente
    TG.guardar_pendiente = guardadas.append
    try:
        TG._NO_MOLESTAR = True
        assert TG.activo(), "Telegram sigue 'activo': así mandar_mail NO cae al mail"
        A.mandar_mail("🟢 [COMPRA] Comprar MU", "detalle")   # si cayera al mail, fallaría por falta de SMTP
        TG.texto("resumen de la semana", resumen=True)
        assert guardadas == ["🟢 [COMPRA] Comprar MU\n\ndetalle"], guardadas
    finally:
        TG._NO_MOLESTAR, TG.guardar_pendiente = None, orig_g
        for k_, v_ in viejo.items():
            if v_ is None:
                os.environ.pop(k_, None)
            else:
                os.environ[k_] = v_


@prueba
def piloto_tope_por_sector_y_freno_por_plata_trabada():
    P = _piloto_aislado()
    op = P.opciones({}) | {"monto_minimo": 1000}
    assert P.sector("NVDA") == P.sector("MSFT") == "tecnología" and P.sector("SPY") is None
    # ya tenés 25% en tecnología: NVDA solo puede sumar hasta 30% (5 mil de 100 mil); SPY (índice) no tiene tope de sector
    pos = {"MSFT": {"cantidad": 25, "ppc": 1000, "valor": 25000}}
    d = P.decidir([_compra("NVDA", 1000, fuerza=9), _compra("SPY", 1000, fuerza=1)], pos, 50000, 100000,
                  {"modo": "real"}, op, 0.0067, set(), 0, 0, {}, "2026-12-14")
    nv = next(o for o in d if o["simbolo"] == "NVDA")
    assert nv["monto"] <= 5000 + 1, nv
    assert any(o["simbolo"] == "SPY" and o["cantidad"] >= 9 for o in d), d
    # 60% de la cuenta en algo que pierde 10%: no suma a VALE (ni promediando), pero la plata libre va a MU;
    # si pierde poco (VALE -1%) tampoco suma a VALE (ya pasa el tope por título) y compra MU
    for precio, sims in ((900, ["MU"]), (990, ["MU"])):
        pos = {"VALE": {"cantidad": 60, "ppc": 1000, "valor": 60 * precio}}
        d = P.decidir([dict(_compra("VALE", precio), rebote=True), _compra("MU", 1000)], pos, 40000, 100000,
                      {"modo": "real"}, op | {"promediar_baja_min_pct": 0.5}, 0.0067, set(), 0, 0, {}, "2026-12-14")
        assert [o["simbolo"] for o in d] == sims, (precio, d)


@prueba
def piloto_freno_semanal_se_pausa_solo_y_avisa_aunque_haya_no_molestar():
    from datetime import timedelta as TD
    P = _piloto_aislado()
    hoy = P.ahora().date()
    xs = [{"fecha": (hoy - TD(days=5)).isoformat(), "valor": 100000, "aportes": 0},
          {"fecha": (hoy - TD(days=2)).isoformat(), "valor": 150000, "aportes": 50000},  # depósito: no es ganancia
          {"fecha": hoy.isoformat(), "valor": 138000, "aportes": 50000}]
    assert round(P.caida_semana(xs), 1) == -8.0, P.caida_semana(xs)
    (P.BASE / "datos").mkdir()
    P.REG.mkdir(exist_ok=True)
    (P.REG / "piloto_valor.json").write_text(P.json.dumps({"real": xs[:2]}))
    P.REG.mkdir(exist_ok=True)
    (P.REG / "depositos.csv").write_text("fecha,monto\n2026-12-12T10:00,50000\n")
    pausas, urgentes = [], []
    P.pausar_en_bot = lambda url, clave, motivo: pausas.append(motivo) or True
    b = _BrokerFalso()
    P._guardar_estado_api({"fecha": hoy.isoformat(), "ok": True})
    P.leer_control, orig = (lambda *a: ({"modo": "real", "pausado": False, "no_comprar": [], "no_vender": []}, [], True)), P.leer_control
    try:
        r = P.correr(iol=None, cfg={"piloto": {"monto_minimo": 1000}}, senales=[_compra("MU", 1000)], tenencia={},
                     cotiz={}, caja={"disponible": 50000, "total": 138000}, k=0.0067, usuario="u", clave="c",
                     avisar=lambda t: None, broker=b, urgente=urgentes.append)
    finally:
        P.leer_control = orig
    assert pausas and urgentes and "cayó 8,0%" in urgentes[0], (pausas, urgentes)
    assert not b.ordenes and r["pausado"], "con el freno no compra"


@prueba
def piloto_en_el_mail_diario_con_pesos_dolares_y_comparacion():
    P = _piloto_aislado()
    (P.BASE / "datos").mkdir()
    hoy = P.ahora().date().isoformat()
    xs = [{"fecha": "2026-12-14", "valor": 200000, "aportes": 0, "mep": 1000, "spy": 50000},
          {"fecha": hoy if hoy > "2026-12-14" else "2026-12-15", "valor": 230000, "aportes": 20000, "mep": 1000, "spy": 51000}]
    P.REG.mkdir(exist_ok=True)
    (P.REG / "piloto_valor.json").write_text(P.json.dumps({"real": xs}))
    L = P.texto_mail(None)
    t = "\n".join(L)
    assert "con tu plata" in t and "+$10.000 (+5,0%) sin contar depósitos" in t, t
    assert "US$10" in t and "SPY +2,0%" in t, t


@prueba
def piloto_en_vivo_usa_los_ajustes_del_entrenamiento():
    P = _piloto_aislado()
    (P.BASE / "datos").mkdir()
    # el entrenamiento dice "sin tope por sector": con 25% en tecnología puede comprar NVDA hasta su tope por título
    (P.BASE / "datos" / "piloto_entrenamiento.json").write_text(P.json.dumps(
        {"fecha": "2026-12-11", "ajustes": {"max_sector_pct": 1000}, "cambios": {"max_sector_pct": {"antes": 30, "ahora": 1000}}}))
    ten = {"MSFT": {"cantidad": 25, "ppc": 1000, "titulo": {"simbolo": "MSFT"}}}
    b = _BrokerFalso()
    P._guardar_estado_api({"fecha": P.ahora().date().isoformat(), "ok": True})
    _, avisos = _correr(P, {"modo": "real"}, [_compra("NVDA", 1000)], ten, {"MSFT": {"bid": 1000}, "NVDA": {"ask": 1000}},
                        {"disponible": 50000, "total": 100000}, b, extra={"tope_titulo_pct": 10})
    assert b.ordenes and b.ordenes[0][1] == "NVDA" and b.ordenes[0][2] >= 9, b.ordenes
    assert any("re-entrené" in a and "tope por sector 30% → sin tope" in a for a in avisos), avisos


@prueba
def piloto_guarda_lo_importante_en_el_registro_y_migra_lo_viejo():
    P = _piloto_aislado()
    (P.BASE / "datos").mkdir()
    (P.BASE / "datos" / "piloto_valor.json").write_text('{"real": [{"fecha": "2026-12-14", "valor": 1, "aportes": 0}]}')
    assert P.leer_historia()["real"][0]["valor"] == 1, "lee lo que había en datos/"
    assert (P.REG / "piloto_valor.json").exists() and not (P.BASE / "datos" / "piloto_valor.json").exists()
    P._guardar_estado_api({"x": 1})
    assert (P.REG / "piloto_api.json").exists()


@prueba
def piloto_tamano_segun_confianza():
    P = _piloto_aislado()
    op = P.opciones({}) | {"monto_minimo": 1000, "tope_titulo_pct": 10, "max_compra_por_dia_pct": 100, "tamano_confianza": 1,
                           "max_sector_pct": 1000}
    d = P.decidir([_compra("NVDA", 100, fuerza=15), _compra("KO", 100, fuerza=5)], {}, 100000, 100000,
                  {"modo": "real"}, op, 0.0, set(), 0, 0, {}, "2026-12-14")
    m = {o["simbolo"]: o["monto"] for o in d}
    assert 14000 <= m["NVDA"] <= 15000 and 4900 <= m["KO"] <= 5000, m
    op["tamano_confianza"] = 0
    d = P.decidir([_compra("NVDA", 100, fuerza=15)], {}, 100000, 100000, {"modo": "real"}, op, 0.0, set(), 0, 0, {}, "2026-12-14")
    assert 9900 <= d[0]["monto"] <= 10000, d


@prueba
def piloto_control_en_vivo_achica_y_recupera():
    from datetime import date as D_, timedelta as TD
    P = _piloto_aislado()
    op = P.opciones({})
    ent = {"esperado_semana_pct": 1.0, "desvio_semana_pct": 2.0}  # en 2 semanas: esperado +2%, piso 2 - 2,83 = -0,83%

    def hist(final):
        return [{"fecha": f"d{i}", "valor": 100000 if i < 10 else final, "aportes": 0} for i in range(11)]
    lunes = D_(2026, 12, 14)
    st = P.control_vivo(hist(97000), ent, op, {}, lunes)  # -3%: semana mala 1, todavía no achica
    assert st["semanas_malas"] == 1 and st["factor_tamano"] == 1.0 and "aviso" not in st, st
    assert P.control_vivo(hist(90000), ent, op, st, lunes + TD(days=2)) == st, "una vez por semana"
    st = P.control_vivo(hist(97000), ent, op, st, lunes + TD(days=7))
    assert st["factor_tamano"] == 0.5 and "mitad" in st.pop("aviso"), st
    d = P.decidir([_compra("MU", 100)], {}, 100000, 100000, {"modo": "real"}, op | {"factor_tamano": 0.5, "monto_minimo": 1000},
                  0.0, set(), 0, 0, {}, "2026-12-14")
    assert d and d[0]["monto"] <= 100000 * op["tope_titulo_pct"] / 100 * 0.5, d  # la mitad del tope por título
    st = P.control_vivo(hist(101000), ent, op, st, lunes + TD(days=14))
    assert st["factor_tamano"] == 1.0 and "tamaño completo" in st["aviso"], st


@prueba
def piloto_con_plata_trabada_igual_invierte_la_plata_libre_en_titulos_nuevos():
    """81% de la cuenta en posiciones que pierden (como VALE): no suma a lo que tiene ni promedia, pero la plata que
    depositaste sí la usa en títulos nuevos con señal ("cuando meto saldo, que opere")."""
    P = _piloto_aislado()
    op = P.opciones({}) | {"monto_minimo": 1000}
    pos = {"VALE": {"cantidad": 10, "ppc": 10000, "valor": 81000}}  # -19%: 81% de la cuenta trabada
    reb = dict(_compra("VALE", 8100), rebote=True)
    d = P.decidir([reb, _compra("NVDA", 8865)], pos, 17671, 100000, {"modo": "real"}, op, 0.0067, set(), 0, 0, {}, "2026-12-15")
    assert [o["simbolo"] for o in d] == ["NVDA"], d


@prueba
def proyeccion_del_bonsai_rango_ordenado_y_se_calibra_sola():
    import json
    import tempfile

    import proyeccion as PR
    tmp = Path(tempfile.mkdtemp())
    PR.SNAPS, PR.AJUSTE = tmp / "s.json", tmp / "a.json"
    sn = PR.proyectar(100000, 95000, [{"simbolo": "AAA", "valor": 80000}], None, {"AAA": 5}, 20, 30, None, date(2026, 12, 1))
    for _, _, p10, p50, p90, _ in sn["puntos"]:
        assert p10 < p50 < p90
    assert sn["puntos"][-1][4] - sn["puntos"][-1][2] > sn["puntos"][0][4] - sn["puntos"][0][2]  # más lejos, más incierto
    hist = [{"fecha": str(date(2026, 12, 1) + timedelta(days=i)), "aportes": 95000, "valor_total": v, "valor_cierre": v,
             "profit": v - 95000, "profit_cierre": v - 95000, "caucion": 95000} for i, v in enumerate([100000] + [90000] * 40)]
    sn["caucion"], sn["peso_max"] = 95000, 80
    sim = PR.salud_simulada(hist, sn, 21, n=100)
    assert all(a <= b <= c for a, b, c in sim)
    PR.SNAPS.write_text(json.dumps({"snaps": [sn]}))
    cal = PR.calibrar(hist, hoy=date(2027, 1, 15))
    assert cal["n"] > 0 and cal["despues"]["sesgo_diario"] < 0  # la cuenta cayó: la próxima proyección es menos optimista
    assert PR.leer_ajuste()["ultima"] == "2027-01-15"
    assert any("bonsái" in x for x in PR.lineas_mensual(hist, 2026, 12, cal))


@prueba
def proyeccion_imita_tus_depositos_y_los_suma_al_arbol():
    import proyeccion as PR
    hoy = date(2026, 12, 16)
    # cada día 1 y 15 cargás $20.000 desde hace 4 meses
    movs = [(date(2026, m, d), 20000.0) for m in (8, 9, 10, 11, 12) for d in (1, 15) if date(2026, m, d) <= hoy]
    p = PR.patron_depositos(movs, hoy)
    assert 25000 < p["por_mes"] < 40000, p  # ~40k por mes, creído a medias con 4 meses de historia
    dias = [date.fromisoformat(e[1]).day for e in p["eventos"]]
    assert sum(d <= 5 or 13 <= d <= 19 for d in dias) >= len(dias) * .7, dias  # cerca de los días de siempre
    assert PR.patron_depositos([], hoy)["eventos"] == []
    assert PR.patron_depositos([(date(2026, 12, 1), 5000.0), (date(2026, 12, 2), -9000.0)], hoy)["eventos"] == []
    sn = PR.proyectar(100000, 100000, [], None, {}, 20, 0, None, hoy)
    sn.update({"caucion": 100000, "peso_max": None})
    sin = PR.salud_simulada([], sn, 63, n=50)
    sn["depositos"] = p
    con = PR.salud_simulada([], sn, 63, n=50)
    assert len(con) == len(sin) == 64

if __name__ == "__main__":
    fallas = 0
    for f in PRUEBAS:
        try:
            f()
            print(f"ok   {f.__name__}")
        except Exception:  # noqa: BLE001
            fallas += 1
            print(f"FALLA {f.__name__}")
            traceback.print_exc()
    print(f"\n{len(PRUEBAS) - fallas} de {len(PRUEBAS)} pruebas bien")
    sys.exit(1 if fallas else 0)
