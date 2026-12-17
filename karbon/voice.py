"""Voice notes in (Meta) and short spoken answers out (Microsoft Edge voices)."""
import asyncio
import json
import logging
import os

import httpx

from karbon import rules

log = logging.getLogger("karbon")
VOICES = {"kn": "kn-IN-GaganNeural", "hi": "en-US-AvaMultilingualNeural", "en": "en-US-AvaMultilingualNeural"}  # chosen by the user
MAX_SECONDS = 60
MAX_BYTES = 3_500_000  # one minute of 24 kHz WAV
_transport = None  # tests put an httpx.MockTransport here


class NotHeard(Exception):
    """The message is safe to show."""


def hear(audio: bytes, kind: str = "OGG_OPUS") -> str:
    """The words in a recording. kind is OGG_OPUS (Telegram) or WAV (the page)."""
    base = (os.environ.get("META_BASE_URL") or "https://api.meta.ai/v1").rstrip("/")
    ask = {"model": "muse-voice-transcribe-1.0", "audioEncoding": kind, "mode": "PUSH_TO_TALK", "languageBias": ["English", "Hindi", "Kannada"],
           "keywords": [*rules.PLATFORMS, *rules.OUTLETS]}
    try:
        with httpx.Client(transport=_transport, timeout=25) as c:
            r = c.post(f"{base}/asr/transcribe", headers={"Authorization": f"Bearer {os.environ.get('META_API_KEY', '')}"},
                       files={"request": (None, json.dumps(ask), "application/json"), "audio": ("voice", audio, "audio/wav" if kind == "WAV" else "audio/ogg")})
        r.raise_for_status()
        text = (r.json().get("transcript") or "").strip()
    except (httpx.HTTPError, ValueError) as e:
        log.warning("hearing failed: %s", type(e).__name__)
        raise NotHeard("I couldn't listen to that just now. Please try again, or type your question.") from None
    if not text:
        raise NotHeard("I couldn't hear any words. Please try again, a little closer to the phone.")
    return text[:1000]


async def say(text: str, lang: str) -> bytes | None:
    """MP3 bytes, or None. The voice is an extra: the text answer is always sent first."""
    import edge_tts

    async def once() -> bytes:
        out = b""
        async for part in edge_tts.Communicate(text, VOICES[lang[:2]]).stream():
            if part["type"] == "audio":
                out += part["data"]
        return out
    for _ in range(2):  # shortcut: unofficial free service that sometimes fails; move to a paid voice if it matters
        try:
            data = await asyncio.wait_for(once(), 12)
            if data:
                return data
        except Exception as e:
            log.warning("speaking failed: %s", type(e).__name__)
    return None
