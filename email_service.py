"""Send ebooks to a Kindle by email, using the email account set up by the owner."""

import os
import ssl
import smtplib
import logging
from email.message import EmailMessage

from config import get_config

logger = logging.getLogger(__name__)

MAX_SIZE_BYTES = 50 * 1024 * 1024  # Amazon's limit for emailed documents


def send_to_kindle(file_path: str, kindle_email: str) -> dict:
    cfg = get_config()
    if not cfg.email_configured:
        return {"success": False, "error": "Send to Kindle isn't set up on this server."}
    if not os.path.isfile(file_path):
        return {"success": False, "error": "File not found"}

    size = os.path.getsize(file_path)
    if size > MAX_SIZE_BYTES:
        return {"success": False, "error": f"File too large ({size / 1048576:.1f} MB). Kindle limit is 50 MB."}

    filename = os.path.basename(file_path)
    msg = EmailMessage()
    msg["From"] = f"{cfg.from_name} <{cfg.from_email}>"
    msg["To"] = kindle_email
    msg["Subject"] = "Earbook"
    msg.set_content("Sent from Earbook.")
    with open(file_path, "rb") as f:
        msg.add_attachment(f.read(), maintype="application", subtype="octet-stream", filename=filename)

    try:
        if cfg.smtp_port == 465:
            server = smtplib.SMTP_SSL(cfg.smtp_server, cfg.smtp_port, timeout=cfg.smtp_timeout,
                                      context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(cfg.smtp_server, cfg.smtp_port, timeout=cfg.smtp_timeout)
            if cfg.smtp_use_tls:
                server.starttls(context=ssl.create_default_context())
        with server:
            server.login(cfg.smtp_username, cfg.smtp_password)
            server.send_message(msg)
        logger.info("Sent %s to Kindle", filename)
        return {"success": True, "message": f"Sent {filename} to your Kindle"}
    except smtplib.SMTPAuthenticationError:
        logger.error("Email login failed")
        return {"success": False, "error": "The email account rejected the login. Check the app password."}
    except (smtplib.SMTPException, OSError) as e:
        logger.error("Email error: %s", e)
        return {"success": False, "error": f"Email error: {e}"}
