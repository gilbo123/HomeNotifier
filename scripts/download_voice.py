"""Download TTS voice model files for Kokoro-82M (default) or Piper.

Usage:
    python scripts/download_voice.py                     # downloads model for configured TTS_ENGINE
    python scripts/download_voice.py kokoro              # downloads KOKORO_MODEL + voices-v1.0.bin
    python scripts/download_voice.py kokoro kokoro-v1.0.onnx
    python scripts/download_voice.py en_GB-alan-medium   # downloads a specific Piper voice
"""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from homenotifier import speaker  # noqa: E402
from homenotifier.config import settings  # noqa: E402


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    arg = sys.argv[1] if len(sys.argv) > 1 else ""

    try:
        if arg == "kokoro" or (not arg and settings.tts_engine == "kokoro"):
            model = sys.argv[2] if len(sys.argv) > 2 else settings.kokoro_model
            model_path, voices_path = speaker.download_kokoro(
                model=model,
                voices_file=settings.kokoro_voices_file,
                dest_dir=settings.kokoro_model_dir,
            )
            print(f"\nKokoro ready:\n  model:  {model_path}\n  voices: {voices_path}")
            print(f"  active voices (alternating): {', '.join(settings.kokoro_voices)}")
            return

        voice = arg or settings.piper_voice
        speaker.download_voice(voice, settings.piper_voice_dir)
        if voice != settings.piper_voice:
            print(f"\nSet PIPER_VOICE={voice} in .env and restart the server to use it.")
    except Exception as exc:
        sys.exit(f"Failed to download voice model: {exc}")


if __name__ == "__main__":
    main()
