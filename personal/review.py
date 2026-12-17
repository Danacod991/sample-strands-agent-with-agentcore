"""Run on the operator's machine only. This is deliberately outside the runtime."""
import base64
import getpass
import hashlib
import json
import sys
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from urllib.request import Request, urlopen


def prepare(proposal):
    if not isinstance(proposal, dict) or not all(
        isinstance(x, str) and x.strip() for x in proposal.values()
    ):
        raise ValueError("Provide non-empty text fields")
    if proposal.get("action") == "send" and set(proposal) == {"action","to","subject","body"}:
        message = EmailMessage()
        message["To"] = proposal["to"]
        message["Subject"] = proposal["subject"]
        if len(message["To"].addresses) != 1 or not message["To"].addresses[0].domain:
            raise ValueError("Exactly one recipient is required")
        message.set_content(proposal["body"])
        data = {"raw":base64.urlsafe_b64encode(message.as_bytes()).decode()}
        return "https://gmail.googleapis.com/gmail/v1/users/me/messages/send", data
    if proposal.get("action") == "event" and set(proposal) == {"action","summary","start","end"}:
        start, end = (datetime.fromisoformat(proposal[k]) for k in ("start","end"))
        if not start.tzinfo or not end.tzinfo or start >= end:
            raise ValueError("Use ordered times with explicit UTC offsets")
        return "https://www.googleapis.com/calendar/v3/calendars/primary/events", {
            "summary":proposal["summary"], "start":{"dateTime":start.isoformat()},
            "end":{"dateTime":end.isoformat()}}
    raise ValueError("Only one email or one personal event without attendees is supported")


def review(proposal, execute=False):
    url, data = prepare(proposal)
    preview = json.dumps(proposal, ensure_ascii=True, indent=2, sort_keys=True)
    print(preview)
    if not execute:
        return
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise PermissionError("Interactive terminal required")
    code = hashlib.sha256(preview.encode()).hexdigest()[:10]
    if input(f"Type APPROVE {code} to perform this action once: ") != "APPROVE " + code:
        raise PermissionError("Cancelled")
    token = getpass.getpass("Short-lived Google access token for the intended account: ").strip()
    if not token:
        raise PermissionError("No token provided")
    request = Request(url, data=json.dumps(data).encode(), headers={
        "Authorization":"Bearer " + token, "Content-Type":"application/json"})
    with urlopen(request, timeout=15) as response:
        print("Provider returned", response.status, "ID", json.load(response).get("id"))


if __name__ == "__main__":
    if len(sys.argv) not in (2,3) or (len(sys.argv)==3 and sys.argv[2] != "--execute"):
        sys.exit("Usage: python personal/review.py proposal.json [--execute]")
    review(json.loads(Path(sys.argv[1]).read_text()), len(sys.argv)==3)
