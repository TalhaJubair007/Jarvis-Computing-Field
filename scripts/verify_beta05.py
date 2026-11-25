#!/usr/bin/env python3
"""Static safety and release-metadata gate for the Jarvis Beta05 Android source."""
from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

project = Path(sys.argv[1]).resolve()
manifest = project / "app/src/main/AndroidManifest.xml"
gradle = project / "app/build.gradle.kts"
parser = project / "app/src/main/java/ai/jarvis/mobile/assistant/core/LocalCommandParser.kt"
executor = project / "app/src/main/java/ai/jarvis/mobile/assistant/core/PhoneActionExecutor.kt"
ui = project / "app/src/main/java/ai/jarvis/mobile/assistant/JarvisApp.kt"
tests = project / "app/src/test/java/ai/jarvis/mobile/assistant/core/LocalCommandParserTest.kt"

for path in (manifest, gradle, parser, executor, ui, tests):
    if not path.is_file():
        raise SystemExit(f"Missing required Beta05 source file: {path}")

ns = {"android": "http://schemas.android.com/apk/res/android"}
root = ET.parse(manifest).getroot()
permissions = [node.attrib[f"{{{ns['android']}}}name"] for node in root.findall("uses-permission")]
if len(permissions) != len(set(permissions)):
    duplicates = sorted({p for p in permissions if permissions.count(p) > 1})
    raise SystemExit(f"Duplicate manifest permissions: {duplicates}")

forbidden = {
    "android.permission.READ_CONTACTS", "android.permission.WRITE_CONTACTS",
    "android.permission.READ_CALENDAR", "android.permission.WRITE_CALENDAR",
    "android.permission.SEND_SMS", "android.permission.READ_SMS",
    "android.permission.RECEIVE_SMS", "android.permission.CALL_PHONE",
    "android.permission.READ_CALL_LOG", "android.permission.WRITE_CALL_LOG",
    "android.permission.ACCESS_FINE_LOCATION", "android.permission.ACCESS_COARSE_LOCATION",
    "android.permission.MANAGE_EXTERNAL_STORAGE",
}
violations = sorted(forbidden.intersection(permissions))
if violations:
    raise SystemExit(f"Beta05 must use review-first intents instead of broad permissions: {violations}")

build = gradle.read_text(encoding="utf-8")
if not re.search(r'versionCode\s*=\s*5\b', build):
    raise SystemExit("Expected Beta05 versionCode = 5")
if 'versionName = "1.18.0-beta05"' not in build:
    raise SystemExit("Expected versionName 1.18.0-beta05")

parser_text = parser.read_text(encoding="utf-8")
executor_text = executor.read_text(encoding="utf-8")
ui_text = ui.read_text(encoding="utf-8")
test_text = tests.read_text(encoding="utf-8")
required_parser_actions = (
    "OpenCamera", "OpenGallery", "OpenFiles", "OpenCalendar", "OpenContacts",
    "CreateCalendarEvent", "CreateContact", "CreateNote", "ComposeEmail", "ShareText",
    "MediaControl", "NetworkStatus", "StorageStatus", "DeviceInfo", "StopVoice",
)
missing = [name for name in required_parser_actions if name not in parser_text]
if missing:
    raise SystemExit(f"Missing local parser capabilities: {missing}")
required_executor_hooks = (
    "ACTION_SENDTO", "ACTION_OPEN_DOCUMENT", "ACTION_GET_CONTENT",
    "dispatchMediaKeyEvent", "NetworkCapabilities",
)
missing = [name for name in required_executor_hooks if name not in executor_text]
if missing:
    raise SystemExit(f"Missing Android executor hooks: {missing}")
if '"Tools" -> ToolsScreen' not in ui_text or '"Tools"' not in ui_text:
    raise SystemExit("The unified Tools tab is missing")
if "commonPhoneSurfacesAreAvailableLocally" not in test_text or "deviceDiagnosticsStayLocal" not in test_text:
    raise SystemExit("Beta05 parser regression tests are missing")

print("Beta05 static gate passed")
print(f"Manifest permissions: {len(permissions)} unique")
print(f"Local parser capabilities checked: {len(required_parser_actions)}")
print("No broad contacts/calendar/SMS/call-log/location/all-files permissions")
print("Phone tools tab and diagnostics regression tests present")
