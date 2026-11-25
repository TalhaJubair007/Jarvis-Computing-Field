#!/usr/bin/env python3
"""Static safety and design/release gate for Jarvis Android Beta06."""
from __future__ import annotations
import re, sys, xml.etree.ElementTree as ET
from pathlib import Path
project = Path(sys.argv[1]).resolve()
manifest = project / "app/src/main/AndroidManifest.xml"
gradle = project / "app/build.gradle.kts"
parser = project / "app/src/main/java/ai/jarvis/mobile/assistant/core/LocalCommandParser.kt"
executor = project / "app/src/main/java/ai/jarvis/mobile/assistant/core/PhoneActionExecutor.kt"
ui = project / "app/src/main/java/ai/jarvis/mobile/assistant/JarvisApp.kt"
tests = project / "app/src/test/java/ai/jarvis/mobile/assistant/core/LocalCommandParserTest.kt"
for path in (manifest, gradle, parser, executor, ui, tests):
    if not path.is_file(): raise SystemExit(f"Missing required Beta06 source file: {path}")
ns = {"android":"http://schemas.android.com/apk/res/android"}
root = ET.parse(manifest).getroot()
permissions = [n.attrib[f"{{{ns['android']}}}name"] for n in root.findall("uses-permission")]
if len(permissions) != len(set(permissions)):
    dup = sorted({p for p in permissions if permissions.count(p)>1})
    raise SystemExit(f"Duplicate manifest permissions: {dup}")
forbidden = {
 "android.permission.READ_CONTACTS","android.permission.WRITE_CONTACTS",
 "android.permission.READ_CALENDAR","android.permission.WRITE_CALENDAR",
 "android.permission.SEND_SMS","android.permission.READ_SMS","android.permission.RECEIVE_SMS",
 "android.permission.CALL_PHONE","android.permission.READ_CALL_LOG","android.permission.WRITE_CALL_LOG",
 "android.permission.ACCESS_FINE_LOCATION","android.permission.ACCESS_COARSE_LOCATION",
 "android.permission.MANAGE_EXTERNAL_STORAGE"}
bad = sorted(forbidden.intersection(permissions))
if bad: raise SystemExit(f"Review-first intents required instead of broad permissions: {bad}")
b = gradle.read_text(encoding="utf-8")
if not re.search(r"versionCode\\s*=\\s*6\\b", b): raise SystemExit("Expected Beta06 versionCode = 6")
if 'versionName = "1.18.0-beta06"' not in b: raise SystemExit("Expected versionName 1.18.0-beta06")
p = parser.read_text(encoding="utf-8")
e = executor.read_text(encoding="utf-8")
u = ui.read_text(encoding="utf-8")
t = tests.read_text(encoding="utf-8")
required = ("OpenCamera","OpenGallery","OpenFiles","OpenCalendar","OpenContacts","CreateCalendarEvent",
 "CreateContact","CreateNote","ComposeEmail","ShareText","MediaControl","NetworkStatus","StorageStatus","DeviceInfo","StopVoice")
missing = [x for x in required if x not in p]
if missing: raise SystemExit(f"Missing parser actions: {missing}")
hooks = ("ACTION_SENDTO","ACTION_OPEN_DOCUMENT","ACTION_GET_CONTENT","dispatchMediaKeyEvent","NetworkCapabilities")
missing = [x for x in hooks if x not in e]
if missing: raise SystemExit(f"Missing Android action hooks: {missing}")
if "Settings.ACTION_NOTIFICATION_SETTINGS" in e: raise SystemExit("Unavailable Settings notification constant remains")
if '"Tools" -> ToolsScreen' not in u: raise SystemExit("Unified Phone Tools tab missing")
if '"Talk" -> "Chat"' not in u or '"Lens" -> "Screen Lens"' not in u or '"Tools" -> "Phone Tools"' not in u:
    raise SystemExit("Shared Jarvis navigation labels missing")
if "private val Ink = Color(0xFF0B1220)" not in u or "private val Panel = Color(0xFF121E2D)" not in u:
    raise SystemExit("Android palette does not match web design tokens")
if "commonPhoneSurfacesAreAvailableLocally" not in t or "deviceDiagnosticsStayLocal" not in t:
    raise SystemExit("Beta06 parser regression tests missing")
print("Beta06 static gate passed")
print(f"Manifest permissions: {len(permissions)} unique")
print(f"Local parser capabilities checked: {len(required)}")
print("No broad contacts/calendar/SMS/call-log/location/all-files permissions")
print("Shared navigation vocabulary and cross-app palette present")
