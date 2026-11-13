import smtplib
import ssl
from email.message import EmailMessage
from urllib.parse import urlsplit

from fastapi import Request

from search_platform.contracts.errors import AcceptanceError


def setup_url(request: Request, token: str) -> str:
    base: str = request.app.state.settings.admin_invitation_base_url
    parsed = urlsplit(base)
    if (
        parsed.scheme not in ("https", "http")
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise AcceptanceError(
            503, "ADMIN_INVITATION_CONFIG", "Configure the administrator setup URL."
        )
    if parsed.scheme != "https" and parsed.hostname not in ("localhost", "127.0.0.1"):
        raise AcceptanceError(503, "ADMIN_INVITATION_CONFIG", "Administrator setup requires HTTPS.")
    return base + "#token=" + token


def deliver(request: Request, email: str, url: str) -> dict[str, str]:
    settings = request.app.state.settings
    if settings.admin_invitation_delivery == "link":
        return dict(delivery_mode="link", setup_url=url)
    if not settings.auth_smtp_host:
        raise AcceptanceError(503, "ADMIN_INVITATION_CONFIG", "SMTP is not configured.")
    message = EmailMessage()
    message["From"] = settings.auth_smtp_from
    message["To"] = email
    message["Subject"] = "Set your Jooya administrator password"
    message.set_content(
        f"Your administrator account has been invited. Set your password within 24 hours:\n{url}\nIf you did not expect this invitation, ignore it."
    )
    try:
        with smtplib.SMTP(settings.auth_smtp_host, settings.auth_smtp_port, timeout=10) as smtp:
            if settings.auth_smtp_starttls:
                smtp.starttls(context=ssl.create_default_context())
            if settings.auth_smtp_username:
                smtp.login(
                    settings.auth_smtp_username,
                    settings.auth_smtp_password.get_secret_value()
                    if settings.auth_smtp_password
                    else "",
                )
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        raise AcceptanceError(
            503,
            "ADMIN_INVITATION_DELIVERY",
            "Invitation could not be delivered. Reissue it to try again.",
        ) from exc
    return dict(delivery_mode="smtp", status="sent")
