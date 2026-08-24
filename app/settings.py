"""
Application configuration.

All values are loaded from environment variables / a `.env` file in the
project root. The Configuration table in README.md lists every supported key.
Some keys have accepted aliases so older/newer .env layouts both work:
- COMMUNICATION_SERVICES_CONNECTION_STRING == AZURE_COMMUNICATION_CONNECTION_STRING
- WHATSAPP_CHANNEL_ID                      == AZURE_WHATSAPP_CHANNEL_ID
"""
from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- General ---
    APP_NAME: str = "Notification Service"
    # When MOCK_MODE=true, no real provider APIs are called. Messages are
    # "sent" locally and marked delivered/failed pseudo-randomly. This lets
    # you exercise the full API from the CLI without any real credentials.
    MOCK_MODE: bool = True
    DATABASE_PATH: str = "notifications.db"

    # --- Authentication (optional) ---
    # When AUTH_ENABLED=true, every API request except /health and the docs
    # must carry header  X-API-Key: <AUTH_API_KEY>.
    AUTH_ENABLED: bool = False
    AUTH_API_KEY: str = ""

    # --- Email templates (optional) ---
    # HTML templates live in {TEMPLATES_DIR}/email/<name>.html and may use
    # {{subject}} / {{body}} placeholders. Missing file -> built-in layout.
    TEMPLATES_DIR: str = "templates"
    EMAIL_TEMPLATE_NAME: str = "default"

    # --- Azure Communication Services (WhatsApp + SMS + Email) ---
    # One connection string covers all three channels.
    # Azure portal -> your Communication Services resource -> Keys.
    AZURE_COMMUNICATION_CONNECTION_STRING: str = Field(
        default="",
        validation_alias=AliasChoices(
            "AZURE_COMMUNICATION_CONNECTION_STRING",
            "COMMUNICATION_SERVICES_CONNECTION_STRING",
        ),
    )
    # Country code used when a phone number has no country code (91 = India).
    AZURE_DEFAULT_COUNTRY_CODE: str = "91"
    # SMS-enabled phone number from ACS (E.164, e.g. +919812345678).
    AZURE_SMS_FROM: str = ""
    # Verified sender address in Azure Email Communication Service,
    # e.g. DoNotReply@yourdomain.com
    AZURE_EMAIL_FROM: str = ""
    # WhatsApp channel registration ID (Azure portal -> Advanced Messaging).
    AZURE_WHATSAPP_CHANNEL_ID: str = Field(
        default="",
        validation_alias=AliasChoices("AZURE_WHATSAPP_CHANNEL_ID", "WHATSAPP_CHANNEL_ID"),
    )
    # WhatsApp business number linked to the channel (E.164, for logging only).
    WHATSAPP_FROM: str = ""
    # Approved WhatsApp template used for the FIRST message to a new contact.
    # WhatsApp only allows free-form text inside a 24h session window; when
    # this is set, every WhatsApp send without an explicit per-request
    # template goes through it automatically.
    WHATSAPP_TEMPLATE_NAME: str = ""
    # Language/locale of the default template, e.g. "en" or "en_US".
    WHATSAPP_TEMPLATE_LANGUAGE: str = "en"


@lru_cache
def get_settings() -> Settings:
    return Settings()
