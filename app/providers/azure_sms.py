"""
SMS sending via Azure Communication Services (ACS).

Requires AZURE_COMMUNICATION_CONNECTION_STRING + AZURE_SMS_FROM in .env.
"""
import uuid
from typing import Optional

from app.providers.azure_common import ACSConnectionMixin, normalize_phone
from app.providers.base import (
    NotificationProvider,
    ProviderConfigError,
    ProviderError,
    ProviderResult,
    SendOptions,
)


class AzureSMSProvider(ACSConnectionMixin, NotificationProvider):
    name = "azure_sms"

    def send(self, contact: str, message: Optional[str], options: Optional[SendOptions] = None) -> ProviderResult:
        if self.settings.MOCK_MODE:
            return ProviderResult(self.name, f"mock-{uuid.uuid4().hex[:12]}", "sent")

        from azure.communication.sms import SmsClient

        s = self.settings
        if not s.AZURE_SMS_FROM:
            raise ProviderConfigError(
                "SMS provider is not configured. Set AZURE_SMS_FROM in .env "
                "(your SMS-enabled ACS phone number, E.164, e.g. +919812345678)."
            )

        try:
            sms_client = SmsClient.from_connection_string(self._connection_string())
            results = sms_client.send(
                from_=s.AZURE_SMS_FROM,
                to=normalize_phone(contact, s.AZURE_DEFAULT_COUNTRY_CODE),
                message=message or "",
                enable_delivery_report=True,
            )
        except Exception as exc:  # noqa: BLE001 - surface SDK errors cleanly
            raise ProviderError(f"Azure SMS error: {exc}") from exc

        result = results[0]
        if not result.successful:
            raise ProviderError(f"Azure SMS failed for {result.to}: {result.error_message}")

        return ProviderResult(self.name, result.message_id, "sent")