#!/usr/bin/env python3
"""Focused Beta09 release gate for the contextual Android phone assistant."""
import re, sys
import xml.etree.ElementTree as ET
from pathlib import Path

p=Path(sys.argv[1]).resolve()
base=p/"app/src/main"
manifest=base/"AndroidManifest.xml"
gradle=p/"app/build.gradle.kts"
ui=base/"java/ai/jarvis/mobile/assistant/JarvisApp.kt"
activity=base/"java/ai/jarvis/mobile/assistant/MainActivity.kt"
voice=base/"java/ai/jarvis/mobile/assistant/voice"
parser=base/"java/ai/jarvis/mobile/assistant/core/LocalCommandParser.kt"
executor=base/"java/ai/jarvis/mobile/assistant/core/PhoneActionExecutor.kt"
tests=p/"app/src/test/java/ai/jarvis/mobile/assistant/core/LocalCommandParserTest.kt"
for f in (manifest,gradle,ui,activity,voice/"JarvisVoiceInteractionService.kt",voice/"JarvisVoiceSession.kt",
          voice/"JarvisWakeWordService.kt",voice/"JarvisShortcutTileServices.kt",parser,executor,tests):
    if not f.is_file(): raise SystemExit(f"Missing Beta09 source: {f}")

m=ET.parse(manifest).getroot()
a=m.find("application")
ns={"a":"http://schemas.android.com/apk/res/android"}
permissions=[x.attrib.get("{http://schemas.android.com/apk/res/android}name") for x in m.findall("uses-permission")]
if len(permissions)!=len(set(permissions)): raise SystemExit("Duplicate permissions")
forbidden={"android.permission.READ_CONTACTS","android.permission.WRITE_CONTACTS","android.permission.READ_CALENDAR",
 "android.permission.WRITE_CALENDAR","android.permission.SEND_SMS","android.permission.READ_SMS",
 "android.permission.RECEIVE_SMS","android.permission.CALL_PHONE","android.permission.READ_CALL_LOG",
 "android.permission.WRITE_CALL_LOG","android.permission.ACCESS_FINE_LOCATION",
 "android.permission.ACCESS_COARSE_LOCATION","android.permission.MANAGE_EXTERNAL_STORAGE"}
if forbidden.intersection(permissions): raise SystemExit(f"Excessive permission: {sorted(forbidden.intersection(permissions))}")

g=gradle.read_text()
if not re.search(r"versionCode\\s*=\\s*9\\b",g) or 'versionName = "1.21.0-beta09"' not in g:
    raise SystemExit("Wrong Beta09 version identity")
u=ui.read_text()
for s in ("Turn flashlight on","Turn flashlight off","Turn spoken replies on","Turn spoken replies off",
          "Turn Hey Jarvis on","Turn Hey Jarvis off","Turn notification reader on","Turn notification reader off",
          "Include screen data","Stop including screen data","Identify song / lyrics","Search this screen",
          "ASSISTANT GESTURES & SHORTCUTS"):
    if s not in u: raise SystemExit(f"Missing stateful action/UI: {s}")
for s in ("turnEverythingOff","onTurnEverythingOff","Turn everything off","Quiet mode"):
    if s.lower() in u.lower() or s.lower() in activity.read_text().lower():
        raise SystemExit(f"Incorrect global shutdown control remains: {s}")

act=activity.read_text()
for s in ("CameraManager.TorchCallback()","registerTorchCallback","unregisterTorchCallback","onTorchModeChanged",
          "setTorchMode(id, enabled)","var flashlightOn by mutableStateOf(false)",
          "fun publishLauncherShortcuts()","ShortcutManager","setDynamicShortcuts(shortcuts)",
          "Thread({ runCatching { manager.setDynamicShortcuts(shortcuts) }"):
    if s not in act: raise SystemExit(f"Missing live state/launcher implementation: {s}")
if 'LocalAction.Torch(false)' not in tests.read_text() or 'LocalCommandParser.parse("Turn flashlight off")' not in tests.read_text():
    raise SystemExit("Flashlight-off parser coverage missing")

pt=parser.read_text()
for s in ("OpenScreenLens","IdentifySong","Turn flashlight off","search this screen","identify song"):
    if s.lower() not in pt.lower(): raise SystemExit(f"Parser action missing: {s}")
ex=executor.read_text()
for s in ('getLaunchIntentForPackage("com.shazam.android")',"Shazam on app start","OpenScreenLens","IdentifySong"):
    if s not in ex: raise SystemExit(f"Phone handoff missing: {s}")
if "com.shazam.android" not in ET.tostring(m.find("queries"),encoding="unicode"):
    raise SystemExit("Shazam package visibility query missing")

# Local actions must return before chat rows are appended.
block=u.split("val localAction = LocalCommandParser.parse(content)",1)[-1].split('chat = chat + ChatLine("user", content)',1)
if len(block)!=2 or "return" not in block[0]: raise SystemExit("Local commands are still being sent as chat messages")

vs=(voice/"JarvisVoiceInteractionService.kt").read_text()
if "VoiceInteractionSession.SHOW_WITH_ASSIST or VoiceInteractionSession.SHOW_WITH_SCREENSHOT" not in vs:
    raise SystemExit("Assistant invocation does not request screen context and screenshot")
sess=(voice/"JarvisVoiceSession.kt").read_text()
for s in ("onHandleAssist(state: AssistState)","onHandleScreenshot(screenshot: Bitmap?)","saveText","saveScreenshot"):
    if s not in sess: raise SystemExit(f"Screen Lens assist callback missing: {s}")
wake=(voice/"JarvisWakeWordService.kt").read_text()
for s in ('DEFAULT_LANGUAGE = "en-US"',"checkRecognitionSupport","triggerModelDownload","KEY_LAST_ERROR",
          "createOnDeviceSpeechRecognizer","ACTION_STATE_CHANGED"):
    if s not in wake: raise SystemExit(f"Wake diagnostics missing: {s}")

tiles=[x.attrib.get("{http://schemas.android.com/apk/res/android}name") for x in a.findall("service")]
for name in (".voice.JarvisQuickSettingsTileService",".voice.JarvisLensQuickSettingsTileService",
             ".voice.JarvisMusicQuickSettingsTileService"):
    if name not in tiles: raise SystemExit(f"Quick Settings service missing: {name}")
shortcut_tiles=(voice/"JarvisShortcutTileServices.kt").read_text()
for s in ("JarvisLensQuickSettingsTileService","JarvisMusicQuickSettingsTileService",'shortcutMode = "lens"','shortcutMode = "music"'):
    if s not in shortcut_tiles: raise SystemExit(f"Quick Settings action missing: {s}")
if "contextualDiscoveryActionsAreLocal" not in tests.read_text():
    raise SystemExit("Screen Lens/Music ID parser tests missing")

print("Beta09 static release gate passed")
print("No global shutdown mode; inverse-action controls and real torch state verified")
print("Local phone commands bypass chat; Screen Lens and Music ID shortcuts verified")
print("Assistant screenshot flow, wake diagnostics and protected permission model verified")
