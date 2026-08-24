"""
Shared helpers for every Azure Communication Services (ACS) channel provider.

One connection string authenticates all three channels (WhatsApp, SMS, Email):
- SMS      : https://learn.microsoft.com/azure/communication-services/quickstarts/sms/send
- Email    : https://learn.microsoft.com/azure/communication-services/quickstarts/email/send-email
- WhatsApp : https://learn.microsoft.com/azure/communication-services/quickstarts/advanced-messaging/whatsapp
"""
import re

from app.providers.base import ProviderConfigError
from app.settings import get_settings

_DIGITS_RE = re.compile(r"[^\d]")


def normalize_phone(contact: str, country_code: str = "91") -> str:
    """Turn '9887270348' / '0-98872-70348' / '+91 98872 70348' into E.164 '+919887270348'."""
    digits = _DIGITS_RE.sub("", contact)
    if len(digits) == 10:
        return f"+{country_code}{digits}"
    if len(digits) == 11 and digits.startswith("0"):
        return f"+{country_code}{digits[1:]}"
    if len(digits) == 12 and digits.startswith(country_code):
        return f"+{digits}"
    return f"+{digits}"


class ACSConnectionMixin:
    """Gives channel providers access to settings + a validated connection string."""

    def __init__(self):
        self.settings = get_settings()

    def _connection_string(self) -> str:
        s = self.settings
        if not s.AZURE_COMMUNICATION_CONNECTION_STRING or "your_" in s.AZURE_COMMUNICATION_CONNECTION_STRING:
            raise ProviderConfigError(
                "Azure is not configured. Set AZURE_COMMUNICATION_CONNECTION_STRING "
                "in .env (Azure portal -> your Communication Services resource -> "
                "Keys -> Connection string)."
            )
        return s.AZURE_COMMUNICATION_CONNECTION_STRING