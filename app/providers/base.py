"""
Base interface every channel provider must implement, plus shared
exception types used for consistent error handling across providers.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, Optional


class ProviderError(Exception):
    """Raised when a provider fails to send a message (config, network, API error)."""


class ProviderConfigError(ProviderError):
    """Raised when required provider credentials/config are missing."""


@dataclass
class ProviderResult:
    provider_name: str
    provider_message_id: str
    status: str  # "sent" (best-effort ack) or "delivered" (mock/instant channels)


@dataclass
class SendOptions:
    """Channel-specific extras beyond a plain text message."""

    subject: Optional[str] = None
    html: Optional[str] = None
    cc: list = field(default_factory=list)
    bcc: list = field(default_factory=list)
    reply_to: Optional[str] = None
    attachments: list = field(default_factory=list)  # [{name,url,type}]
    template_id: Optional[str] = None  # WhatsApp template name
    template_language: Optional[str] = None
    template_params: Dict[str, str] = field(default_factory=dict)
    # Email file-template support: templates/email/<template_file>.html
    email_template_file: Optional[str] = None
    email_template_vars: Dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_payload(cls, payload: Any) -> "SendOptions":
        if payload is None:
            return cls()
        raw_template = getattr(payload, "template", None)
        return cls(
            subject=getattr(payload, "subject", None),
            html=getattr(payload, "html", None),
            cc=getattr(payload, "cc", None) or [],
            bcc=getattr(payload, "bcc", None) or [],
            reply_to=getattr(payload, "replyTo", None),
            attachments=[a.model_dump() for a in getattr(payload, "attachments", None) or []],
            template_id=getattr(raw_template, "id", None) if not isinstance(raw_template, str) else None,
            template_language=getattr(getattr(payload, "template", None), "language", None),
            template_params=dict(getattr(getattr(payload, "template", None), "params", None) or {}),
            email_template_file=raw_template if isinstance(raw_template, str) else None,
            email_template_vars=dict(getattr(payload, "vars", None) or {}),
        )


class NotificationProvider(ABC):
    name: str = "base"

    @abstractmethod
    def send(self, contact: str, message: Optional[str], options: Optional[SendOptions] = None) -> ProviderResult:
        """
        Send `message` to `contact`. Must raise ProviderError (or a subclass)
        on any failure -- never return a partial/ambiguous result.
        """
        raise NotImplementedError
