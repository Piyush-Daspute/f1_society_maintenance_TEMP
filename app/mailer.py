"""Sending email over SMTP. Settings live in the database (editable in the UI);
the old .env values are only used as fallback defaults."""
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr

from app.db import get_setting


def get_cfg(conn):
    return {
        "sender": get_setting(conn, "smtp_sender", os.getenv("SMTP_SENDER_MAIL", "")).strip(),
        "password": get_setting(conn, "smtp_password", os.getenv("SMTP_APP_KEY", "")).replace(" ", ""),
        "server": get_setting(conn, "smtp_server", os.getenv("SMTP_SERVER", "smtp.gmail.com")).strip(),
        "port": int(get_setting(conn, "smtp_port", os.getenv("SMTP_PORT", "465")) or 465),
        "sender_name": get_setting(conn, "sender_name", os.getenv("SOCIETY_NAME", "Srinidhi Society")).strip(),
    }


def send(cfg, to, subject, body, pdf=None, filename="receipt.pdf"):
    if not (cfg["sender"] and cfg["password"]):
        raise RuntimeError("Sender email is not set up yet (open Settings).")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((cfg["sender_name"], cfg["sender"]))
    msg["To"] = to
    msg.set_content(body)
    if pdf:
        msg.add_attachment(pdf, maintype="application", subtype="pdf", filename=filename)
    ctx = ssl.create_default_context()
    try:
        if cfg["port"] == 465:
            with smtplib.SMTP_SSL(cfg["server"], cfg["port"], context=ctx, timeout=30) as s:
                s.login(cfg["sender"], cfg["password"])
                s.send_message(msg)
        else:
            with smtplib.SMTP(cfg["server"], cfg["port"], timeout=30) as s:
                s.ehlo()
                if s.has_extn("starttls"):
                    s.starttls(context=ctx)
                    s.ehlo()
                s.login(cfg["sender"], cfg["password"])
                s.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise RuntimeError("Login rejected by the mail server. For Gmail, use an App Password (not your normal password).")
    except smtplib.SMTPServerDisconnected as e:
        raise RuntimeError(
            "Gmail closed the connection during login. Check that SMTP_APP_KEY is a current "
            "16-character Gmail App Password, not your normal password."
        ) from e
    except (smtplib.SMTPException, OSError) as e:
        raise RuntimeError(f"Could not send: {e}")
