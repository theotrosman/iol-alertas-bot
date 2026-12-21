"""
Plan B de avisos: lo usa correr.sh cuando el programa principal ni siquiera pudo arrancar
(entorno de Python roto, error de sintaxis, etc.). Solo librería estándar.
Avisa como máximo una vez cada 6 horas.
"""
import os
import smtplib
import ssl
import subprocess
import sys
import time
from email.mime.text import MIMEText
from pathlib import Path

BASE = Path(__file__).resolve().parent
marca = BASE / "datos" / ".ultimo_aviso_basico"
if marca.exists() and time.time() - marca.stat().st_mtime < 6 * 3600:
    sys.exit(0)

env = {}
for linea in (BASE / ".env").read_text().splitlines():
    if "=" in linea and not linea.strip().startswith("#"):
        k, v = linea.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")

detalle = sys.argv[1] if len(sys.argv) > 1 else "(sin detalle)"
cuerpo = ("El programa de alertas de IOL no pudo arrancar, así que NO está revisando tu cartera.\n\n"
          "Suele pasar después de una actualización de macOS. Para arreglarlo, abrí la carpeta "
          f"{BASE} en Claude y pedile que lo revise, o corré:\n\n"
          f"  cd \"{BASE}\" && rm -rf .venv && /usr/bin/python3 -m venv .venv && "
          ".venv/bin/pip install numpy pandas scipy scikit-learn joblib\n\n"
          f"Últimas líneas del error:\n{detalle[-1500:]}")
prueba = os.environ.get("IOL_ALERTAS_PRUEBA") == "1"
if prueba:
    cuerpo = ("🧪 ESTO ES UNA PRUEBA: no es una alerta real, no hace falta que hagas nada.\n"
              "—————————————————————————————————————\n\n") + cuerpo
try:
    msg = MIMEText(cuerpo, "plain", "utf-8")
    msg["Subject"] = ("[PRUEBA] " if prueba else "") + "⚠️ IOL alertas: el programa no arranca"
    msg["From"], msg["To"] = env["SMTP_USER"], env["EMAIL_TO"]
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context()) as s:
        s.login(env["SMTP_USER"], env["SMTP_PASS"])
        s.send_message(msg)
except Exception:  # noqa: BLE001 (si falla cualquier cosa al arrancar, avisa con una notificación del Mac)
    subprocess.run(["osascript", "-e", 'display notification "El programa no arranca. Revisá alertas.log" '
                    'with title "IOL alertas" sound name "Basso"'], check=False)
marca.parent.mkdir(exist_ok=True)
marca.touch()
