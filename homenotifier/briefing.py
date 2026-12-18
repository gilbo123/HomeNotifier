"""Arrival notifications: upcoming calendar events plus BYD battery/weather by exception."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from . import byd, calendar_client, llm, speaker, weather
from .config import settings
from .speaker import Pause, Script
from .timeutil import now

log = logging.getLogger(__name__)


def _template_calendar(events: list[str]) -> str:
    """Concise fallback when Ollama is unavailable: 'Electrician at 12 PM, Concert at 3 PM.'"""
    if not events:
        return ""
    return ", ".join(events) + "."


@dataclass
class Briefing:
    greeting: str
    battery_percent: float
    low_battery: bool
    weather_favourable: bool
    weather_parts: list[str] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    calendar_summary: str = ""
    used_llm: bool = False
    calendar_error: str | None = None

    @property
    def should_notify(self) -> bool:
        """Notify if there are upcoming calendar events, low BYD battery, or unfavourable weather."""
        return bool(self.events) or self.low_battery or not self.weather_favourable

    @property
    def weather_summary(self) -> str:
        return " ".join(self.weather_parts)

    def script(self) -> Script:
        """Build the spoken script with crisp pauses, or empty if nothing needs announcing."""
        if not self.should_notify:
            return []

        heading_pause = Pause(settings.tts_heading_pause_ms)
        sentence_pause = Pause(settings.tts_heading_pause_ms)
        section_pause = Pause(settings.tts_section_pause_ms)

        script: Script = [self.greeting]
        sections: list[Script] = []

        if self.low_battery:
            sections.append(
                [
                    "Battery.",
                    heading_pause,
                    f"BYD battery is at {round(self.battery_percent)} percent.",
                ]
            )

        if not self.weather_favourable:
            weather_section: Script = ["Weather.", heading_pause]
            for idx, part in enumerate(self.weather_parts):
                if idx > 0:
                    weather_section.append(sentence_pause)
                weather_section.append(part)
            sections.append(weather_section)

        if self.calendar_summary:
            sections.append(
                [
                    "Calendar.",
                    heading_pause,
                    self.calendar_summary,
                ]
            )

        for section in sections:
            script.append(section_pause)
            script.extend(section)

        return script

    @property
    def message(self) -> str:
        """Readable text version of the script (pauses shown as ' ... '). Empty if silent."""
        return " ".join("..." if isinstance(i, Pause) else i for i in self.script())


async def _fetch_calendar_safe() -> tuple[list[calendar_client.CalendarEvent], str | None]:
    try:
        events = await asyncio.to_thread(calendar_client.get_upcoming_events)
        return events, None
    except Exception as exc:  # noqa: BLE001 - still announce low battery / bad weather
        log.warning("Calendar unavailable: %s", exc)
        return [], str(exc)


async def build_briefing() -> Briefing:
    """Fetch BYD battery, weather, and next calendar events concurrently."""
    today = now().date()
    battery_percent, weather_res, (raw_events, calendar_error) = await asyncio.gather(
        byd.get_battery_percentage(),
        weather.get_weather(),
        _fetch_calendar_safe(),
    )

    low_battery = battery_percent < settings.byd_low_battery_percent
    weather_favourable = weather_res.is_favourable

    events = [e.spoken_short(today) for e in raw_events[: settings.calendar_event_count]]
    calendar_summary = _template_calendar(events)
    used_llm = False

    if events:
        try:
            polished = await llm.format_calendar(events)
            if polished:
                calendar_summary = polished
                used_llm = True
        except Exception as exc:  # noqa: BLE001 - keep crisp template fallback
            log.warning("Ollama calendar formatting failed (%s); using template", exc)

    return Briefing(
        greeting=f"Welcome home, {settings.owner_name}.",
        battery_percent=battery_percent,
        low_battery=low_battery,
        weather_favourable=weather_favourable,
        weather_parts=weather_res.spoken_parts(),
        events=events,
        calendar_summary=calendar_summary,
        used_llm=used_llm,
        calendar_error=calendar_error,
    )


async def announce() -> Briefing:
    """Build briefing and speak if calendar has events or an exception condition applies."""
    b = await build_briefing()
    if not b.should_notify:
        log.info(
            "No notification needed (calendar clear, BYD battery=%.0f%% >= %.0f%%, weather favourable=True)",
            b.battery_percent,
            settings.byd_low_battery_percent,
        )
        return b

    await asyncio.to_thread(speaker.speak, b.script())
    return b
