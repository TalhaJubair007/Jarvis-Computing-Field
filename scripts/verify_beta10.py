#!/usr/bin/env python3
"""Beta10 release gate for adaptive request handling and expanded voice studio. Rebuild branch validation: 2026-12-09."""
import sys
from pathlib import Path

project = Path(sys.argv[1]).resolve()
base = project / "app/src/main"
gradle = (project / "app/build.gradle.kts").read_text(encoding="utf-8")
api = (base / "java/ai/jarvis/mobile/assistant/core/JarvisApi.kt").read_text(encoding="utf-8")
main = (base / "java/ai/jarvis/mobile/assistant/MainActivity.kt").read_text(encoding="utf-8")

if "versionCode = 10" not in gradle or 'versionName = "1.22.0-beta10"' not in gradle:
    raise SystemExit("Wrong Beta10 version identity")
if "readTimeout = 300_000" not in api:
    raise SystemExit("Android chat client still has the old client read timeout")
if "Jarvis-Android-Assistant/1.22.0-beta10" not in api:
    raise SystemExit("Android API client version marker is stale")

for key, label in (
    ("sultry", "Sultry & alluring"),
    ("flirty", "Flirty & playful"),
    ("velvet", "Velvet & intimate"),
    ("airy", "Airy & dreamy"),
    ("graceful", "Feminine & graceful"),
):
    if f'JarvisVoiceStyle("{key}"' not in main or label not in main:
        raise SystemExit(f"Missing voice style: {key}")

if "isLikelyFeminineVoiceName" not in main:
    raise SystemExit("Expanded feminine voice-name matching is missing")
if 'voice.locale.toLanguageTag()' not in main or 'identity.ifBlank' not in main:
    raise SystemExit("Distinct installed voice identities are not preserved in the voice labels")

required = (
    "voice/JarvisVoiceInteractionService.kt",
    "voice/JarvisVoiceSession.kt",
    "voice/JarvisWakeWordService.kt",
    "core/ScreenContextStore.kt",
    "voice/JarvisNotificationListener.kt",
)
for relative in required:
    if not (base / "java/ai/jarvis/mobile/assistant" / relative).is_file():
        raise SystemExit(f"Beta09 assistant capability missing: {relative}")

voice_service = (base / "java/ai/jarvis/mobile/assistant/voice/JarvisVoiceInteractionService.kt").read_text(encoding="utf-8")
if "SHOW_WITH_SCREENSHOT" not in voice_service:
    raise SystemExit("Assistant screen-context invocation was lost")

print("Beta10 response timeout and voice catalogue checks passed")
print("Beta09 wake phrase, Screen Lens, and notification context remain present")
