"""Send ebooks to a Kindle by email, using the email account set up by the owner."""

import os
import ssl
import smtplib
import logging
from email.message import EmailMessage

from accounts import get_setting, email_configured

logger = logging.getLogger(__name__)

MAX_SIZE_BYTES = 50 * 1024 * 1024  # Amazon's limit for emailed documents


def _connect() -> smtplib.SMTP:
    host, port = get_setting("smtp_server"), int(get_setting("smtp_port") or 587)
    ctx = ssl.create_default_context()
    if port == 465:
        server = smtplib.SMTP_SSL(host, port, timeout=30, context=ctx)
    else:
        server = smtplib.SMTP(host, port, timeout=30)
        server.starttls(context=ctx)
    server.login(get_setting("smtp_username"), get_setting("smtp_password"))
    return server


def test_connection() -> dict:
    """Sign in to the email account without sending anything."""
    if not email_configured():
        return {"success": False, "error": "Fill in all the email fields first."}
    try:
        with _connect():
            pass
        return {"success": True, "message": "Signed in to the email account."}
    except smtplib.SMTPAuthenticationError:
        return {"success": False, "error": "The email account rejected the login. Check the username and app password."}
    except (smtplib.SMTPException, OSError) as e:
        return {"success": False, "error": f"Couldn't connect: {e}"}


def send_to_kindle(file_path: str, kindle_email: str) -> dict:
    if not email_configured():
        return {"success": False, "error": "Send to Kindle isn't set up on this server."}
    if not os.path.isfile(file_path):
        return {"success": False, "error": "File not found"}

    size = os.path.getsize(file_path)
    if size > MAX_SIZE_BYTES:
        return {"success": False, "error": f"File too large ({size / 1048576:.1f} MB). Kindle limit is 50 MB."}

    filename = os.path.basename(file_path)
    msg = EmailMessage()
    msg["From"] = f"Earbook <{get_setting('from_email')}>"
    msg["To"] = kindle_email
    msg["Subject"] = "Earbook"
    msg.set_content("Sent from Earbook.")
    with open(file_path, "rb") as f:
        msg.add_attachment(f.read(), maintype="application", subtype="octet-stream", filename=filename)

    try:
        with _connect() as server:
            server.send_message(msg)
        logger.info("Sent %s to Kindle", filename)
        return {"success": True, "message": f"Sent {filename} to your Kindle"}
    except smtplib.SMTPAuthenticationError:
        logger.error("Email login failed")
        return {"success": False, "error": "The email account rejected the login. Check the app password."}
    except (smtplib.SMTPException, OSError) as e:
        logger.error("Email error: %s", e)
        return {"success": False, "error": f"Email error: {e}"}
