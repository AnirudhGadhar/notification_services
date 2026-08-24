from app.providers.azure_email import AzureEmailProvider
from app.providers.azure_sms import AzureSMSProvider
from app.providers.azure_whatsapp import AzureWhatsAppProvider
from app.providers.base import NotificationProvider
from app.models import Channel

_PROVIDERS = {
    Channel.whatsapp: AzureWhatsAppProvider,
    Channel.sms: AzureSMSProvider,
    Channel.email: AzureEmailProvider,
}


def get_provider(channel: Channel) -> NotificationProvider:
    provider_cls = _PROVIDERS[channel]
    return provider_cls()