"""Diagnóstico: qué CEDEARs operan en BYMA y con cuánto volumen (lo usa el workflow en modo cedears-ver)."""
import json
import iol_alertas as A

A.cargar_env(A.BASE / ".env")
iol = A.IOL(A.env("IOL_USER"), A.env("IOL_PASS"))
for ruta in ["/api/v2/Cotizaciones/cedears/argentina/Todos", "/api/v2/Cotizaciones/cedears/todos/argentina",
             "/api/v2/Cotizaciones/CEDEARs/argentina/Todos", "/api/v2/Cotizaciones/cedears/cedears/argentina"]:
    try:
        r = iol.get(ruta)
        t = r.get("titulos", r) if isinstance(r, dict) else r
        print("OK", ruta, len(t))
        if t:
            print(json.dumps(t[0], ensure_ascii=False)[:600])
            top = sorted(t, key=lambda x: -(x.get("volumen") or 0) * (x.get("ultimoPrecio") or 0))[:150]
            print([(x.get("simbolo"), round((x.get("volumen") or 0) * (x.get("ultimoPrecio") or 0) / 1e6, 1)) for x in top])
        break
    except Exception as e:  # noqa: BLE001
        print("NO", ruta, str(e)[:120])
