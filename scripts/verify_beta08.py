#!/usr/bin/env python3
"""Release gate for Jarvis Android Phone Assistant 1.20.0 Beta08."""
from __future__ import annotations
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

project = Path(sys.argv[1]).resolve()
manifest = project / "app/src/main/AndroidManifest.xml"
gradle = project / "app/build.gradle.kts"
ui = project / "app/src/main/java/ai/jarvis/mobile/assistant/JarvisApp.kt"
activity = project / "app/src/main/java/ai/jarvis/mobile/assistant/MainActivity.kt"
wake = project / "app/src/main/java/ai/jarvis/mobile/assistant/voice/JarvisWakeWordService.kt"
notification_listener = project / "app/src/main/java/ai/jarvis/mobile/assistant/voice/JarvisNotificationListener.kt"
notification_buffer = project / "app/src/main/java/ai/jarvis/mobile/assistant/core/NotificationBuffer.kt"
parser = project / "app/src/main/java/ai/jarvis/mobile/assistant/core/LocalCommandParser.kt"
executor = project / "app/src/main/java/ai/jarvis/mobile/assistant/core/PhoneActionExecutor.kt"
tests = project / "app/src/test/java/ai/jarvis/mobile/assistant/core/LocalCommandParserTest.kt"
readme = project / "README.md"
tile_service = project / "app/src/main/java/ai/jarvis/mobile/assistant/voice/JarvisQuickSettingsTileService.kt"
tile_icon = project / "app/src/main/res/drawable/ic_qs_jarvis.xml"
strings = project / "app/src/main/res/values/strings.xml"
required = (manifest, gradle, ui, activity, wake, notification_listener, notification_buffer,
            parser, executor, tests, readme, tile_service, tile_icon, strings)
for path in required:
    if not path.is_file():
        raise SystemExit(f"Missing required Beta08 source file: {path}")

ns = {"android": "http://schemas.android.com/apk/res/android"}
root = ET.parse(manifest).getroot()
permissions = [node.attrib[f"{{{ns['android']}}}name"] for node in root.findall("uses-permission")]
if len(permissions) != len(set(permissions)):
    duplicates = sorted({p for p in permissions if permissions.count(p) > 1})
    raise SystemExit(f"Duplicate Android permissions: {duplicates}")

forbidden = {
    "android.permission.READ_CONTACTS", "android.permission.WRITE_CONTACTS",
    "android.permission.READ_CALENDAR", "android.permission.WRITE_CALENDAR",
    "android.permission.SEND_SMS", "android.permission.READ_SMS", "android.permission.RECEIVE_SMS",
    "android.permission.CALL_PHONE", "android.permission.READ_CALL_LOG", "android.permission.WRITE_CALL_LOG",
    "android.permission.ACCESS_FINE_LOCATION", "android.permission.ACCESS_COARSE_LOCATION",
    "android.permission.MANAGE_EXTERNAL_STORAGE",
}
violations = sorted(forbidden.intersection(permissions))
if violations:
    raise SystemExit(f"Review-first Android handoffs required instead of broad permissions: {violations}")

build = gradle.read_text(encoding="utf-8")
if not re.search(r"versionCode\s*=\s*8\b", build):
    raise SystemExit("Expected versionCode = 8")
if 'versionName = "1.20.0-beta08"' not in build:
    raise SystemExit("Expected versionName 1.20.0-beta08")

source = ui.read_text(encoding="utf-8")
required_ui = (
    "private fun TopBar", "private fun NavTabs", "private fun HomeScreen",
    "private fun ToolsScreen", "private fun TalkScreen", "private fun LensScreen",
    "Talk to Jarvis", "Search phone tools", "Phone Tools", "Screen Lens",
    "BoxWithConstraints", "phoneToolIcon", "imePadding()",
    "Appearance & design", "JarvisOrb", "Listening…", "Thinking with your Jarvis brain…", "Speaking…",
    "private fun VoiceStudio", "Turn everything off", "Quiet mode", "Voice personalities",
)
missing = [token for token in required_ui if token not in source]
if missing:
    raise SystemExit(f"Missing Android UI elements: {missing}")
if 'Text("A little help.\\nA lot gets done."' not in source:
    raise SystemExit("Hero headline must be a valid escaped Kotlin string")
if "everyHomeAndPhoneToolShortcutRoutesToAnOnDeviceAction" not in tests.read_text(encoding="utf-8"):
    raise SystemExit("Full Home/Phone Tools regression test is missing")

executor_text = executor.read_text(encoding="utf-8")
for hook in ("ACTION_SENDTO", "ACTION_OPEN_DOCUMENT", "ACTION_GET_CONTENT", "dispatchMediaKeyEvent"):
    if hook not in executor_text:
        raise SystemExit(f"Missing Android handoff/action hook: {hook}")
if "Settings.ACTION_NOTIFICATION_SETTINGS" in executor_text:
    raise SystemExit("Unsupported Android notification Settings constant remains")

activity_text = activity.read_text(encoding="utf-8")
quiet_method = activity_text.split("fun turnEverythingOff()", 1)[-1].split("\n    }", 1)[0]
for token in ("setAutoSpeakEnabled(false)", "setNotificationReaderEnabled(false)", "setWakeWordListening(false)",
              "stopSpeaking()", "stopSpeechRecognition()", "ScreenContextStore.clear(this)", "NotificationBuffer.clear()"):
    if token not in quiet_method:
        raise SystemExit(f"Quiet Mode is missing shutdown behavior: {token}")
for token in ("ttsVoiceOptions()", "setTtsVoice", "setTtsEngine", "TextToSpeech", "Voice(",
              "voiceStyleOptions()", "Feminine voice", "setTtsTuning", "previewTtsVoice"):
    if token not in activity_text:
        raise SystemExit(f"Voice Studio source is missing: {token}")
voice_styles = activity_text.split("fun voiceStyleOptions()", 1)[-1].split("\n    )", 1)[0]
if voice_styles.count("JarvisVoiceStyle(") < 10:
    raise SystemExit("Expected at least ten speech delivery presets")

# Home and Tools callbacks must execute parsed local actions directly and not call sendMessage().
if source.count("onAction = { executePhoneOption(it) }") < 2:
    raise SystemExit("Home and Tools must both dispatch directly through executePhoneOption")
if "PhoneActionExecutor(activity).execute(action)" not in source:
    raise SystemExit("Direct local action executor call is missing")
if "fun executePhoneOption(raw: String)" not in source:
    raise SystemExit("Direct action dispatch method is missing")

wake_text = wake.read_text(encoding="utf-8")
for token in ("SpeechRecognizer.createOnDeviceSpeechRecognizer", "checkRecognitionSupport", "RecognitionSupportCallback",
              "installedOnDeviceLanguages", "supportedOnDeviceLanguages", "triggerModelDownload",
              'private const val DEFAULT_LANGUAGE = "en-US"', "KEY_LAST_ERROR", "ERROR_LANGUAGE_UNAVAILABLE",
              "ACTION_STATE_CHANGED", "scheduleRetry(4_000)"):
    if token not in wake_text:
        raise SystemExit(f"Hey Jarvis diagnostics/model handling is missing: {token}")
if "SpeechRecognizer.createSpeechRecognizer" in wake_text:
    raise SystemExit("Wake listener must not silently fall back to the network recognizer")
if "activity.requestAssistantRole { assistantRoleLauncher.launch(it) }" not in source:
    raise SystemExit("Hey Jarvis must launch the Android assistant-role chooser when it is not selected")
if "wakeWordRunning = activity.isWakeWordRunning()" not in source:
    raise SystemExit("UI must distinguish configured wake word from active listening")
if "stopForeground(STOP_FOREGROUND_REMOVE)" not in wake_text:
    raise SystemExit("Wake service must remove its foreground notification on shutdown")

notification_text = notification_listener.read_text(encoding="utf-8")
if 'getBoolean("notification_reader_enabled", false)' not in notification_text or "if (!enabled) return" not in notification_text:
    raise SystemExit("Notification capture must respect the Quiet Mode/app-level reader switch")
if "fun clear() { items.clear() }" not in notification_buffer.read_text(encoding="utf-8"):
    raise SystemExit("Notification buffer clear operation is missing")
if "phone-first interface redesign" not in readme.read_text(encoding="utf-8"):
    raise SystemExit("Beta07 base UI redesign is not documented")
if "Quiet Mode" not in readme.read_text(encoding="utf-8") or "Voice Studio" not in readme.read_text(encoding="utf-8"):
    raise SystemExit("Beta08 capabilities are not documented")

# Quick Settings invocation remains intact.
application = root.find("application")
tile = None if application is None else next(
    (node for node in application.findall("service")
     if node.attrib.get(f"{{{ns['android']}}}name") == ".voice.JarvisQuickSettingsTileService"), None)
if tile is None:
    raise SystemExit("Jarvis Quick Settings TileService is not registered")
if tile.attrib.get(f"{{{ns['android']}}}permission") != "android.permission.BIND_QUICK_SETTINGS_TILE":
    raise SystemExit("Quick Settings tile must be protected by BIND_QUICK_SETTINGS_TILE")
tile_actions = [action.attrib.get(f"{{{ns['android']}}}name") for filt in tile.findall("intent-filter") for action in filt.findall("action")]
if "android.service.quicksettings.action.QS_TILE" not in tile_actions:
    raise SystemExit("Quick Settings tile action is missing")
tile_source = tile_service.read_text(encoding="utf-8")
for token in ("EXTRA_START_LISTENING", "EXTRA_FROM_ASSISTANT", "unlockAndRun", "startActivityAndCollapse(pendingIntent)", "PendingIntent.FLAG_IMMUTABLE"):
    if token not in tile_source:
        raise SystemExit(f"Quick Settings voice tile is missing required behavior: {token}")
string_source = strings.read_text(encoding="utf-8")
for token in ("quick_settings_tile_label", "quick_settings_tile_subtitle", "quick_settings_tile_description"):
    if token not in string_source:
        raise SystemExit(f"Quick Settings tile resource is missing: {token}")

print("Beta08 static release gate passed")
print(f"Manifest permissions: {len(permissions)} unique; no broad contacts/calendar/SMS/call-log/location/all-files access")
print("Quiet Mode, TTS voice catalogue/styles, direct Phone Tools routing and Quick Settings tile verified")
print("Hey Jarvis role prompt, on-device English model checks, diagnostics and configured/running state verified")
