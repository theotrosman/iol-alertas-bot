"""Envío de avisos por Telegram (además del mail). Solo funciona si hay TELEGRAM_BOT_TOKEN y TELEGRAM_CHAT_ID."""
from __future__ import annotations

import json
import os
import urllib.request
import uuid


def activo() -> bool:
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


def _url(metodo: str) -> str:
    return f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/{metodo}"


def texto(t: str, botones: list[list[tuple[str, str]]] | None = None) -> None:
    """botones: filas de (texto, dato). Los botones los atiende el bot de Cloudflare."""
    if not activo():
        return
    for i in range(0, len(t), 3900):
        msg = {"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": t[i:i + 3900], "disable_web_page_preview": True}
        if botones and i + 3900 >= len(t):
            msg["reply_markup"] = {"inline_keyboard": [[{"text": a, "callback_data": b[:64]} for a, b in fila] for fila in botones]}
        cuerpo = json.dumps(msg).encode()
        req = urllib.request.Request(_url("sendMessage"), data=cuerpo, headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=20).read()


def foto(png: bytes, epigrafe: str = "") -> None:
    if not activo():
        return
    limite = uuid.uuid4().hex
    partes = []
    for nombre, valor in (("chat_id", os.environ["TELEGRAM_CHAT_ID"]), ("caption", epigrafe[:1000])):
        partes.append(f'--{limite}\r\nContent-Disposition: form-data; name="{nombre}"\r\n\r\n{valor}\r\n'.encode())
    partes.append(f'--{limite}\r\nContent-Disposition: form-data; name="photo"; filename="g.png"\r\n'
                  f'Content-Type: image/png\r\n\r\n'.encode() + png + b"\r\n")
    partes.append(f"--{limite}--\r\n".encode())
    req = urllib.request.Request(_url("sendPhoto"), data=b"".join(partes),
                                 headers={"Content-Type": f"multipart/form-data; boundary={limite}"})
    urllib.request.urlopen(req, timeout=30).read()
