from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from search_platform.administration.invitation_delivery import deliver
from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError


def request(**overrides):
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(settings=Settings.model_construct(**overrides)))
    )


def test_smtp_invitation_does_not_return_private_link():
    with patch("search_platform.administration.invitation_delivery.smtplib.SMTP") as smtp:
        smtp.return_value.__enter__.return_value = MagicMock()
        result = deliver(
            request(admin_invitation_delivery="smtp", auth_smtp_host="smtp.example.test"),
            "recipient@example.test",
            "https://admin.example.test/set-password#token=private",
        )
        assert result == {"delivery_mode": "smtp", "status": "sent"}
        message = smtp.return_value.__enter__.return_value.send_message.call_args.args[0]
        assert message["To"] == "recipient@example.test"
        assert "#token=private" in message.get_content()


def test_missing_smtp_fails_without_link_fallback():
    with pytest.raises(AcceptanceError):
        deliver(
            request(admin_invitation_delivery="smtp", auth_smtp_host=None),
            "recipient@example.test",
            "private-link",
        )


def test_link_invitation_returns_private_setup_url():
    url = "https://admin.example.test/set-password#token=private"
    assert deliver(request(), "recipient@example.test", url) == {
        "delivery_mode": "link",
        "setup_url": url,
    }
