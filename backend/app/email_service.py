from __future__ import annotations

import smtplib
from email.message import EmailMessage

from app.settings import settings


def send_password_reset_email(to_email: str, reset_token: str) -> None:
    if not settings.email_enabled:
        return
    if not settings.smtp_host:
        raise RuntimeError("SMTP_HOST is required when EMAIL_ENABLED=true")

    reset_link = f"{settings.frontend_reset_password_url}?token={reset_token}"
    msg = EmailMessage()
    msg["Subject"] = "Reset your password"
    msg["From"] = settings.email_from
    msg["To"] = to_email
    msg.set_content(
        "\n".join(
            [
                "You requested a password reset.",
                f"Reset link: {reset_link}",
                "",
                f"If needed, your reset token is: {reset_token}",
                "",
                "If you did not request this, ignore this email.",
            ]
        )
    )

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
        if settings.smtp_use_tls:
            server.starttls()
        if settings.smtp_username:
            server.login(settings.smtp_username, settings.smtp_password)
        server.send_message(msg)
