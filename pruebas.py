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
