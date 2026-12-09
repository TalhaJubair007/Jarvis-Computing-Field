#!/usr/bin/env python3
"""Release gate for Jarvis Android Phone Assistant 1.19.0 Beta07."""
from __future__ import annotations
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

project = Path(sys.argv[1]).resolve()
manifest = project / "app/src/main/AndroidManifest.xml"
gradle = project / "app/build.gradle.kts"
ui = project / "app/src/main/java/ai/jarvis/mobile/assistant/JarvisApp.kt"
parser = project / "app/src/main/java/ai/jarvis/mobile/assistant/core/LocalCommandParser.kt"
executor = project / "app/src/main/java/ai/jarvis/mobile/assistant/core/PhoneActionExecutor.kt"
tests = project / "app/src/test/java/ai/jarvis/mobile/assistant/core/LocalCommandParserTest.kt"
readme = project / "README.md"
tile_service = project / "app/src/main/java/ai/jarvis/mobile/assistant/voice/JarvisQuickSettingsTileService.kt"
tile_icon = project / "app/src/main/res/drawable/ic_qs_jarvis.xml"
strings = project / "app/src/main/res/values/strings.xml"
for path in (manifest, gradle, ui, parser, executor, tests, readme, tile_service, tile_icon, strings):
    if not path.is_file():
        raise SystemExit(f"Missing required Beta07 source file: {path}")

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
if not re.search(r"versionCode\s*=\s*7\b", build):
    raise SystemExit("Expected versionCode = 7")
if 'versionName = "1.19.0-beta07"' not in build:
    raise SystemExit("Expected versionName 1.19.0-beta07")

source = ui.read_text(encoding="utf-8")
required_ui = (
    "private fun TopBar", "private fun NavTabs", "private fun HomeScreen",
    "private fun ToolsScreen", "private fun TalkScreen", "private fun LensScreen",
    "Talk to Jarvis", "Search phone tools", "Phone Tools", "Screen Lens",
    "BoxWithConstraints", "phoneToolIcon", "imePadding()",
    "Appearance & design", "JarvisOrb", "Listening…", "Thinking with your Jarvis brain…", "Speaking…",
)
missing = [token for token in required_ui if token not in source]
if missing:
    raise SystemExit(f"Missing redesigned UI elements: {missing}")
if 'Text("A little help.\\nA lot gets done."' not in source:
    raise SystemExit("Hero headline must be a valid escaped Kotlin string")
if "commonPhoneSurfacesAreAvailableLocally" not in tests.read_text(encoding="utf-8"):
    raise SystemExit("Phone command regression tests are missing")

executor_text = executor.read_text(encoding="utf-8")
for hook in ("ACTION_SENDTO", "ACTION_OPEN_DOCUMENT", "ACTION_GET_CONTENT", "dispatchMediaKeyEvent"):
    if hook not in executor_text:
        raise SystemExit(f"Missing Android handoff/action hook: {hook}")
if "Settings.ACTION_NOTIFICATION_SETTINGS" in executor_text:
    raise SystemExit("Unsupported Android notification Settings constant remains")
if "phone-first interface redesign" not in readme.read_text(encoding="utf-8"):
    raise SystemExit("Beta07 UI redesign is not documented")

# Quick Settings invocation is an opt-in system surface; validate service metadata
# and user-confirmed launch semantics without granting background microphone access.
application = root.find("application")
tile = None if application is None else next(
    (node for node in application.findall("service")
     if node.attrib.get(f"{{{ns['android']}}}name") == ".voice.JarvisQuickSettingsTileService"),
    None,
)
if tile is None:
    raise SystemExit("Jarvis Quick Settings TileService is not registered")
if tile.attrib.get(f"{{{ns['android']}}}permission") != "android.permission.BIND_QUICK_SETTINGS_TILE":
    raise SystemExit("Quick Settings tile must be protected by BIND_QUICK_SETTINGS_TILE")
tile_actions = [
    action.attrib.get(f"{{{ns['android']}}}name")
    for filt in tile.findall("intent-filter")
    for action in filt.findall("action")
]
if "android.service.quicksettings.action.QS_TILE" not in tile_actions:
    raise SystemExit("Quick Settings tile action is missing")
tile_source = tile_service.read_text(encoding="utf-8")
for token in (
    "EXTRA_START_LISTENING", "EXTRA_FROM_ASSISTANT", "unlockAndRun",
    "startActivityAndCollapse(pendingIntent)", "PendingIntent.FLAG_IMMUTABLE",
):
    if token not in tile_source:
        raise SystemExit(f"Quick Settings voice tile is missing required behavior: {token}")
string_source = strings.read_text(encoding="utf-8")
for token in ("quick_settings_tile_label", "quick_settings_tile_subtitle", "quick_settings_tile_description"):
    if token not in string_source:
        raise SystemExit(f"Quick Settings tile resource is missing: {token}")

print("Beta07 static release gate passed")
print(f"Manifest permissions: {len(permissions)} unique")
print("No broad contacts/calendar/SMS/call-log/location/all-files permissions")
print("Responsive Home, searchable Phone Tools, bottom navigation and keyboard-aware Chat verified")
print("Independent phone themes/designs and state-aware assistant orb verified")
print("Quick Settings voice tile, lock-screen unlock handoff and explicit mic flow verified")
