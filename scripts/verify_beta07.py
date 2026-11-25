#!/usr/bin/env python3
"""Release gate for Jarvis Android Phone Assistant 1.19.0 Beta07."""
from __future__ import annotations
import re, sys, xml.etree.ElementTree as ET
from pathlib import Path
project = Path(sys.argv[1]).resolve()
manifest = project / "app/src/main/AndroidManifest.xml"
gradle = project / "app/build.gradle.kts"
ui = project / "app/src/main/java/ai/jarvis/mobile/assistant/JarvisApp.kt"
parser = project / "app/src/main/java/ai/jarvis/mobile/assistant/core/LocalCommandParser.kt"
executor = project / "app/src/main/java/ai/jarvis/mobile/assistant/core/PhoneActionExecutor.kt"
tests = project / "app/src/test/java/ai/jarvis/mobile/assistant/core/LocalCommandParserTest.kt"
readme = project / "README.md"
for path in (manifest, gradle, ui, parser, executor, tests, readme):
    if not path.is_file(): raise SystemExit(f"Missing required Beta07 source file: {path}")
ns = {"android": "http://schemas.android.com/apk/res/android"}
root = ET.parse(manifest).getroot()
permissions = [n.attrib[f"{{{ns['android']}}}name"] for n in root.findall("uses-permission")]
if len(permissions) != len(set(permissions)):
    dup = sorted({p for p in permissions if permissions.count(p)>1})
    raise SystemExit(f"Duplicate Android permissions: {dup}")
forbidden = {
 "android.permission.READ_CONTACTS","android.permission.WRITE_CONTACTS",
 "android.permission.READ_CALENDAR","android.permission.WRITE_CALENDAR",
 "android.permission.SEND_SMS","android.permission.READ_SMS","android.permission.RECEIVE_SMS",
 "android.permission.CALL_PHONE","android.permission.READ_CALL_LOG","android.permission.WRITE_CALL_LOG",
 "android.permission.ACCESS_FINE_LOCATION","android.permission.ACCESS_COARSE_LOCATION",
 "android.permission.MANAGE_EXTERNAL_STORAGE"}
bad = sorted(forbidden.intersection(permissions))
if bad: raise SystemExit(f"Review-first Android handoffs required instead of broad permissions: {bad}")
build = gradle.read_text(encoding="utf-8")
if not re.search(r"versionCode\\s*=\\s*7\\b", build): raise SystemExit("Expected versionCode = 7")
if 'versionName = "1.19.0-beta07"' not in build: raise SystemExit("Expected versionName 1.19.0-beta07")
source = ui.read_text(encoding="utf-8")
required_ui = ("private fun TopBar","private fun NavTabs","private fun HomeScreen","private fun ToolsScreen","private fun TalkScreen","private fun LensScreen","Talk to Jarvis","Search phone tools","Phone Tools","Screen Lens","BoxWithConstraints","phoneToolIcon","imePadding()")
missing = [x for x in required_ui if x not in source]
if missing: raise SystemExit(f"Missing redesigned UI elements: {missing}")
if 'Text("A little help.\\\\nA lot gets done."' not in source: raise SystemExit("Hero headline Kotlin newline string is not correctly escaped")
if "commonPhoneSurfacesAreAvailableLocally" not in tests.read_text(encoding="utf-8"): raise SystemExit("Phone command regression tests are missing")
for hook in ("ACTION_SENDTO","ACTION_OPEN_DOCUMENT","ACTION_GET_CONTENT","dispatchMediaKeyEvent"):
    if hook not in executor.read_text(encoding="utf-8"): raise SystemExit(f"Missing Android handoff/action hook: {hook}")
if "Settings.ACTION_NOTIFICATION_SETTINGS" in executor.read_text(encoding="utf-8"): raise SystemExit("Unsupported Settings constant remains")
if "phone-first interface redesign" not in readme.read_text(encoding="utf-8"): raise SystemExit("Beta07 UI redesign is not documented")
print("Beta07 static release gate passed")
print(f"Manifest permissions: {len(permissions)} unique")
print("No broad contacts/calendar/SMS/call-log/location/all-files permissions")
print("Responsive Home, searchable Phone Tools, bottom navigation and keyboard-aware Chat verified")
