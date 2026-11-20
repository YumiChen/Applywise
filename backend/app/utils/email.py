"""Outbound email. SMTP in all real deployments; console only for local development."""

from email.message import EmailMessage

import aiosmtplib

from app.config import get_settings
from app.logging import get_logger

log = get_logger(__name__)


async def send_email(to: str, subject: str, text_body: str, html_body: str | None = None) -> None:
    settings = get_settings()
    if settings.email_backend == "console":
        # Development convenience only (refused in production by config validation).
        print(
            f"\n=== EMAIL (console backend) ===\nTo: {to}\nSubject: {subject}\n\n{text_body}\n",
            flush=True,
        )
        return

    message = EmailMessage()
    message["From"] = settings.email_from
    message["To"] = to
    message["Subject"] = subject
    message.set_content(text_body)
    if html_body:
        message.add_alternative(html_body, subtype="html")

    await aiosmtplib.send(
        message,
        hostname=settings.smtp_host,
        port=settings.smtp_port,
        username=settings.smtp_username,
        password=settings.smtp_password.get_secret_value() if settings.smtp_password else None,
        start_tls=settings.smtp_starttls and not settings.smtp_use_tls,
        use_tls=settings.smtp_use_tls,
        timeout=30,
    )
    log.info("email_sent", subject=subject)
