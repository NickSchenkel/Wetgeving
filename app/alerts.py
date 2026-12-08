"""Waarschuwingen bij mislukte sync of afwijkende steekproef.

Kanalen (allemaal optioneel, naast de banner in de app en /api/health):
- ALERT_WEBHOOK_URL: JSON-POST {"title", "text", "level"} — werkt met o.a. ntfy,
  Slack/Teams incoming webhooks (veld "text"), Home Assistant of een eigen endpoint.
- SMTP_* + ALERT_EMAIL_TO: e-mail.
"""
from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

import httpx

from .bwb import http
from .config import settings

log = logging.getLogger("alerts")


def send(title: str, text: str, level: str = "error") -> None:
    log.error("%s — %s", title, text) if level == "error" else log.warning("%s — %s", title, text)
    if settings.alert_webhook_url:
        try:
            with http.client() as c:
                c.post(settings.alert_webhook_url, json={"title": title, "text": f"{title}\n{text}",
                                                         "level": level}, timeout=15)
        except httpx.HTTPError as e:
            log.error("Webhook-waarschuwing mislukt: %s", e)
    if settings.smtp_host and settings.alert_email_to:
        try:
            msg = EmailMessage()
            msg["Subject"] = f"[wetgeving-app] {title}"
            msg["From"] = settings.alert_email_from or settings.smtp_user
            msg["To"] = settings.alert_email_to
            msg.set_content(text)
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as s:
                s.starttls()
                if settings.smtp_user:
                    s.login(settings.smtp_user, settings.smtp_password)
                s.send_message(msg)
        except (OSError, smtplib.SMTPException) as e:
            log.error("E-mailwaarschuwing mislukt: %s", e)
