import re
from enum import Enum
from typing import Any, Dict, List, Optional, Union

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator


class Channel(str, Enum):
    whatsapp = "whatsapp"
    sms = "sms"
    email = "email"


class MessageStatus(str, Enum):
    queued = "queued"
    sent = "sent"
    delivered = "delivered"
    failed = "failed"


class SendRequest(BaseModel):
    channel: Channel
    contact: str = Field(..., min_length=3, max_length=254, description="Phone number (E.164) or email address")
    # Empty allowed when sending a template-only email (the template carries
    # the content); sms/whatsapp must always have a message.
    message: str = Field("", max_length=4096)
    template: Optional[str] = Field(
        None,
        min_length=1,
        max_length=128,
        description="Email only: template name under templates/email/<name>.html. Omit for the default.",
    )
    subject: Optional[str] = Field(
        None,
        min_length=1,
        max_length=255,
        description="Email only: overrides the default 'Notification' subject.",
    )
    vars: Optional[Dict[str, str]] = Field(
        None,
        description="Email only: {{placeholder}} values merged into the chosen template.",
    )

    @field_validator("contact")
    @classmethod
    def strip_contact(cls, v: str) -> str:
        return v.strip()

    @model_validator(mode="after")
    def require_message(self) -> "SendRequest":
        if not self.message.strip():
            if self.channel == Channel.email and self.template:
                return self
            raise ValueError("message cannot be empty")
        return self


class SendResponse(BaseModel):
    message_id: str
    status: MessageStatus


class StatusResponse(BaseModel):
    message_id: str
    channel: Channel
    contact: str
    status: MessageStatus
    provider: Optional[str] = None
    provider_message_id: Optional[str] = None
    error: Optional[str] = None
    created_at: str
    updated_at: str


class ErrorResponse(BaseModel):
    detail: str


# ---------------------------------------------------------------------------
# Multi-channel fan-out API (POST /notify)
# ---------------------------------------------------------------------------

_URL_RE = re.compile(r"^https?://[^\s]+$")


class WhatsAppTemplate(BaseModel):
    id: str = Field(..., min_length=1, max_length=128, description="Approved WhatsApp template name")
    language: str = Field("en", min_length=2, max_length=16, examples=["en", "en_US"])
    params: Optional[Dict[str, str]] = Field(
        default=None,
        description="Named template parameters, e.g. {'candidate_name': 'Rahul', 'date': '25 Aug 2026'}",
    )


class WhatsAppPayload(BaseModel):
    recipient: str = Field(..., min_length=3, max_length=32)
    template: WhatsAppTemplate

    @field_validator("recipient")
    @classmethod
    def strip_recipient(cls, v: str) -> str:
        return v.strip()


class SMSPayload(BaseModel):
    recipient: str = Field(..., min_length=3, max_length=32)
    message: str = Field(..., min_length=1, max_length=4096)

    @field_validator("recipient")
    @classmethod
    def strip_recipient(cls, v: str) -> str:
        return v.strip()

    @field_validator("message")
    @classmethod
    def strip_message(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("message cannot be empty")
        return v


class EmailAttachment(BaseModel):
    name: str = Field(..., min_length=1, max_length=256)
    url: str = Field(..., description="HTTP(S) URL the file is downloaded from when sending for real")
    type: str = Field("application/octet-stream", max_length=128)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("attachment name cannot be empty")
        return v

    @field_validator("url")
    @classmethod
    def check_url(cls, v: str) -> str:
        if not _URL_RE.match(v.strip()):
            raise ValueError(f"'{v}' is not a valid HTTP(S) URL.")
        return v.strip()


class EmailPayload(BaseModel):
    recipient: str = Field(..., min_length=3, max_length=320)
    subject: str = Field(..., min_length=1, max_length=255)
    message: Optional[str] = Field(None, max_length=100000, description="Plain-text body")
    html: Optional[str] = Field(None, max_length=500000, description="HTML body (overrides rendered template)")
    template: Optional[str] = Field(
        None,
        min_length=1,
        max_length=128,
        description="Template name under templates/email/<name>.html. Omit for the default.",
    )
    vars: Optional[Dict[str, str]] = Field(
        None,
        description="{{placeholder}} values merged into the chosen template ({{subject}}/{{body}} always set).",
    )
    cc: Optional[List[str]] = None
    bcc: Optional[List[str]] = None
    replyTo: Optional[str] = Field(None, alias="replyTo", max_length=320)
    attachments: Optional[List[EmailAttachment]] = None

    model_config = {"populate_by_name": True}

    @field_validator("recipient", "cc", "bcc", "replyTo")
    @classmethod
    def strip_addresses(cls, v):
        if isinstance(v, str):
            return v.strip()
        if isinstance(v, list):
            return [item.strip() for item in v]
        return v

    @model_validator(mode="after")
    def require_body(self) -> "EmailPayload":
        if not (self.message and self.message.strip()) and not (self.html and self.html.strip()):
            raise ValueError("email payload requires 'message' (plain text) or 'html'")
        return self


_PAYLOAD_MODELS = {
    "whatsapp": WhatsAppPayload,
    "sms": SMSPayload,
    "email": EmailPayload,
}


class Delivery(BaseModel):
    channel: Channel
    payload: Union[WhatsAppPayload, SMSPayload, EmailPayload]

    @model_validator(mode="before")
    @classmethod
    def route_payload_by_channel(cls, values: Any) -> Any:
        if isinstance(values, dict):
            channel = str(values.get("channel", "")).strip().lower()
            model = _PAYLOAD_MODELS.get(channel)
            if model is None:
                return values
            payload = values.get("payload")
            if not isinstance(payload, dict):
                raise ValueError(f"'payload' must be a JSON object for channel '{channel}'")
            try:
                values["payload"] = model.model_validate(payload)
            except ValidationError as exc:
                raise ValueError(f"invalid payload for channel '{channel}': {exc}") from exc
        return values


class NotifyRequest(BaseModel):
    request_id: Optional[str] = Field(
        None,
        min_length=3,
        max_length=64,
        pattern=r"^[A-Za-z0-9_\-\.]+$",
        description="Your correlation id; auto-generated when omitted.",
        examples=["req_9f8a3b2c"],
    )
    event_type: str = Field(..., min_length=1, max_length=64, examples=["interview_confirmation"])
    ref: Optional[str] = Field(None, min_length=1, max_length=64, examples=["7f21ab9c-44e0-4d2a-9b13-af220e116e01"])
    data: Optional[Any] = Field(
        None,
        description="Free-form context related to the event; stored with the request and returned by status lookups.",
    )
    deliveries: List[Delivery] = Field(..., min_length=1, max_length=20)

    @field_validator("request_id", "event_type", "ref")
    @classmethod
    def strip_ids(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("cannot be blank")
        return v


class DeliveryReceipt(BaseModel):
    message_id: str
    channel: Channel
    recipient: str
    status: MessageStatus


class NotifyResponse(BaseModel):
    request_id: str
    event_type: str
    ref: Optional[str] = None
    status: MessageStatus = MessageStatus.queued
    deliveries: List[DeliveryReceipt]


class RequestStatusResponse(BaseModel):
    request_id: str
    event_type: str
    ref: Optional[str] = None
    data: Optional[Any] = None
    created_at: str
    updated_at: str
    deliveries: List[StatusResponse]
