"""Fetch upcoming Google Calendar events via Google's Workspace MCP server or gwscli.

Compliant with the Google Workspace AI Tools Addendum (Nov 2026 / enforced Feb 1, 2027):
  * Connects to Google's official Calendar MCP server
    (`https://calendarmcp.googleapis.com/mcp/v1`) using JSON-RPC 2.0 (`list_events`),
    or optionally invokes the official Workspace CLI (`gwscli`).
  * Uses user-delegated OAuth 2.0 credentials (configure your OAuth client for an
    AI-powered agent in Google Cloud Console and run `scripts/authorize_google.py`).
  * Never persists or caches Calendar event data to disk.
"""

from __future__ import annotations

import json
import logging
import subprocess
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import httpx
from google.auth.transport.requests import Request
from google.oauth2 import service_account
from google.oauth2.credentials import Credentials

from .config import settings
from .timeutil import local_tz, now, spoken_day, spoken_time

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/calendar.readonly"]


@dataclass
class CalendarEvent:
    summary: str
    start: datetime | date
    all_day: bool
    location: str = ""

    def spoken(self, today: date) -> str:
        if self.all_day:
            when = spoken_day(self.start, today)
            text = f"{self.summary}, all day {when}"
        else:
            when = spoken_day(self.start.date(), today)
            text = f"{self.summary}, {when} at {spoken_time(self.start)}"
        if self.location:
            text += f" at {self.location.split(',')[0]}"
        return text

    def spoken_short(self, today: date) -> str:
        """Concise phrasing like 'Electrician at 12 PM' or 'Concert tomorrow at 3 PM'."""
        if self.all_day:
            when = spoken_day(self.start, today)
            return f"{self.summary} {when}"
        when = spoken_day(self.start.date(), today)
        t = spoken_time(self.start)
        if when == "today":
            return f"{self.summary} at {t}"
        return f"{self.summary} {when} at {t}"


def _access_token() -> str:
    """Return a valid OAuth 2.0 Bearer access token for Google Workspace MCP."""
    if settings.google_service_account_file:
        creds = service_account.Credentials.from_service_account_file(
            settings.google_service_account_file, scopes=SCOPES
        )
        if not creds.valid or not creds.token:
            creds.refresh(Request())
        if not creds.token:
            raise RuntimeError("Failed to obtain access token from service account credentials")
        return creds.token

    token_file = settings.google_token_file
    if not token_file.exists():
        raise RuntimeError(
            f"No Google token at {token_file}. Run scripts/authorize_google.py "
            "with your AI-agent OAuth client (or set GOOGLE_CALENDAR_TRANSPORT=gwscli)."
        )
    creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)
    if not creds.valid or not creds.token:
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            token_file.write_text(creds.to_json())
            try:
                token_file.chmod(0o600)
            except OSError:
                pass
        else:
            raise RuntimeError("Google token is invalid; re-run scripts/authorize_google.py")
    if not creds.token:
        raise RuntimeError("Google OAuth credentials did not yield an access token")
    return creds.token


def _parse_mcp_response(resp: httpx.Response) -> dict[str, Any]:
    """Parse a JSON-RPC 2.0 response from Streamable HTTP (JSON or SSE)."""
    content_type = resp.headers.get("content-type", "").lower()
    if "text/event-stream" in content_type:
        last_payload: dict[str, Any] | None = None
        for line in resp.text.splitlines():
            line = line.strip()
            if not line.startswith("data:"):
                continue
            raw = line[5:].strip()
            if not raw or raw == "[DONE]":
                continue
            try:
                last_payload = json.loads(raw)
            except json.JSONDecodeError:
                continue
        if last_payload is None:
            raise RuntimeError("Google Calendar MCP returned an empty event stream")
        return last_payload
    return resp.json()


def _extract_event_items(payload: Any) -> list[dict[str, Any]]:
    """Extract raw event dicts from an MCP tool result or gwscli JSON output."""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []

    if "error" in payload and payload["error"]:
        raise RuntimeError(f"Google Calendar MCP error: {payload['error']}")

    result = payload.get("result", payload)
    if isinstance(result, dict):
        if result.get("isError"):
            raise RuntimeError(f"Google Calendar MCP tool error: {result}")
        structured = result.get("structuredContent")
        if isinstance(structured, dict):
            for key in ("items", "events"):
                if isinstance(structured.get(key), list):
                    return structured[key]
        if isinstance(structured, list):
            return structured

        for key in ("items", "events"):
            if isinstance(result.get(key), list):
                return result[key]

        content = result.get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    text = block.get("text", "").strip()
                    if not text:
                        continue
                    try:
                        parsed = json.loads(text)
                    except json.JSONDecodeError:
                        continue
                    items = _extract_event_items(parsed)
                    if items:
                        return items

    return []


def _parse_events(items: list[dict[str, Any]]) -> list[CalendarEvent]:
    tz = local_tz()
    events: list[CalendarEvent] = []
    for item in items:
        start = item.get("start", {})
        if isinstance(start, dict):
            if "dateTime" in start:
                start_value: datetime | date = datetime.fromisoformat(start["dateTime"]).astimezone(tz)
                all_day = False
            elif "date" in start:
                start_value = date.fromisoformat(start["date"])
                all_day = True
            else:
                continue
        elif isinstance(start, str):
            if "T" in start:
                start_value = datetime.fromisoformat(start).astimezone(tz)
                all_day = False
            else:
                start_value = date.fromisoformat(start)
                all_day = True
        else:
            continue

        events.append(
            CalendarEvent(
                summary=item.get("summary", "Untitled event"),
                start=start_value,
                all_day=all_day,
                location=item.get("location", ""),
            )
        )
    return events


def _fetch_via_mcp(count: int) -> list[CalendarEvent]:
    token = _access_token()
    arguments: dict[str, Any] = {
        "pageSize": count,
        "orderBy": "startTime",
    }
    if settings.calendar_id and settings.calendar_id != "primary":
        arguments["calendarId"] = settings.calendar_id
    if settings.timezone:
        arguments["timeZone"] = settings.timezone

    rpc_body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "list_events",
            "arguments": arguments,
        },
    }
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }

    with httpx.Client(timeout=settings.google_calendar_mcp_timeout) as client:
        resp = client.post(settings.google_calendar_mcp_url, json=rpc_body, headers=headers)
        resp.raise_for_status()
        payload = _parse_mcp_response(resp)

    items = _extract_event_items(payload)
    return _parse_events(items)


def _fetch_via_gwscli(count: int) -> list[CalendarEvent]:
    cmd = [
        settings.gwscli_bin,
        "calendar",
        "list",
        "--max",
        str(count),
        "--json",
    ]
    if settings.calendar_id and settings.calendar_id != "primary":
        cmd += ["--calendar-id", settings.calendar_id]

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=settings.google_calendar_mcp_timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"gwscli failed (exit {proc.returncode}): {proc.stderr.strip()}")
    payload = json.loads(proc.stdout)
    items = _extract_event_items(payload)
    return _parse_events(items)


def get_upcoming_events(count: int | None = None) -> list[CalendarEvent]:
    """Blocking call - run in a thread from async code."""
    count = count or settings.calendar_event_count
    transport = settings.google_calendar_transport
    if transport == "gwscli":
        events = _fetch_via_gwscli(count)
    elif transport == "mcp":
        events = _fetch_via_mcp(count)
    else:
        raise RuntimeError(
            f"Unsupported GOOGLE_CALENDAR_TRANSPORT={transport!r}. Use 'mcp' or 'gwscli'."
        )

    log.info("Fetched %d calendar events via %s", len(events), transport)
    return events
