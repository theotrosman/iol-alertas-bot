"""Envío de avisos por Telegram (además del mail). Solo funciona si hay TELEGRAM_BOT_TOKEN y TELEGRAM_CHAT_ID."""
from __future__ import annotations

import logging

import json
import os
import urllib.request
import uuid

_log = logging.getLogger(__name__)


_NO_MOLESTAR: bool | None = None


def _bot() -> tuple[str | None, str | None]:
    from pathlib import Path
    try:
        url = os.environ.get("BOT_URL") or json.loads((Path(__file__).resolve().parent / "config.json").read_text()).get("bot_url")
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en telegram.py:17", exc_info=True)
        url = None
    return url, os.environ.get("DIARIO_CLAVE")


def no_molestar() -> bool:
    """¿Pusiste /nomolestar on en el bot? Se pregunta una vez por corrida. Si no se puede saber, manda normal."""
    global _NO_MOLESTAR
    if _NO_MOLESTAR is None:
        _NO_MOLESTAR = False
        try:
            url, clave = _bot()
            if url and clave:
                req = urllib.request.Request(f"{url}/nomolestar", headers={"X-Clave": clave, "User-Agent": "iol-alertas"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    _NO_MOLESTAR = bool(json.load(r).get("activo"))
        except Exception:  # noqa: BLE001
            _log.debug("ignorado en telegram.py:33", exc_info=True)
            _NO_MOLESTAR = False
    return _NO_MOLESTAR


def activo() -> bool:
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


def guardar_pendiente(t: str) -> None:
    """En no molestar no se manda: queda en el bot para el resumen de cuando pongas /nomolestar off."""
    url, clave = _bot()
    if not (url and clave):
        return
    try:
        req = urllib.request.Request(f"{url}/nomolestar/guardar", data=json.dumps({"texto": t}).encode(), method="POST",
                                     headers={"X-Clave": clave, "Content-Type": "application/json", "User-Agent": "iol-alertas"})
        urllib.request.urlopen(req, timeout=15).read()
    except Exception:  # noqa: BLE001
        _log.debug("ignorado en telegram.py:51", exc_info=True)
        pass


def _url(metodo: str) -> str:
    return f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/{metodo}"


def texto(t: str, botones: list[list[tuple[str, str]]] | None = None, resumen: bool = False, urgente: bool = False) -> None:
    """botones: filas de (texto, dato). Los botones los atiende el bot de Cloudflare.
    En no molestar no se manda: se guarda para el resumen (salvo resumen=True: los resúmenes ya te llegan por mail)."""
    if not activo():
        return
    if no_molestar() and not urgente:  # urgente (el freno del piloto) llega igual
        if not resumen:
            guardar_pendiente(t)
        return
    for i in range(0, len(t), 3900):
        msg = {"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": t[i:i + 3900], "disable_web_page_preview": True}
        if botones and i + 3900 >= len(t):
            msg["reply_markup"] = {"inline_keyboard": [[{"text": a, "callback_data": b[:64]} for a, b in fila] for fila in botones]}
        cuerpo = json.dumps(msg).encode()
        req = urllib.request.Request(_url("sendMessage"), data=cuerpo, headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=20).read()


def foto(png: bytes, epigrafe: str = "") -> None:
    if not activo() or no_molestar():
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
