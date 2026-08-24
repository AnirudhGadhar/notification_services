"""
WhatsApp sending via Azure Communication Services (ACS) Advanced Messaging.

Two send modes:
- free text  : only allowed inside a 24h customer-service session window
- template   : Meta-approved template (name + language + named parameters),
               required for first-time contacts / outside the session window

Requires AZURE_COMMUNICATION_CONNECTION_STRING + AZURE_WHATSAPP_CHANNEL_ID in .env.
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


class AzureWhatsAppProvider(ACSConnectionMixin, NotificationProvider):
    name = "azure_whatsapp"

    def send(self, contact: str, message: Optional[str], options: Optional[SendOptions] = None) -> ProviderResult:
        if self.settings.MOCK_MODE:
            return ProviderResult(self.name, f"mock-{uuid.uuid4().hex[:12]}", "sent")

        from azure.communication.messages import NotificationMessagesClient

        s = self.settings
        if not s.AZURE_WHATSAPP_CHANNEL_ID:
            raise ProviderConfigError(
                "WhatsApp provider is not configured. Set AZURE_WHATSAPP_CHANNEL_ID "
                "in .env (WhatsApp channel registration ID from the Azure portal)."
            )

        to = [normalize_phone(contact, s.AZURE_DEFAULT_COUNTRY_CODE)]

        # First message to a new contact MUST be an approved template (WhatsApp
        # rule): fall back to the globally configured default template when the
        # request does not carry one explicitly.
        template_id = (options.template_id if options else None) or s.WHATSAPP_TEMPLATE_NAME

        try:
            client = NotificationMessagesClient.from_connection_string(self._connection_string())
            if template_id:
                content = self._template_content(
                    s.AZURE_WHATSAPP_CHANNEL_ID,
                    to,
                    template_id,
                    (options.template_language if options else None) or s.WHATSAPP_TEMPLATE_LANGUAGE or "en",
                    options.template_params if options else {},
                )
            else:
                from azure.communication.messages.models import TextNotificationContent

                content = TextNotificationContent(
                    channel_registration_id=s.AZURE_WHATSAPP_CHANNEL_ID,
                    to=to,
                    content=message or "",
                )
            response = client.send(content)
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(f"Azure WhatsApp error: {exc}") from exc

        if not response.receipts:
            raise ProviderError("Azure WhatsApp returned no delivery receipt.")
        receipt = response.receipts[0]
        if getattr(receipt, "error", None):
            raise ProviderError(f"Azure WhatsApp failed for {receipt.to}: {receipt.error}")

        return ProviderResult(self.name, receipt.message_id, "sent")

    @staticmethod
    def _template_content(
        channel_registration_id: str,
        to: list,
        template_id: str,
        template_language: str = "en",
        template_params: Optional[dict] = None,
    ):
        from azure.communication.messages.models import (
            MessageTemplate,
            MessageTemplateText,
            TemplateNotificationContent,
            WhatsAppMessageTemplateBindings,
            WhatsAppMessageTemplateBindingsComponent,
        )

        template_params = template_params or {}
        template = MessageTemplate(
            name=template_id,
            language=template_language or "en",
        )
        if template_params:
            template.values = [
                MessageTemplateText(name=name, text=str(text))
                for name, text in template_params.items()
            ]
            template.bindings = WhatsAppMessageTemplateBindings(
                body=[
                    WhatsAppMessageTemplateBindingsComponent(ref_value=name)
                    for name in template_params
                ]
            )
        return TemplateNotificationContent(
            channel_registration_id=channel_registration_id,
            to=to,
            template=template,
        )