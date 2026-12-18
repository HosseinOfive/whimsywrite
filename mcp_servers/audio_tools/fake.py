"""A canned mp3 for the default end-to-end run.

Only the TTS call is replaced. Everything that makes this server interesting --
the Redis cache lookup, the lock that stops concurrent requests all paying, the
atomic temp-file-then-rename write, the fail-open behaviour when Redis is down
-- runs exactly as it does in production, because the fake hands back bytes at
the same point OpenAI would and the rest of the path is untouched.

The bytes are a single valid silent MPEG-1 Layer III frame, built here rather
than committed as a binary: it is four header bytes and padding, it is
byte-identical every run, and it keeps the image's build context to the Python
files the Dockerfile already copies.
"""
import os

APP_ENV = os.getenv("APP_ENV", "development")
FAKE_LLM = os.getenv("FAKE_LLM") == "1"

if FAKE_LLM and APP_ENV == "production":
    raise RuntimeError(
        "FAKE_LLM is set with APP_ENV=production. The fake exists for the "
        "end-to-end suite; refusing to start."
    )

# MPEG-1 Layer III, 128 kbit/s, 44.1 kHz, mono, no CRC, no padding.
#   FF FB -> sync, MPEG-1, Layer III, no CRC
#   90    -> bitrate index 9 (128k), sample rate 00 (44.1k)
#   C0    -> channel mode 11 (mono)
# Frame length = 144 * 128000 / 44100 = 417 bytes, so 413 bytes of silence follow.
_FRAME_HEADER = b"\xff\xfb\x90\xc0"
_FRAME_LENGTH = 417

SILENT_MP3 = _FRAME_HEADER + b"\x00" * (_FRAME_LENGTH - len(_FRAME_HEADER))


def fake_speech_bytes() -> bytes:
    """What the TTS call would have returned, minus the bill."""
    return SILENT_MP3
