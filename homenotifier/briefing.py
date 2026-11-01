"""Exception-based arrival notifications: speak only on low BYD battery or unfavourable weather."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from . import byd, speaker, weather
from .config import settings
from .speaker import Pause, Script

log = logging.getLogger(__name__)


@dataclass
class Briefing:
    greeting: str
    battery_percent: float
    low_battery: bool
    weather_favourable: bool
    weather_parts: list[str] = field(default_factory=list)

    @property
    def should_notify(self) -> bool:
        """Notify only by exception: BYD battery < threshold or weather is unfavourable."""
        return self.low_battery or not self.weather_favourable

    @property
    def weather_summary(self) -> str:
        return " ".join(self.weather_parts)

    def script(self) -> Script:
        """Build the spoken script with generous pauses, or empty if no exception applies."""
        if not self.should_notify:
            return []

        heading_pause = Pause(int(settings.tts_heading_pause_ms * 1.5))
        sentence_pause = Pause(settings.tts_section_pause_ms)
        section_pause = Pause(int(settings.tts_section_pause_ms * 1.5))

        script: Script = [
            self.greeting,
            section_pause,
        ]

        if self.low_battery:
            script += [
                "Battery.",
                heading_pause,
                f"BYD battery is at {round(self.battery_percent)} percent.",
            ]
            if not self.weather_favourable:
                script.append(section_pause)

        if not self.weather_favourable:
            script += ["Weather.", heading_pause]
            for idx, part in enumerate(self.weather_parts):
                if idx > 0:
                    script.append(sentence_pause)
                script.append(part)

        return script

    @property
    def message(self) -> str:
        """Readable text version of the script (pauses shown as ' ... '). Empty if silent."""
        return " ".join("..." if isinstance(i, Pause) else i for i in self.script())


async def build_briefing() -> Briefing:
    """Fetch BYD battery and weather concurrently; fail fast if either fails."""
    battery_percent, weather_res = await asyncio.gather(
        byd.get_battery_percentage(),
        weather.get_weather(),
    )

    low_battery = battery_percent < settings.byd_low_battery_percent
    weather_favourable = weather_res.is_favourable

    return Briefing(
        greeting=f"Welcome home, {settings.owner_name}.",
        battery_percent=battery_percent,
        low_battery=low_battery,
        weather_favourable=weather_favourable,
        weather_parts=weather_res.spoken_parts(),
    )


async def announce() -> Briefing:
    """Build briefing and speak only if at least one exception condition applies."""
    b = await build_briefing()
    if not b.should_notify:
        log.info(
            "No notification needed (BYD battery=%.0f%% >= %.0f%%, weather favourable=True)",
            b.battery_percent,
            settings.byd_low_battery_percent,
        )
        return b

    await asyncio.to_thread(speaker.speak, b.script())
    return b
