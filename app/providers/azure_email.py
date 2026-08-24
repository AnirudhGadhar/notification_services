"""
Email sending via Azure Communication Services (ACS).

Supports plain text and HTML bodies, cc/bcc, reply-to, and file attachments
fetched from HTTP(S) URLs (ACS requires attachments inlined as base64).

Requires AZURE_COMMUNICATION_CONNECTION_STRING + AZURE_EMAIL_FROM in .env.
"""
import base64
import html
import re
import uuid
from pathlib import Path
from typing import Dict, Optional

from app.providers.azure_common import ACSConnectionMixin
from app.providers.base import (
    NotificationProvider,
    ProviderConfigError,
    ProviderError,
    ProviderResult,
    SendOptions,
)


def render_html_email(message: str) -> str:
    """Professional, email-client-friendly HTML body (inline styles only)."""
    body = html.escape(message)
    return f"""\
<!DOCTYPE html>
<html>
<body style="margin:0;padding:0;background-color:#eef1f6;font-family:'Segoe UI',Arial,Helvetica,sans-serif;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color:#eef1f6;padding:40px 16px;">
    <tr>
      <td align="center">
        <table role="presentation" width="600" cellpadding="0" cellspacing="0" style="background-color:#ffffff;border-radius:12px;overflow:hidden;box-shadow:0 4px 16px rgba(17,24,39,0.08);">
          <tr>
            <td style="background:linear-gradient(135deg,#2563eb,#7c3aed);padding:28px 36px;">
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
                <tr>
                  <td style="width:40px;">
                    <table role="presentation" cellpadding="0" cellspacing="0" style="background-color:#ffffff;border-radius:50%;width:34px;height:34px;">
                      <tr><td align="center" style="font-size:16px;font-weight:bold;color:#2563eb;line-height:34px;">N</td></tr>
                    </table>
                  </td>
                  <td>
                    <span style="color:#ffffff;font-size:17px;font-weight:600;letter-spacing:0.3px;">Notification Service</span>
                  </td>
                </tr>
              </table>
            </td>
          </tr>
          <tr>
            <td style="padding:36px 36px 8px 36px;">
              <span style="display:inline-block;background-color:#e0e7ff;color:#3730a3;font-size:11px;font-weight:600;letter-spacing:1.2px;text-transform:uppercase;padding:5px 12px;border-radius:999px;">New Notification</span>
            </td>
          </tr>
          <tr>
            <td style="padding:16px 36px 8px 36px;">
              <h1 style="margin:0;font-size:22px;color:#111827;font-weight:700;">Hello,</h1>
              <p style="margin:8px 0 0;font-size:14px;color:#6b7280;line-height:1.6;">You have received a new message.</p>
            </td>
          </tr>
          <tr>
            <td style="padding:20px 36px;">
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;">
                <tr>
                  <td style="padding:20px 24px;color:#111827;font-size:15px;line-height:1.7;white-space:pre-wrap;word-wrap:break-word;">{body}</td>
                </tr>
              </table>
            </td>
          </tr>
          <tr>
            <td style="padding:12px 36px 32px 36px;color:#9ca3af;font-size:12px;line-height:1.6;">
              This message was sent to you by the Notification Service.<br/>
              Please do not reply to this email.
            </td>
          </tr>
          <tr>
            <td style="padding:18px 36px;border-top:1px solid #eef0f3;background-color:#fafbfc;">
              <span style="color:#9ca3af;font-size:11px;">Sent via Azure Communication Services</span>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


class AzureEmailProvider(ACSConnectionMixin, NotificationProvider):
    name = "azure_email"

    _PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_\-]+)\s*\}\}")

    def list_templates(self) -> list:
        """Names of every template available under {TEMPLATES_DIR}/email/."""
        directory = Path(self.settings.TEMPLATES_DIR) / "email"
        if not directory.is_dir():
            return []
        return sorted(p.stem for p in directory.glob("*.html"))

    def render_template(
        self,
        body_text: str,
        subject: str,
        template_file: Optional[str] = None,
        template_vars: Optional[Dict[str, str]] = None,
    ) -> str:
        """Render through templates/email/<name>.html when present.

        Placeholders use {{name}} syntax. {{subject}} and {{body}} are always
        provided; extra names come from `template_vars`. Every value is
        HTML-escaped ({{body}} keeps line breaks). Missing/unreadable file ->
        built-in layout.
        """
        s = self.settings
        name = (template_file or "").strip() or s.EMAIL_TEMPLATE_NAME
        # Path-safety: template names must not traverse directories.
        if "/" in name or "\\" in name or ".." in name:
            raise ProviderError(f"Invalid email template name '{name}'.")
        template_path = Path(s.TEMPLATES_DIR) / "email" / f"{name}.html"
        try:
            raw = template_path.read_text(encoding="utf-8")
        except OSError:
            return render_html_email(body_text)

        values = {"subject": subject, "body": body_text}
        values.update(template_vars or {})
        # Escape everything; keep multi-line sheet cells readable in HTML.
        escaped = {k: html.escape(str(v)).replace("\n", "<br/>") for k, v in values.items()}

        return self._PLACEHOLDER_RE.sub(lambda m: escaped.get(m.group(1), ""), raw)

    @staticmethod
    def _fetch_attachment(attachment: dict) -> dict:
        """Download the attachment from its URL and inline it as base64 (ACS requirement)."""
        import httpx

        url = attachment["url"]
        try:
            response = httpx.get(url, timeout=30, follow_redirects=True)
            response.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(f"Could not download attachment '{attachment['name']}' from {url}: {exc}") from exc
        if len(response.content) > 10 * 1024 * 1024:
            raise ProviderError(f"Attachment '{attachment['name']}' exceeds the 10 MB limit.")
        return {
            "name": attachment["name"],
            "contentType": attachment.get("type") or response.headers.get("content-type", "application/octet-stream"),
            "contentBytesBase64": base64.b64encode(response.content).decode("ascii"),
        }

    def send(self, contact: str, message: Optional[str], options: Optional[SendOptions] = None) -> ProviderResult:
        options = options or SendOptions()
        if self.settings.MOCK_MODE:
            return ProviderResult(self.name, f"mock-{uuid.uuid4().hex[:12]}", "sent")

        from azure.communication.email import EmailClient

        s = self.settings
        if not s.AZURE_EMAIL_FROM:
            raise ProviderConfigError(
                "Email provider is not configured. Set AZURE_EMAIL_FROM in .env "
                "(a sender verified in the Azure Email Communication Service, "
                "e.g. DoNotReply@yourdomain.com)."
            )

        subject = options.subject or "Notification"
        content = {
            "subject": subject,
            "plainText": message or "",
        }
        if options.html:
            content["html"] = options.html
        elif options.email_template_file:
            # Template layouts are driven by template_vars (sheet columns);
            # the free-text message only feeds {{body}}, so a sheet send
            # without a body/message column still renders a complete email.
            content["html"] = self.render_template(
                message or "", subject, options.email_template_file,
                options.email_template_vars,
            )
        elif message:
            content["html"] = render_html_email(message)

        recipients: dict = {"to": [{"address": contact}]}
        if options.cc:
            recipients["cc"] = [{"address": address} for address in options.cc]
        if options.bcc:
            recipients["bcc"] = [{"address": address} for address in options.bcc]

        email_message: dict = {
            "senderAddress": s.AZURE_EMAIL_FROM,
            "recipients": recipients,
            "content": content,
        }
        if options.reply_to:
            email_message["replyTo"] = [{"address": options.reply_to}]
        if options.attachments:
            email_message["attachments"] = [self._fetch_attachment(a) for a in options.attachments]

        try:
            email_client = EmailClient.from_connection_string(self._connection_string())
            poller = email_client.begin_send(email_message)
            result = poller.result()
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(f"Azure Email error: {exc}") from exc

        message_id = result.get("message_id", "") if isinstance(result, dict) else str(result)
        return ProviderResult(self.name, message_id, "sent")