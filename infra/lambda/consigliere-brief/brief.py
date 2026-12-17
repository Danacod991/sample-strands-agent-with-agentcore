"""Build a bounded private snapshot. No model, sends, email bodies or log payloads."""
import json
import os
from datetime import datetime, time, timedelta
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


def request(url, params, bearer=None):
    data = urlencode(params).encode()
    if bearer:
        req = Request(url + "?" + data.decode(), headers={"Authorization": "Bearer " + bearer})
    else:
        req = Request(url, data=data)
    with urlopen(req, timeout=8) as response:
        return json.load(response)


def snapshot(now, token, fetch=request):
    end = datetime.combine(now.date() + timedelta(days=1), time.min, tzinfo=now.tzinfo)
    events = fetch("https://www.googleapis.com/calendar/v3/calendars/primary/events", {
        "timeMin": now.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true",
        "orderBy": "startTime", "maxResults": 8, "fields": "items(start,summary),nextPageToken"
    }, token)
    mail = fetch("https://gmail.googleapis.com/gmail/v1/users/me/messages", {
        "q": "in:inbox is:unread newer_than:1d", "maxResults": 50,
        "fields": "messages(id),nextPageToken"
    }, token)
    report = {"generated": now.isoformat(), "unread_inbox_last_24h": len(mail.get("messages", [])),
              "mail_truncated": bool(mail.get("nextPageToken")),
              "calendar_truncated": bool(events.get("nextPageToken")), "remaining_today": []}
    for row in events.get("items", [])[:8]:
        start = row.get("start", {})
        report["remaining_today"].append({"start": start.get("dateTime") or start.get("date"),
                                          "title": row.get("summary", "Busy")[:100]})
    while len(json.dumps(report, ensure_ascii=False).encode()) > 3950:
        report["remaining_today"].pop()
        report["calendar_truncated"] = True
    return json.dumps(report, ensure_ascii=False)


def handler(event, context):
    import boto3
    try:
        secret = boto3.client("secretsmanager").get_secret_value(SecretId=os.environ["SECRET_ARN"])
        creds = json.loads(secret["SecretString"])
        fields = {k: creds[k] for k in ("client_id", "client_secret", "refresh_token")}
        token = request("https://oauth2.googleapis.com/token",
                        dict(fields, grant_type="refresh_token"))["access_token"]
        report = snapshot(datetime.now(ZoneInfo(os.environ["TIME_ZONE"])), token)
        boto3.client("ssm").put_parameter(Name=os.environ["PARAMETER"], Type="SecureString",
                                          Value=report, Overwrite=True)
    except Exception:
        raise RuntimeError("Briefing failed. Check Google authorization and AWS permissions.") from None
    return {"stored": True}
