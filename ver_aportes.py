"""Diagnóstico: de dónde sale "la plata que metiste" (lo usa el workflow en modo aportes-ver).
Imprime cada operación con su efecto en la caja, las cuentas de IOL y la cuenta final, para revisar a mano."""
import json
from collections import Counter

import diario as D
import iol_alertas as A
import referencias as RF

A.cargar_env(A.BASE / ".env")
cfg = json.loads((A.BASE / "config.json").read_text())
iol = A.IOL(A.env("IOL_USER"), A.env("IOL_PASS"))
k = A.costo_lado(cfg)

print("== Cuentas de IOL (estadocuenta)")
e = iol.get("/api/v2/estadocuenta")
for c in e.get("cuentas", []):
    print(c.get("tipo"), "total", c.get("total"), "disponible", c.get("disponible"),
          [{x_: s.get(x_) for x_ in ("liquidacion", "saldo", "comprometido", "disponible", "disponibleOperar")}
           for s in c.get("saldos") or []])
print("otros campos:", {x_: v for x_, v in e.items() if x_ != "cuentas"})

crudas = iol.get("/api/v2/operaciones?filtro.estado=terminadas&filtro.fechaDesde=2010-01-01"
                 f"&filtro.fechaHasta={A.datetime.now().date()}") or []
print("\n== Tipos de operación:", Counter(o.get("tipo") for o in crudas))
print("campos de una operación:", sorted(crudas[0].keys()) if crudas else None)
todas = iol.get("/api/v2/operaciones?filtro.fechaDesde=2010-01-01"
                f"&filtro.fechaHasta={A.datetime.now().date()}") or []
print("estados (todas):", Counter(o.get("estado") for o in todas))

caja = A.plata_disponible(iol)
ref = RF.Referencias(iol)
mep = ref.mep_hoy()
ops = D.ops_en_pesos(D.operaciones(iol), ref, mep)
print(f"\n== Operaciones ({len(ops)}), en pesos (las de dólares, al MEP de ese día)")
acum = 0.0
for o in ops:
    efecto = (o["monto"] + o["aranceles"]) if o["tipo"] == "compra" else -(o["monto"] - o["aranceles"])
    acum += efecto
    print(f"{o['fecha']:%Y-%m-%d %H:%M} {o['tipo']:6} {o.get('simbolo_original', o['simbolo']):7} cant {o['cantidad']:>10} "
          f"precio {o['precio']:>12.2f} monto {o['monto']:>12.2f} aranceles {o['aranceles']:>8.2f} "
          f"→ gastado neto acumulado {acum:>12.2f}")
dol = caja.get("dolares") or 0
print(f"\nEfectivo en pesos: {caja.get('efectivo'):.2f} | dólares: {dol} × MEP {mep} = {dol * (mep or 0):.2f}")
print(f"Plata que metiste = efectivo {caja.get('efectivo') + dol * (mep or 0):.2f} + gastado neto {acum:.2f} "
      f"= {caja.get('efectivo') + dol * (mep or 0) + acum:.2f}")
print("Depósitos/retiros detectados:", D.depositos_registrados())
