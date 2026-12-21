"""Arma wallet/index.html: tu billetera con TODO el historial (cuenta día por día, depósitos, señales, piloto…),
cifrada para que solo se abra con tu usuario y contraseña. Vercel sirve la carpeta wallet/ tal cual.

Cómo está protegida (la contraseña y el PIN no se guardan en ningún lado, ni en el repo ni en GitHub):
  · Una sola vez, en tu compu:  python wallet.py --crear-llave   y después   python wallet.py --registrar
    Crea un par de llaves: la pública (solo sirve para CERRAR) y la privada, cerrada con una llave al azar que solo
    tiene tu bot de Cloudflare. El bot la entrega si le das usuario y contraseña o el PIN (máximo 3 intentos fallidos
    por hora cada uno). Sin el bot el archivo es ilegible y no se pueden probar contraseñas por fuerza bruta.
  · Cada día GitHub corre  python wallet.py : mete los datos en un sobre AES-256-GCM con una llave nueva y cierra esa
    llave con la pública (RSA-OAEP). Puede cerrar, pero no abrir.
"""
from __future__ import annotations

import logging

import argparse
import base64
import csv
import getpass
import gzip
import hashlib
import json
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path

_log = logging.getLogger(__name__)

BASE = Path(__file__).resolve().parent
REG = BASE / "registro"
SALIDA = BASE / "wallet"
LLAVE = SALIDA / "llave.json"
PLANTILLA = BASE / "wallet_plantilla.html"


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


# ------------------------------------------------------------------ llaves
REGISTRO = BASE / "datos" / "wallet_registro.json"  # local, nunca se sube (datos/ está en .gitignore)


def _servidor() -> str:
    return (os.environ.get("BOT_URL") or json.loads((BASE / "config.json").read_text())["bot_url"]).rstrip("/")


def crear_llave(usuario: str, clave: str, pin: str) -> None:
    """La llave privada queda cerrada con una llave al azar (K) que solo tiene tu bot de Cloudflare. El bot entrega K
    si le das el usuario y la contraseña o el PIN, con máximo 3 intentos fallidos por hora. Sin el bot, el archivo no se
    puede abrir ni probar contraseñas por fuerza bruta."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    assert re.fullmatch(r"\d{6}", pin), "el PIN tiene que tener 6 dígitos"
    priv = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    der = priv.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())
    pub = priv.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    k, iv = os.urandom(32), os.urandom(12)
    SALIDA.mkdir(exist_ok=True)
    LLAVE.write_text(json.dumps({"version": 2, "iv": _b64(iv), "privada": _b64(AESGCM(k).encrypt(iv, der, None)),
                                 "publica": _b64(pub), "servidor": _servidor()}, indent=1))
    s1, s2 = os.urandom(16), os.urandom(16)
    datos = json.dumps({"k": _b64(k), "clave_sal": _b64(s1),
                        "clave_hash": hashlib.sha256(s1 + f"{usuario}\n{clave}".encode()).hexdigest(),
                        "pin_sal": _b64(s2), "pin_hash": hashlib.sha256(s2 + pin.encode()).hexdigest(),
                        "fecha": datetime.now().astimezone().isoformat()})
    firma = priv.sign(datos.encode(), padding.PSS(padding.MGF1(hashes.SHA256()), 32), hashes.SHA256())
    REGISTRO.parent.mkdir(exist_ok=True)
    REGISTRO.write_text(json.dumps({"datos": datos, "firma": _b64(firma)}))
    os.chmod(REGISTRO, 0o600)


def registrar() -> None:
    """Le manda al bot la llave K y las huellas de la contraseña y el PIN, firmado con la llave de la billetera
    (el bot solo acepta lo que firma esa llave). Se corre después de publicar el bot con la llave pública."""
    import urllib.request
    req = urllib.request.Request(_servidor() + "/wallet/registrar", data=REGISTRO.read_bytes(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "iol-alertas"})
    print(urllib.request.urlopen(req, timeout=30).read().decode())
    REGISTRO.unlink()


def cifrar(datos: dict) -> dict:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    ll = json.loads(LLAVE.read_text())
    pub = serialization.load_der_public_key(base64.b64decode(ll["publica"]))
    dk, iv = AESGCM.generate_key(256), os.urandom(12)
    plano = gzip.compress(json.dumps(datos, ensure_ascii=False, separators=(",", ":")).encode(), mtime=0)
    cerrada = pub.encrypt(dk, padding.OAEP(padding.MGF1(hashes.SHA256()), hashes.SHA256(), None))
    return {"servidor": ll["servidor"], "llave": {k_: ll[k_] for k_ in ("version", "iv", "privada")},
            "sobre": {"llave": _b64(cerrada), "iv": _b64(iv), "datos": _b64(AESGCM(dk).encrypt(iv, plano, None))}}


# ------------------------------------------------------------------ datos
def _csv(nombre: str) -> list[dict]:
    p = REG / nombre
    return list(csv.DictReader(p.open())) if p.exists() else []


def _num(x):
    try:
        return round(float(x), 2) if x not in (None, "") else None
    except ValueError:
        return None


def _foto() -> dict:
    """La foto que el sistema arma para el bot (en la corrida está en el disco; si no, en la rama bot-estado)."""
    p = BASE / "bot_estado.json"
    if p.exists():
        return json.loads(p.read_text())
    try:
        return json.loads(subprocess.run(["git", "show", "origin/bot-estado:estado.json"], cwd=BASE, check=True,
                                         capture_output=True, text=True).stdout)
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en wallet.py:119", exc_info=True)
        return {}


def _estado_piloto(foto: dict) -> dict:
    """Lo último que hizo el piloto (de la foto) + el modo que elegiste en el bot (real / simulado / pausado)."""
    est = dict(foto.get("piloto") or {})
    try:
        import piloto as P
        cfg = json.loads((BASE / "config.json").read_text())
        op = P.opciones(cfg)
        control, _, ok = P.leer_control(os.environ.get("BOT_URL") or cfg.get("bot_url"), os.environ.get("DIARIO_CLAVE"), op["modo_por_defecto"])
        est.update({"modo": control.get("modo"), "pausado": bool(control.get("pausado")),
                    "real_desde": control.get("real_desde"), "control_ok": ok})
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en wallet.py:133", exc_info=True)
        pass
    return est


POS = re.compile(r"^\S+ (\w+): ([+-])\$([\d.]+) \(([+-][\d,]+)%\) · compraste a \$([\d.]+), hoy \$([\d.]+) · (\d+)% de la cuenta")


def posiciones(foto: dict) -> list[dict]:
    texto = (foto.get("resumen_semanal") or {}).get("texto", "")
    out = []
    for ln in texto.splitlines():
        m = POS.match(ln.strip())
        if m:
            sim, signo, gan, pct, ppc, precio, peso = m.groups()
            n = lambda s: float(s.replace(".", "").replace(",", "."))  # noqa: E731
            out.append({"simbolo": sim, "ganancia": n(gan) * (1 if signo == "+" else -1), "pct": n(pct),
                        "ppc": n(ppc), "precio": n(precio), "peso": float(peso),
                        "cantidad": (foto.get("tenencia_torta") or {}).get(sim)})
    if not out:  # sin resumen semanal: al menos las cantidades
        out = [{"simbolo": s, "cantidad": c} for s, c in (foto.get("tenencia_torta") or {}).items()]
    return out


def _proyeccion() -> dict:
    """Para el proyector del bonsái: la proyección de hoy, las de días anteriores (para ver qué se esperaba de cada
    día) y cómo viene la calibración."""
    p, a = REG / "proyecciones.json", REG / "proyeccion_ajuste.json"
    snaps = json.loads(p.read_text()).get("snaps", []) if p.exists() else []
    aj = json.loads(a.read_text()) if a.exists() else {}
    try:  # tus depósitos futuros, recalculados con lo último que cargaste
        import proyeccion as PR
        dep = PR.patron_depositos(PR.leer_depositos(), datetime.now().date(), float(aj.get("factor_depositos") or 1))
    except Exception:  # noqa: BLE001
        _log.debug("wallet: patrón de depósitos", exc_info=True)
        dep = None
    return {"depositos": dep,
            "snaps": [{k: s.get(k) for k in ("fecha", "valor", "aportes", "tna", "caucion", "peso_max", "puntos", "modelo",
                                             "alfas", "sigma_diaria", "efectivo_pct", "salud", "depositos")} for s in snaps[-120:]],
            "ajuste": {k: aj.get(k) for k in ("sesgo_diario", "factor_vol", "factor_alfa", "factor_depositos", "ultima")} | {
                "historial": (aj.get("historial") or [])[-12:]}}


def juntar() -> dict:
    foto = _foto()
    diario = [{"fecha": r["fecha"], **{k: _num(r.get(k)) for k in ("aportes", "valor_total", "profit", "realizado",
                                                                       "comisiones", "caucion", "dolar", "inflacion",
                                                                       "valor_cierre", "profit_cierre")}}
              for r in _csv("diario.csv")]
    # hoy, en vivo: lo calcula cada revisión (el historial se escribe recién a la noche)
    ya = foto.get("cuenta_ahora") or {}
    if ya.get("fecha") and ya.get("valor_total") is not None and (not diario or ya["fecha"] > diario[-1]["fecha"]):
        prev = diario[-1] if diario else {}
        # comparaciones (caución, dólar, inflación): las calculadas en vivo; si no vinieron, las de ayer MÁS lo que
        # depositaste (o sacaste) desde entonces. Sin eso, un depósito de hoy entraba en el valor pero no en la
        # comparación, y parecía que le ganabas a la caución, al dólar y a la inflación.
        nuevo = (ya["aportes"] - prev["aportes"]) if ya.get("aportes") is not None and prev.get("aportes") is not None else 0.0
        vs = {k: ya[k] if ya.get(k) is not None else (prev[k] + nuevo if prev.get(k) is not None else None)
              for k in ("caucion", "dolar", "inflacion")}
        diario.append({"fecha": ya["fecha"], **{k: ya.get(k) for k in ("aportes", "valor_total", "profit", "realizado",
                                                                       "comisiones", "valor_cierre", "profit_cierre")},
                       **vs, "en_vivo": ya.get("hora")})
    pv = REG / "piloto_valor.json"
    sim = REG / "piloto_simulado.json"
    ent = BASE / "datos" / "piloto_entrenamiento.json"
    ref = foto.get("referencias") or {}
    return {
        "generado": datetime.now().astimezone().isoformat(timespec="minutes"),
        "diario": diario,
        "depositos": [{"fecha": r["fecha"], "monto": _num(r["monto"])} for r in _csv("depositos.csv")],
        "senales": [{"fecha": r["fecha"], "simbolo": r["simbolo"], "tipo": r["tipo"], "regla": r["regla"],
                     "precio": _num(r["precio_ejec"]), "esperado": _num(r.get("esperado_pct"))}
                    for r in _csv("alertas.csv") + _csv("avisos_venta.csv")],
        "noticias": _csv("noticias_historial.csv")[-400:],
        "piloto": {"ordenes": _csv("piloto.csv"), "estado": _estado_piloto(foto),
                   "valor": json.loads(pv.read_text()) if pv.exists() else {},
                   "simulado": json.loads(sim.read_text()) if sim.exists() else {},
                   "entrenamiento": ({k: v for k, v in json.loads(ent.read_text()).items() if k != "curva"}
                                     if ent.exists() else {})},
        "posiciones": posiciones(foto),
        "plata": foto.get("plata_disponible") or {},
        "mep": ref.get("dolar_mep"), "caucion_tna": ref.get("caucion_tna_pct"),
        "inflacion_mes": ref.get("inflacion_ultimo_mes_pct"),
        "medicion": foto.get("medicion") or [],
        "consejos": (foto.get("resumen_diario") or {}).get("consejos") or [],
        "mercado_hoy": (foto.get("resumen_diario") or {}).get("mercado_hoy") or "",
        "semana": (foto.get("resumen_semanal") or {}).get("texto", ""),
        "proyeccion": _proyeccion(),
    }


def armar(forzar: bool = False) -> bool:
    """Genera wallet/index.html. Devuelve False si no hay llave o si los datos no cambiaron (no hace falta re-subir)."""
    if not LLAVE.exists():
        print("Billetera: falta wallet/llave.json (corré una vez: python wallet.py --crear-llave)")
        return False
    datos = juntar()
    huella = hashlib.sha256(json.dumps({k: v for k, v in datos.items() if k != "generado"}, sort_keys=True,
                                       default=str).encode() + LLAVE.read_bytes() + PLANTILLA.read_bytes()).hexdigest()
    marca = BASE / "datos" / "wallet_huella"
    if not forzar and marca.exists() and marca.read_text() == huella and (SALIDA / "index.html").exists():
        return False
    html = PLANTILLA.read_text().replace("/*CIFRADO*/null", json.dumps(cifrar(datos)))
    (SALIDA / "index.html").write_text(html)
    marca.parent.mkdir(exist_ok=True)
    marca.write_text(huella)
    print(f"Billetera: wallet/index.html actualizada ({len(datos['diario'])} días de historia)")
    return True


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--crear-llave", action="store_true", help="crea las llaves (te pide usuario, contraseña y PIN)")
    ap.add_argument("--registrar", action="store_true", help="manda al bot la llave y las huellas (una vez)")
    ap.add_argument("--forzar", action="store_true")
    a = ap.parse_args()
    if a.crear_llave:
        u = os.environ.get("WALLET_USUARIO") or input("Usuario: ").strip()
        c = os.environ.get("WALLET_CLAVE") or getpass.getpass("Contraseña: ")
        p_ = os.environ.get("WALLET_PIN") or getpass.getpass("PIN (6 dígitos): ")
        crear_llave(u, c, p_)
        print("Llaves creadas. La contraseña y el PIN no se guardan en ningún lado; falta --registrar.")
    if a.registrar:
        registrar()
    else:
        armar(forzar=a.forzar or a.crear_llave)
