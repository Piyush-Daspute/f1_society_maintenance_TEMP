"""Send receipt email through Resend's HTTPS API."""
import base64
import os

import requests

from app.db import get_setting

RESEND_URL = "https://api.resend.com/emails"


def get_cfg(conn):
    return {
        "sender": get_setting(conn, "resend_sender", os.environ.get("RESEND_FROM_EMAIL", "")).strip(),
        "sender_name": get_setting(
            conn, "sender_name", os.environ.get("SOCIETY_NAME", "Srinidhi Society")
        ).strip(),
        "api_key_set": bool(os.environ.get("RESEND_API_KEY", "").strip()),
    }


def send(cfg, to, subject, body, pdf=None, filename="receipt.pdf"):
    api_key = os.environ.get("RESEND_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("RESEND_API_KEY is not configured.")
    if not cfg["sender"]:
        raise RuntimeError("Receipt sender email is not configured.")

    payload = {
        "from": f"{cfg['sender_name']} <{cfg['sender']}>",
        "to": [to],
        "subject": subject,
        "text": body,
    }
    if pdf:
        payload["attachments"] = [{
            "filename": filename,
            "content": base64.b64encode(pdf).decode("ascii"),
        }]

    try:
        response = requests.post(
            RESEND_URL,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
            timeout=30,
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        detail = ""
        if getattr(exc, "response", None) is not None:
            detail = f" ({exc.response.text[:300]})"
        raise RuntimeError(f"Could not send email through Resend{detail}") from exc
