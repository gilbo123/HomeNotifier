"""Configuration loaded from environment variables (or a local .env file)."""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Load .env from the project root for manual runs. Under systemd the same file
# is supplied via EnvironmentFile=, and existing env vars are never overridden.
load_dotenv(PROJECT_ROOT / ".env", override=False)


def _strip_shell_value(raw: str) -> str:
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in {"'", '"'}:
        return raw[1:-1]
    # Strip trailing inline comments for unquoted values (e.g. FOO=bar # comment)
    if " #" in raw:
        raw = raw.split(" #", 1)[0].rstrip()
    return raw.strip("'\"")


def _load_bashrc_env() -> None:
    """Populate unset/blank BYD_* variables from common shell profile files."""
    candidates = [
        Path.home() / ".bashrc",
        Path.home() / ".bash_profile",
        Path.home() / ".profile",
        Path.home() / ".zshrc",
        Path.home() / ".zprofile",
        Path("/home/server/.bashrc"),
        Path("/home/server/.profile"),
        Path("/home/pi/.bashrc"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            try:
                for line in candidate.read_text(errors="ignore").splitlines():
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if line.startswith("export "):
                        line = line[7:].strip()
                    if "=" in line:
                        key, val = line.split("=", 1)
                        key = key.strip()
                        val = _strip_shell_value(val)
                        # Treat blank .env entries (e.g. BYD_USERNAME=) as unset so
                        # credentials exported in ~/.bashrc are never shadowed.
                        if key.startswith("BYD_") and val and not os.environ.get(key, "").strip():
                            os.environ[key] = val
            except Exception:
                pass

    # Remove empty BYD_* environment variables so pybyd's BydConfig.from_env()
    # never overrides its defaults with empty strings from EnvironmentFile=.env.
    for key in list(os.environ):
        if key.startswith("BYD_") and not os.environ[key].strip():
            del os.environ[key]


_load_bashrc_env()


def _str(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _int(name: str, default: int) -> int:
    value = _str(name)
    return int(value) if value else default


def _float(name: str, default: float | None) -> float | None:
    value = _str(name)
    return float(value) if value else default


def _bool(name: str, default: bool = False) -> bool:
    value = _str(name).lower()
    if not value:
        return default
    return value in {"1", "true", "yes", "on"}


def _list(name: str, default: list[str]) -> list[str]:
    raw = _str(name)
    if not raw:
        return list(default)
    items = [item.strip() for item in raw.split(",") if item.strip()]
    return items or list(default)


def _path(name: str, default: str) -> Path:
    p = Path(_str(name, default)).expanduser()
    return p if p.is_absolute() else PROJECT_ROOT / p


def detect_lan_ip() -> str:
    """Best-effort discovery of this machine's LAN IP (no packets are sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


@dataclass
class Settings:
    # --- Server ---
    host: str = field(default_factory=lambda: _str("HN_HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: _int("HN_PORT", 8765))
    auth_token: str = field(default_factory=lambda: _str("HN_AUTH_TOKEN"))
    # URL the speaker uses to fetch the generated MP3, e.g. http://192.168.1.50:8765
    public_base_url: str = field(default_factory=lambda: _str("HN_PUBLIC_BASE_URL"))
    audio_dir: Path = field(default_factory=lambda: _path("HN_AUDIO_DIR", "audio_cache"))
    log_level: str = field(default_factory=lambda: _str("HN_LOG_LEVEL", "INFO"))

    # --- Arrival behaviour ---
    owner_name: str = field(default_factory=lambda: _str("HN_OWNER_NAME", "Gilbert"))
    cooldown_minutes: int = field(default_factory=lambda: _int("HN_COOLDOWN_MINUTES", 30))
    arrival_delay_seconds: int = field(default_factory=lambda: _int("HN_ARRIVAL_DELAY_SECONDS", 20))
    # e.g. "22:00-07:00" - no announcements in this window. Empty = disabled.
    quiet_hours: str = field(default_factory=lambda: _str("HN_QUIET_HOURS"))
    timezone: str = field(default_factory=lambda: _str("HN_TIMEZONE"))

    # --- Google Calendar (via Google Workspace MCP server or gwscli) ---
    calendar_id: str = field(default_factory=lambda: _str("GOOGLE_CALENDAR_ID", "primary"))
    calendar_event_count: int = field(default_factory=lambda: _int("GOOGLE_CALENDAR_EVENT_COUNT", 3))
    # "mcp" (Google-hosted Calendar MCP server) or "gwscli" (official Workspace CLI)
    google_calendar_transport: str = field(
        default_factory=lambda: _str("GOOGLE_CALENDAR_TRANSPORT", "mcp").lower()
    )
    google_calendar_mcp_url: str = field(
        default_factory=lambda: _str(
            "GOOGLE_CALENDAR_MCP_URL", "https://calendarmcp.googleapis.com/mcp/v1"
        )
    )
    google_calendar_mcp_timeout: int = field(
        default_factory=lambda: _int("GOOGLE_CALENDAR_MCP_TIMEOUT_SECONDS", 30)
    )
    gwscli_bin: str = field(default_factory=lambda: _str("GWSCLI_BIN", "gwscli"))
    # Optional service account JSON key (for non-agentic/Workspace setups)
    google_service_account_file: str = field(default_factory=lambda: _str("GOOGLE_SERVICE_ACCOUNT_FILE"))
    # Recommended for Workspace MCP: user-delegated OAuth client flagged for AI-powered agent use
    google_oauth_client_file: Path = field(
        default_factory=lambda: _path("GOOGLE_OAUTH_CLIENT_FILE", "secrets/client_secret.json")
    )
    google_token_file: Path = field(default_factory=lambda: _path("GOOGLE_TOKEN_FILE", "secrets/token.json"))

    # --- Weather (Open-Meteo, no API key needed) ---
    latitude: float | None = field(default_factory=lambda: _float("WEATHER_LATITUDE", None))
    longitude: float | None = field(default_factory=lambda: _float("WEATHER_LONGITUDE", None))
    location_name: str = field(default_factory=lambda: _str("WEATHER_LOCATION_NAME"))

    # --- Ollama ---
    ollama_url: str = field(default_factory=lambda: _str("OLLAMA_URL", "http://127.0.0.1:11434"))
    ollama_model: str = field(default_factory=lambda: _str("OLLAMA_MODEL", "qwen2.5:1.5b"))
    ollama_timeout: int = field(default_factory=lambda: _int("OLLAMA_TIMEOUT_SECONDS", 90))
    # How long Ollama keeps the model in RAM after a request ("0" frees it immediately).
    ollama_keep_alive: str = field(default_factory=lambda: _str("OLLAMA_KEEP_ALIVE", "5m"))
    # For qwen3 models set to "false" to disable the slow <think> phase. Empty = don't send.
    ollama_think: str = field(default_factory=lambda: _str("OLLAMA_THINK"))

    # --- Speaker / TTS ---
    speaker_name: str = field(default_factory=lambda: _str("SPEAKER_NAME"))
    speaker_ip: str = field(default_factory=lambda: _str("SPEAKER_IP"))
    speaker_volume: float | None = field(default_factory=lambda: _float("SPEAKER_VOLUME", None))
    # "kokoro" (local Kokoro-82M neural voice, recommended), "piper" (local), or "gtts" (internet)
    tts_engine: str = field(default_factory=lambda: _str("TTS_ENGINE", "kokoro").lower())
    tts_lang: str = field(default_factory=lambda: _str("TTS_LANG", "en"))
    tts_tld: str = field(default_factory=lambda: _str("TTS_TLD", "com.au"))
    # Silence (ms): at the start (Nest speakers clip the first moment of audio),
    # after a section heading like "Weather.", and between sections.
    tts_leading_silence_ms: int = field(default_factory=lambda: _int("TTS_LEADING_SILENCE_MS", 600))
    tts_heading_pause_ms: int = field(default_factory=lambda: _int("TTS_HEADING_PAUSE_MS", 300))
    tts_section_pause_ms: int = field(default_factory=lambda: _int("TTS_SECTION_PAUSE_MS", 600))

    # --- Kokoro-82M TTS (kokoro-onnx, used in OpenVoiceOS) ---
    # Comma-separated list of voices to alternate between announcements.
    # Kokoro has no native Australian voice; British female/male alternate by default.
    kokoro_voices: list[str] = field(
        default_factory=lambda: _list("KOKORO_VOICES", ["bf_emma", "bm_george"])
    )
    # Blank = infer from voice prefix (bf_/bm_ -> en-gb, af_/am_ -> en-us)
    kokoro_lang: str = field(default_factory=lambda: _str("KOKORO_LANG"))
    # >1.0 = faster speech, <1.0 = slower
    kokoro_speed: float = field(default_factory=lambda: _float("KOKORO_SPEED", 1.12) or 1.12)
    kokoro_model: str = field(default_factory=lambda: _str("KOKORO_MODEL", "kokoro-v1.0.int8.onnx"))
    kokoro_voices_file: str = field(default_factory=lambda: _str("KOKORO_VOICES_FILE", "voices-v1.0.bin"))
    kokoro_model_dir: Path = field(default_factory=lambda: _path("KOKORO_MODEL_DIR", "voices/kokoro"))

    # --- Piper TTS ---
    piper_voice: str = field(default_factory=lambda: _str("PIPER_VOICE", "en_US-bryce-medium"))
    piper_voice_dir: Path = field(default_factory=lambda: _path("PIPER_VOICE_DIR", "voices"))
    # >1.0 = slower speech, <1.0 = faster
    piper_length_scale: float = field(default_factory=lambda: _float("PIPER_LENGTH_SCALE", 0.9) or 0.9)

    # --- Optional Wi-Fi presence detection (no phone app needed) ---
    presence_phone_ip: str = field(default_factory=lambda: _str("PRESENCE_PHONE_IP"))
    presence_interval_seconds: int = field(default_factory=lambda: _int("PRESENCE_INTERVAL_SECONDS", 30))
    presence_away_minutes: int = field(default_factory=lambda: _int("PRESENCE_AWAY_MINUTES", 20))

    # --- BYD Vehicle ---
    byd_username: str = field(default_factory=lambda: _str("BYD_USERNAME"))
    byd_password: str = field(default_factory=lambda: _str("BYD_PASSWORD"))
    byd_base_url: str = field(
        default_factory=lambda: _str("BYD_BASE_URL", "https://dilinkappoversea-au.byd.auto")
    )
    byd_country_code: str = field(default_factory=lambda: _str("BYD_COUNTRY_CODE", "AU"))
    byd_vin: str = field(default_factory=lambda: _str("BYD_VIN"))
    byd_low_battery_percent: float = field(
        default_factory=lambda: float(_str("BYD_LOW_BATTERY_PERCENT") or 50.0)
    )

    def __post_init__(self) -> None:
        self.public_base_url = self._normalise_base_url(self.public_base_url)
        self.audio_dir.mkdir(parents=True, exist_ok=True)
        if self.byd_base_url and not os.environ.get("BYD_BASE_URL"):
            os.environ["BYD_BASE_URL"] = self.byd_base_url
        if self.byd_country_code and not os.environ.get("BYD_COUNTRY_CODE"):
            os.environ["BYD_COUNTRY_CODE"] = self.byd_country_code

    def validate(self) -> None:
        """Fail fast if required configuration is missing."""
        missing: list[str] = []
        if not self.byd_username:
            missing.append("BYD_USERNAME")
        if not self.byd_password:
            missing.append("BYD_PASSWORD")
        if self.latitude is None:
            missing.append("WEATHER_LATITUDE")
        if self.longitude is None:
            missing.append("WEATHER_LONGITUDE")
        if missing:
            raise RuntimeError(
                f"Missing required configuration: {', '.join(missing)}. "
                "Set them in .env or export BYD_* in ~/.bashrc."
            )

    def _normalise_base_url(self, url: str) -> str:
        """Accept '192.168.1.5', '192.168.1.5:8765' or a full URL; always return scheme://host:port."""
        url = url.strip().rstrip("/")
        if not url:
            return f"http://{detect_lan_ip()}:{self.port}"
        if "://" not in url:
            url = f"http://{url}"
        scheme, rest = url.split("://", 1)
        host = rest.split("/", 1)[0]
        if ":" not in host:  # no port given - use the server's port
            url = url.replace(f"{scheme}://{host}", f"{scheme}://{host}:{self.port}", 1)
        return url


settings = Settings()
