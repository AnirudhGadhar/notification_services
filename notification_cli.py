#!/usr/bin/env python3
"""
Notification Service CLI - run it like any Linux command.

  python3 notification_cli.py                  interactive menu (asks for every
                                               template field automatically)
  python3 notification_cli.py send whatsapp 9887270348 "Hello"
  python3 notification_cli.py send sms     9887270348 "Your OTP is 482913"
  python3 notification_cli.py send email   you@example.com "Order shipped" [template]
  python3 notification_cli.py sheet <template> <sheet-name-or-id> col=value [email_col]
                                           fetch a row from a link-shared Google
                                           Sheet and email it with the template;
                                           <sheet-name-or-id> is a name saved in
                                           .env (SHEET_BILLING, SHEET_INTERVIEW,
                                           ...) or a raw URL/ID; append |TabName
                                           to pick a tab, e.g.
                                           "...edit|interview_reminder"
  python3 notification_cli.py sheets       list the named sheets saved in .env
  python3 notification_cli.py status <message_id>
  python3 notification_cli.py templates    list email templates + placeholders
  python3 notification_cli.py -v status <message_id>

The server is started automatically if it isn't running.
"""
import csv
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:8000")
PORT = 8000
LOG_FILE = "/tmp/notification-service.log"
VERBOSE = False

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


# ---------------------------------------------------------------- helpers

def http(method: str, path: str, payload: dict | None = None):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    api_key = os.environ.get("NOTIFICATION_API_KEY")
    if api_key:
        headers["X-API-Key"] = api_key
    req = urllib.request.Request(
        BASE_URL + path,
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode())
        except Exception:
            return exc.code, {"detail": str(exc)}


def server_up() -> bool:
    try:
        code, _ = http("GET", "/health")
        return code == 200
    except Exception:
        return False


def kill_port_holder() -> None:
    """Kill whatever process holds PORT plus any orphaned project servers.

    Orphaned uvicorn reload workers keep respawning and re-binding the port,
    so we kill every process whose command line mentions this project's
    uvicorn binary before returning.
    """
    hex_port = f"{PORT:04X}"
    killed = []
    project_bin = str(ROOT / "venv" / "bin" / "uvicorn")
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/net/tcp") as fh:
                for line in fh.readlines()[1:]:
                    parts = line.split()
                    if len(parts) > 3 and parts[3] == "0A":
                        if parts[1].split(":")[1] == hex_port:
                            os.kill(int(pid), 9)
                            killed.append(pid)
        except (OSError, ValueError, PermissionError):
            continue
    try:
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as fh:
                    cmd = fh.read().replace(b"\x00", b" ").decode(errors="replace")
            except (OSError, PermissionError):
                continue
            if "spawn_main" in cmd or (project_bin in cmd and "notification" in cmd):
                os.kill(int(pid), 9)
                killed.append(pid)
    except (OSError, ValueError):
        pass
    if killed:
        print(f"Killed stuck process(es) on port {PORT}: {', '.join(killed)}")
        time.sleep(2)


def ensure_server() -> bool:
    if server_up():
        return True

    sock = __import__("socket").socket()
    try:
        sock.bind(("127.0.0.1", PORT))
        port_free = True
    except OSError:
        port_free = False
    finally:
        sock.close()

    if not port_free:
        kill_port_holder()

    print(f"Starting server at {BASE_URL}...")
    log = open(LOG_FILE, "ab")
    cmd = [str(ROOT / "start_server.sh")]
    if not (ROOT / "start_server.sh").exists():
        cmd = [str(ROOT / "venv" / "bin" / "uvicorn"), "app.main:app",
               "--host", "127.0.0.1", "--port", str(PORT)]
    subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                     start_new_session=True)

    for _ in range(30):
        time.sleep(1)
        if server_up():
            print(f"Server ready at {BASE_URL}")
            return True
    print(f"Server failed to start. Check {LOG_FILE}", file=sys.stderr)
    return False


def load_env() -> dict:
    env = {}
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def apply_auth_from_env() -> None:
    """Export NOTIFICATION_API_KEY from .env so every request carries X-API-Key."""
    env = load_env()
    if env.get("AUTH_ENABLED", "false").lower() == "true":
        key = env.get("AUTH_API_KEY", "")
        if key and "change-me" not in key:
            os.environ.setdefault("NOTIFICATION_API_KEY", key)


def config_check() -> None:
    env = load_env()
    mock = env.get("MOCK_MODE", "true").lower() == "true"
    if mock:
        print("! MOCK MODE is ON - messages are simulated, NOTHING is actually sent.")
        print("  To receive real messages: set MOCK_MODE=false in .env and add your")
        print("  Azure Communication Services connection string (covers all 3 channels).")
        print()
        return

    conn = (env.get("AZURE_COMMUNICATION_CONNECTION_STRING")
            or env.get("COMMUNICATION_SERVICES_CONNECTION_STRING") or "")
    if not conn or "your_" in conn:
        print("! MOCK_MODE=false but the Azure connection string is missing/placeholder")
        print("  in .env. Real sends will fail until you add it (Azure portal ->")
        print("  Communication Services -> Keys -> Connection string).")
        print()
        return
    if not env.get("AZURE_SMS_FROM"):
        print("  (sms) AZURE_SMS_FROM is empty - SMS sends will fail")
    if not env.get("AZURE_EMAIL_FROM"):
        print("  (email) AZURE_EMAIL_FROM is empty - Email sends will fail")
    wa_channel = env.get("AZURE_WHATSAPP_CHANNEL_ID") or env.get("WHATSAPP_CHANNEL_ID")
    if not wa_channel:
        print("  (whatsapp) WHATSAPP_CHANNEL_ID is empty - WhatsApp sends will fail")
    if not (env.get("WHATSAPP_TEMPLATE_NAME") or "").strip():
        print("  (whatsapp) WHATSAPP_TEMPLATE_NAME is unset - first messages to new")
        print("  contacts need a Meta-approved template or they will be rejected")
    if env.get("AUTH_ENABLED", "false").lower() == "true":
        key = env.get("AUTH_API_KEY", "")
        if not key or "change-me" in key:
            print("  (auth) AUTH_ENABLED=true but AUTH_API_KEY is unset/placeholder -")
            print("  set a real secret or every API call returns 401")
    print()
    print("  Note: WhatsApp outbound to a new contact needs an approved Meta")
    print("  template; free text only works inside a 24h session window.")
    print()


# ---------------------------------------------------------------- actions

TEMPLATES_DIR = ROOT / "templates" / "email"
PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_\-]+)\s*\}\}")


def template_placeholders(name: str) -> list | None:
    """Sorted unique {{placeholders}} of a template, or None if it doesn't exist."""
    try:
        content = (TEMPLATES_DIR / f"{name}.html").read_text(encoding="utf-8")
    except OSError:
        return None
    return list(dict.fromkeys(PLACEHOLDER_RE.findall(content)))


FIELD_LABELS = {
    # Links - labelled so you always know WHICH link you are about to send.
    "join_url": "Interview/Meeting join link",
    "tracking_url": "Package tracking link",
    "offer_url": "Offer letter link",
    "upload_url": "Document upload link",
    "portal_url": "Onboarding portal link",
    "jd_url": "Job description link",
    "candidate_name": "Candidate name",
    "candidate_email": "Candidate email",
    "customer": "Client company",
    "role": "Role applied for",
}


def _field_label(field_name: str) -> str:
    label = FIELD_LABELS.get(field_name)
    return f" ({label})" if label else ""


def maybe_load_sheet_row(template: str | None = None) -> tuple[str | None, dict]:
    """Optionally pull a person's data from a Google Sheet at send time."""
    answer = input("Load data from a Google Sheet? [y/N]: ").strip().lower()
    if answer != "y":
        return None, {}
    try:
        ref = choose_sheet_ref(template)
        if not ref:
            return None, {}
        match = input("Match column=value (e.g. candidate_email=you@gmail.com): ").strip()
        key, _, value = match.partition("=")
        if "=" not in match:
            raise ValueError("match must be COLUMN=value")
        sheet_ref, tab = resolve_sheet_ref(ref)
        rows = fetch_sheet_rows(sheet_ref, tab)
        row = pick_row(rows, key.strip(), value.strip())
        if row is None:
            print(f"! No matching row for '{match}'. Continuing with manual entry.")
            return None, {}
        contact = row[find_email_column(row)] if find_email_column(row) else None
        print(f"Loaded row: {row.get('candidate_name') or next(iter(row.values()))}")
        return contact, row
    except Exception as exc:  # noqa: BLE001
        print(f"! Could not load sheet ({exc}). Continuing with manual entry.")
        return None, {}


def ask_template_data(template: str, prefilled: dict | None = None) -> dict:
    """Prompt for every {{placeholder}}, pre-filling values loaded from a sheet."""
    placeholders = template_placeholders(template) or []
    fields = [p for p in placeholders if p not in ("body", "subject")]
    prefilled = prefilled or {}
    variables: dict = {}
    if not fields:
        return variables
    print(f"Fill in data for '{template}' (Enter keeps the [sheet] value / leaves blank):")
    for field_name in fields:
        existing = prefilled.get(field_name, "")
        suffix = f" [{existing}]" if existing else ""
        value = input(f"  {field_name}{_field_label(field_name)}{suffix}: ").strip()
        if value:
            variables[field_name] = value
        elif existing:
            variables[field_name] = existing
    return variables


def list_templates() -> None:
    """Show every email template plus the {{placeholders}} it accepts."""
    if not TEMPLATES_DIR.is_dir():
        print("No templates directory - the built-in layout is used for all emails.")
        return
    files = sorted(TEMPLATES_DIR.glob("*.html"))
    if not files:
        print("No templates found in templates/email/ - built-in layout is used.")
        return
    placeholder_re = re.compile(r"\{\{\s*([A-Za-z0-9_\-]+)\s*\}\}")
    print("Email templates (use with: send email <to> <message> <template>):")
    for f in files:
        names = sorted(set(placeholder_re.findall(f.read_text(encoding="utf-8"))))
        print(f"  {f.stem:<26} placeholders: {', '.join('{{%s}}' % n for n in names)}")
    print()


# ------------------------------------------------------- google sheets

SHEET_ID_RE = re.compile(r"/spreadsheets/d/([A-Za-z0-9_\-]+)")


def normalize_header(name: str) -> str:
    """'Candidate Email ' -> 'candidate_email' so headers map to placeholders."""
    return re.sub(r"[^a-z0-9_]+", "_", name.strip().lower()).strip("_")


# ------------------------------------------------------- named sheets
#
# Different data belongs in different sheets: billing rows in one tab,
# interview candidates in another. Each source gets a name in .env:
#
#   SHEET_BILLING=<spreadsheet-url-or-id>|Billing
#   SHEET_INTERVIEW=<spreadsheet-url-or-id>|Interviews
#
# ...and is then used everywhere by that name instead of pasting URLs.

SHEET_KEY_RE = re.compile(r"SHEET_([A-Za-z0-9_]+)")


def load_named_sheets() -> dict[str, str]:
    """Named sheets from .env keys like SHEET_BILLING=<url-or-id>[|TabName]."""
    sheets = {}
    for key, value in load_env().items():
        match = SHEET_KEY_RE.fullmatch(key)
        if match and value.strip():
            sheets[match.group(1).lower()] = value.strip()
    return sheets


def resolve_sheet_ref(sheet_ref: str) -> tuple[str, str | None]:
    """Resolve '<name>[|Tab]' into (url_or_id, tab).

    A name must match a SHEET_<NAME> entry in .env; raw URLs/IDs pass through.
    An explicit '|TabName' on the CLI argument wins over any tab baked into
    the .env entry.
    """
    ref, cli_tab = sheet_ref.strip(), None
    if "|" in ref:
        ref, _, cli_tab = ref.rpartition("|")
        ref, cli_tab = ref.strip(), cli_tab.strip()
    entry = load_named_sheets().get(ref.lower())
    if not entry:
        return (f"{ref}|{cli_tab}" if cli_tab else ref), cli_tab
    base, _, env_tab = entry.partition("|")
    return base.strip(), cli_tab or env_tab.strip() or None


def choose_sheet_ref(template: str | None = None) -> str:
    """Ask which sheet to use: a configured name/number or a pasted URL/ID.

    When the template name contains a configured sheet's name (e.g. template
    interview_confirmation vs sheet 'interview') that one is the default.
    """
    named = load_named_sheets()
    if not named:
        return input("Sheet URL or ID (append |TabName if needed): ").strip()
    names = list(named)
    default = next((n for n in names if n in (template or "").lower()), None)
    print("Sheets configured in .env:")
    for idx, name in enumerate(names, 1):
        print(f"  {idx}={name}" + (" (default)" if name == default else ""))
    prompt = f"Which sheet? [1-{len(names)}"
    prompt += f" or Enter={default}]" if default else " or paste a URL]"
    choice = input(prompt + " ").strip()
    if not choice and default:
        return named[default]
    if choice.isdigit() and 1 <= int(choice) <= len(names):
        return named[names[int(choice) - 1]]
    return choice


def do_list_sheets() -> None:
    """Show every named sheet saved in .env."""
    named = load_named_sheets()
    if not named:
        print("No sheets configured yet. Keep each data set in its own tab/sheet")
        print("by adding lines like these to .env:")
        print("  SHEET_BILLING=<spreadsheet-url-or-id>|Billing")
        print("  SHEET_INTERVIEW=<spreadsheet-url-or-id>|Interviews")
        print("Then use them by name:")
        print("  python3 notification_cli.py sheet order_shipped billing customer_email=x@y.com")
        print("  python3 notification_cli.py sheet interview_confirmation interview candidate_email=x@y.com")
        return
    print("Sheets configured in .env (use by name with the sheet command):")
    for name, entry in sorted(named.items()):
        print(f"  {name:<14} {entry}")
    print()


def list_sheet_tabs(sheet_id: str) -> list[tuple[str, str]]:
    """Return [(name, gid)] for a link-shared spreadsheet, best effort."""
    url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/htmlview"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            page = resp.read().decode("utf-8", errors="replace")
    except Exception:
        return []
    pairs = re.findall(r'\{name:\s*"([^"]+)"[^{}]*?gid:\s*"(\d+)"', page)
    seen: dict[str, str] = {}
    for name, gid in pairs:
        seen.setdefault(name.strip(), gid)
    return list(seen.items())


def fetch_sheet_rows(sheet_ref: str, tab: str | None = None) -> list[dict]:
    """Download a link-shared Google Sheet as rows of normalized-key dicts.

    Accepts a full sheet URL or a bare spreadsheet ID. Only the CSV export is
    requested, so even very large sheets are streamed efficiently; filtering
    happens locally on the downloaded text. When ``tab`` is given it must
    exist - Google otherwise falls back to the FIRST sheet silently, which we
    refuse so you never email data from the wrong tab.
    """
    match = SHEET_ID_RE.search(sheet_ref)
    sheet_id = match.group(1) if match else sheet_ref.strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{15,}", sheet_id):
        raise ValueError(f"'{sheet_ref}' does not look like a Google Sheets URL or ID.")
    params = ["tqx=out:csv"]
    if tab:
        tabs = list_sheet_tabs(sheet_id)
        canonical = next(
            (name for name, _ in tabs if name.lower() == tab.lower()), None
        )
        if canonical is None and tabs:
            names = ", ".join(name for name, _ in tabs)
            raise ValueError(
                f"Tab '{tab}' not found in this spreadsheet. Available tabs: {names}"
            )
        gid = next((gid for name, gid in tabs if name == canonical), None)
        if canonical:
            params.append("sheet=" + urllib.parse.quote(canonical))
        elif not tabs:
            # Could not read the tab list (layout change/permission) - pass
            # the name through and let Google decide.
            params.append("sheet=" + urllib.parse.quote(tab))
        if gid:
            params.append("gid=" + urllib.parse.quote(gid))
    url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/gviz/tq?{'&'.join(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "notification-cli"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        content_type = resp.headers.get("Content-Type", "")
        data = resp.read().decode("utf-8", errors="replace")
    if "text/csv" not in content_type and not data.lstrip().startswith('"'):
        # Link sharing off -> Google returns the HTML login page instead.
        raise PermissionError(
            "Google returned an HTML page instead of CSV - set the sheet to "
            "'Anyone with the link: Viewer' in Share."
        )
    reader = csv.DictReader(io.StringIO(data))
    return [
        {(k or "").strip(): (v or "").strip() for k, v in row.items() if k is not None}
        for row in reader
        if any((v or "").strip() for v in row.values())
    ]


def pick_row(rows: list[dict], key: str, value: str) -> dict | None:
    """First row whose normalized '<key>' column equals value (case-insensitive)."""
    wanted = normalize_header(key)
    target = value.strip().lower()
    for row in rows:
        normalized = {normalize_header(k): v for k, v in row.items()}
        if normalized.get(wanted, "").strip().lower() == target:
            return normalized
    return None


def find_email_column(row: dict) -> str | None:
    for candidate in ("email", "recipient", "candidate_email", "contact"):
        if row.get(candidate):
            return candidate
    for col, val in row.items():
        if "email" in col and val:
            return col
    return None


def do_sheet_send(template: str, sheet_ref: str, match: str, email_column: str | None = None) -> None:
    if "=" not in match:
        print("Error: match must be COLUMN=value, e.g. candidate_email=you@gmail.com")
        sys.exit(1)
    key, _, value = match.partition("=")

    # <sheet-name-or-id>[|TabName] - a configured name resolves via .env.
    sheet_ref, tab = resolve_sheet_ref(sheet_ref)

    print(f"Fetching sheet...")
    try:
        rows = fetch_sheet_rows(sheet_ref, tab)
    except PermissionError as exc:
        print(f"Error: {exc}")
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001
        print(f"Error: could not download sheet ({exc})")
        sys.exit(1)
    if not rows:
        print("Error: sheet has no data rows.")
        sys.exit(1)

    row = pick_row(rows, key, value)
    if row is None:
        available = sorted({c for r in rows[:50] for c in r})
        print(f"Error: no row where {key} = '{value}'.")
        print(f"Columns found: {', '.join(available)}")
        sys.exit(1)

    contact_col = email_column or find_email_column(row)
    if not contact_col:
        print("Error: could not find an email column. Pass one explicitly:")
        print(f"  ... {match} <email_column_name>")
        sys.exit(1)
    contact = row[contact_col]

    variables = dict(row)
    subject = variables.pop("subject", None) or None
    # Keep body/header in `variables` so templates that render {{body}} /
    # {{header}} get them; message doubles as the plain-text fallback.
    message = variables.get("message", "") or variables.get("body", "") or ""

    # Sensible auto-subject when the sheet has no subject column.
    if not subject:
        name = variables.get("candidate_name") or ""
        cust = variables.get("customer") or ""
        rnd = variables.get("round") or ""
        if variables.get("interview_id") or variables.get("join_url"):
            parts = [p for p in ("Interview Confirmation", name, cust, rnd) if p]
            subject = " - ".join(parts)

    print(f"Row matched ({key} = {value}) -> sending '{template}' to {contact}")
    for field_name in sorted(variables):
        if variables[field_name]:
            print(f"  {field_name}: {variables[field_name]}")
    if sys.stdin.isatty():
        answer = input("Send this email? [y/N]: ").strip().lower()
        if answer != "y":
            print("Cancelled.")
            return
    do_send("email", contact, message, template, subject, variables)


def do_send(
    channel: str,
    contact: str,
    message: str,
    template: str | None = None,
    subject: str | None = None,
    variables: dict | None = None,
) -> None:
    body = {"channel": channel, "contact": contact, "message": message}
    if channel == "email":
        if template:
            body["template"] = template
        if subject:
            body["subject"] = subject
        if variables:
            body["vars"] = variables
    code, resp = http("POST", "/send", body)
    if code != 202 or not resp.get("message_id"):
        detail = resp.get("detail", resp)
        print(f"Error: {detail}")
        sys.exit(1)
    mid = resp["message_id"]
    suffix = f" (template: {template})" if template and channel == "email" else ""
    print(f"Queued for {channel} -> {contact}{suffix}")
    print(f"Message id  : {mid}")
    print(f"Check status: python3 notification_cli.py status {mid}")
    if VERBOSE:
        print(json.dumps(resp, indent=2))


def do_status(message_id: str) -> None:
    code, body = http("GET", f"/status/{message_id}")
    if code == 404:
        print(f"Message {message_id} not found.")
        sys.exit(1)
    if code != 200:
        print(f"Error: {body.get('detail', body)}")
        sys.exit(1)
    status = body.get("status", "")
    marks = {"delivered": "DELIVERED", "failed": "FAILED",
             "sent": "SENT", "queued": "QUEUED"}
    print(f"Status: {marks.get(status, status)}")
    print(f"channel      : {body.get('channel')}")
    print(f"contact      : {body.get('contact')}")
    print(f"provider     : {body.get('provider')}")
    print(f"error        : {body.get('error')}")
    print(f"updated at   : {body.get('updated_at')}")
    if VERBOSE:
        print(json.dumps(body, indent=2))


def interactive() -> None:
    ensure_server()
    config_check()
    print("Notification Service CLI")
    print("------------------------")
    while True:
        choice = input("What do you want to do? (1=send 2=check status 3=quit): ").strip()
        if choice == "1":
            channel = input("Channel (whatsapp/sms/email): ").strip().lower()
            contact_hint = "Contact (phone or email"
            if channel == "email":
                contact_hint += " - leave BLANK to take from sheet)"
            contact = input(contact_hint + "): ").strip()
            template = None
            subject = None
            variables = None
            sheet_vars: dict = {}
            if channel == "email":
                subject = input("Subject (blank = 'Notification'): ").strip() or None
                template = input("Template (blank = default, 'list' shows options): ").strip() or None
                while template == "list":
                    list_templates()
                    template = input("Template: ").strip() or None
                if template and template_placeholders(template) is None:
                    print(f"! No template named '{template}' - falling back to the default layout.")
                    template = None
                if template:
                    sheet_contact, sheet_vars = maybe_load_sheet_row(template)
                    if not contact and sheet_contact:
                        contact = sheet_contact
                        print(f"Recipient from sheet: {contact}")
            message = input(
                "Message"
                + (" (fills {{body}})" if template else "")
                + ": "
            ).strip()
            if channel == "email" and template:
                variables = ask_template_data(template, sheet_vars)
            if not contact:
                print("Error: no recipient (enter a contact or load one from the sheet).")
                continue
            for link_field in ("join_url", "tracking_url", "offer_url", "upload_url", "portal_url", "jd_url"):
                if variables and variables.get(link_field):
                    print(f"Link included -> {link_field}: {variables[link_field]}")
            do_send(channel, contact, message, template, subject, variables)
            print()
        elif choice == "2":
            mid = input("Message id: ").strip()
            do_status(mid)
            print()
        elif choice == "3":
            print("Bye!")
            return
        elif UUID_RE.match(choice):
            do_status(choice)
            print()
        else:
            print("Pick 1, 2 or 3 (or paste a message id).")


# ---------------------------------------------------------------- main

def usage() -> None:
    print(__doc__)
    print("  -v/--verbose  show the full API response")


def main() -> None:
    global VERBOSE
    args = [a for a in sys.argv[1:] if not (a == "-v" or a == "--verbose")]
    VERBOSE = "-v" in sys.argv or "--verbose" in sys.argv
    apply_auth_from_env()

    if "-h" in sys.argv or "--help" in sys.argv:
        usage()
        return

    if not args:
        interactive()
        return

    cmd, *rest = args
    if cmd == "send" and len(rest) >= 3:
        ensure_server()
        channel, contact, message = rest[0], rest[1], rest[2]
        template = rest[3] if len(rest) > 3 else None
        subject = None
        variables = None
        if channel == "email" and template:
            if template_placeholders(template) is None:
                print(f"! No template named '{template}' - falling back to default layout.")
                template = None
            elif sys.stdin.isatty():
                subject = input("Subject (blank = 'Notification'): ").strip() or None
                variables = ask_template_data(template)
        do_send(channel, contact, message, template, subject, variables)
    elif cmd == "sheet" and len(rest) >= 3:
        ensure_server()
        # sheet <template> <name-or-url-or-id> col=value [email_column]
        do_sheet_send(rest[0], rest[1], rest[2], rest[3] if len(rest) > 3 else None)
    elif cmd == "sheets":
        do_list_sheets()
    elif cmd == "status" and rest:
        ensure_server()
        do_status(rest[0])
    elif cmd == "templates":
        list_templates()
    else:
        usage()
        sys.exit(1)


if __name__ == "__main__":
    main()



    