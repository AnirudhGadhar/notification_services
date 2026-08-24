import json
import uuid

from fastapi import APIRouter, BackgroundTasks, HTTPException

from app.database import (
    create_message,
    create_request,
    get_message,
    get_messages_by_request,
    get_request,
)
from app.models import (
    Channel,
    DeliveryReceipt,
    ErrorResponse,
    MessageStatus,
    NotifyRequest,
    NotifyResponse,
    RequestStatusResponse,
    SendRequest,
    SendResponse,
    StatusResponse,
)
from app.services.delivery_service import process_message
from app.providers.base import SendOptions
from app.contact_validation import ContactValidationError, validate_contact

router = APIRouter()


def _summary_text(channel: Channel, payload) -> str:
    if channel is Channel.whatsapp:
        parts = [f"template:{payload.template.id}", f"lang:{payload.template.language}"]
        if payload.template.params:
            parts.append(f"params:{json.dumps(payload.template.params, ensure_ascii=False)}")
        return " ".join(parts)
    if channel is Channel.sms:
        return payload.message
    return payload.subject or ""


@router.post(
    "/notify",
    response_model=NotifyResponse,
    responses={400: {"model": ErrorResponse}},
    status_code=202,
    summary="Queue one event for delivery over multiple channels in a single call",
)
def notify(payload: NotifyRequest, background_tasks: BackgroundTasks) -> NotifyResponse:
    for delivery in payload.deliveries:
        try:
            validate_contact(delivery.channel, delivery.payload.recipient)
        except ContactValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    request_id = payload.request_id or str(uuid.uuid4())
    create_request(
        request_id=request_id,
        event_type=payload.event_type,
        ref=payload.ref,
        data_json=json.dumps(payload.data, ensure_ascii=False) if payload.data is not None else None,
    )

    receipts: list = []
    for delivery in payload.deliveries:
        message_id = str(uuid.uuid4())
        create_message(
            message_id=message_id,
            channel=delivery.channel.value,
            contact=delivery.payload.recipient,
            message=_summary_text(delivery.channel, delivery.payload),
            status="queued",
            request_id=request_id,
        )
        options = SendOptions.from_payload(delivery.payload)
        body = getattr(delivery.payload, "message", None)
        background_tasks.add_task(
            process_message,
            message_id,
            delivery.channel,
            delivery.payload.recipient,
            body,
            options,
        )
        receipts.append(
            DeliveryReceipt(
                message_id=message_id,
                channel=delivery.channel,
                recipient=delivery.payload.recipient,
                status=MessageStatus.queued,
            )
        )

    return NotifyResponse(
        request_id=request_id,
        event_type=payload.event_type,
        ref=payload.ref,
        deliveries=receipts,
    )


@router.get(
    "/requests/{request_id}",
    response_model=RequestStatusResponse,
    responses={404: {"model": ErrorResponse}},
    summary="Get the fan-out request plus the live status of every delivery in it",
)
def get_request_status(request_id: str):
    row = get_request(request_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"No request found with id '{request_id}'")

    messages = get_messages_by_request(request_id)
    deliveries = [
        StatusResponse(
            message_id=m["message_id"],
            channel=Channel(m["channel"]),
            contact=m["contact"],
            status=m["status"],
            provider=m["provider"],
            provider_message_id=m["provider_message_id"],
            error=m["error"],
            created_at=m["created_at"],
            updated_at=m["updated_at"],
        )
        for m in messages
    ]
    data = json.loads(row["data_json"]) if row["data_json"] else None
    return RequestStatusResponse(
        request_id=row["request_id"],
        event_type=row["event_type"],
        ref=row["ref"],
        data=data,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        deliveries=deliveries,
    )


@router.post(
    "/send",
    response_model=SendResponse,
    responses={400: {"model": ErrorResponse}},
    status_code=202,
    summary="Queue a message for delivery over WhatsApp, SMS, or Email",
)
def send_message(payload: SendRequest, background_tasks: BackgroundTasks) -> SendResponse:
    try:
        validate_contact(payload.channel, payload.contact)
    except ContactValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    message_id = str(uuid.uuid4())
    create_message(
        message_id=message_id,
        channel=payload.channel.value,
        contact=payload.contact,
        message=payload.message,
        status="queued",
    )

    # Sending happens after the response is returned so /send responds
    # immediately; poll GET /status/{message_id} for the outcome.
    options = SendOptions(
        subject=payload.subject,
        email_template_file=payload.template,
        email_template_vars=dict(payload.vars or {}),
    )
    background_tasks.add_task(
        process_message, message_id, payload.channel, payload.contact, payload.message, options
    )

    return SendResponse(message_id=message_id, status="queued")


@router.get(
    "/status/{message_id}",
    response_model=StatusResponse,
    responses={404: {"model": ErrorResponse}},
    summary="Get the current delivery status of a previously sent message",
)
def get_status(message_id: str) -> StatusResponse:
    row = get_message(message_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"No message found with id '{message_id}'")

    return StatusResponse(
        message_id=row["message_id"],
        channel=row["channel"],
        contact=row["contact"],
        status=row["status"],
        provider=row["provider"],
        provider_message_id=row["provider_message_id"],
        error=row["error"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )
