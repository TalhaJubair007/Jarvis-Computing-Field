#!/usr/bin/env python3
"""Apply deterministic Android API fixes to the pinned Jarvis 1.17.1 Beta02 source."""

from pathlib import Path
import sys

project = Path(sys.argv[1]).resolve()
app = project / "app/src/main"
java = app / "java/ai/jarvis/mobile/assistant"

def replace_once(path: Path, old: str, new: str, label: str) -> None:
    source = path.read_text(encoding="utf-8")
    count = source.count(old)
    if count != 1:
        raise SystemExit(f"{label}: expected one source match, found {count}; refusing to patch")
    path.write_text(source.replace(old, new, 1), encoding="utf-8")

replace_once(
    java / "JarvisApp.kt",
    "            Divider(color = Line)",
    "            androidx.compose.material3.HorizontalDivider(color = Line)",
    "Material3 divider API",
)

replace_once(
    java / "MainActivity.kt",
    "contentResolver, Settings.Secure.VOICE_RECOGNITION_SERVICE",
    'contentResolver, "voice_recognition_service"',
    "public secure-setting key",
)

main_activity = java / "MainActivity.kt"
source = main_activity.read_text(encoding="utf-8")
helper = (
    "    private fun hasMicPermission(): Boolean =\n"
    "        ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED\n\n"
)
marker = "    fun requestAssistantRole(launch: (Intent) -> Unit) {"
if source.count(marker) != 1:
    raise SystemExit("microphone permission helper: expected one insertion point")
source = source.replace(marker, helper + marker, 1)
main_activity.write_text(source, encoding="utf-8")

phone = java / "core/PhoneActionExecutor.kt"
source = phone.read_text(encoding="utf-8")
count = source.count("import android.app.AlarmClock")
if count != 1:
    raise SystemExit(f"Android AlarmClock import: expected one match, found {count}")
source = source.replace("import android.app.AlarmClock", "import android.provider.AlarmClock", 1)
old_signature = "    fun execute(action: LocalAction): String = try {\n        when (action) {"
new_signature = "    fun execute(action: LocalAction): String {\n        return try {\n            when (action) {"
if source.count(old_signature) != 1:
    raise SystemExit("PhoneActionExecutor expression body: expected one match")
source = source.replace(old_signature, new_signature, 1)
old_catch = (
    '    } catch (e: Exception) {\n'
    '        "I couldn\'t complete that phone action: ${e.message ?: "Android did not accept the request"}."\n'
    '    }\n\n'
    '    private fun openInstalledApp'
)
new_catch = (
    '        } catch (e: Exception) {\n'
    '            "I couldn\'t complete that phone action: ${e.message ?: "Android did not accept the request"}."\n'
    '        }\n'
    '    }\n\n'
    '    private fun openInstalledApp'
)
if source.count(old_catch) != 1:
    raise SystemExit("PhoneActionExecutor catch block: expected one match")
source = source.replace(old_catch, new_catch, 1)
phone.write_text(source, encoding="utf-8")

voice_session = java / "voice/JarvisVoiceSession.kt"
source = voice_session.read_text(encoding="utf-8")
import_marker = "import android.view.View\n"
if source.count(import_marker) != 1:
    raise SystemExit("AssistStructure input type import: expected one match")
source = source.replace(import_marker, import_marker + "import android.text.InputType\n", 1)
if source.count("if (!node.isPassword) {") != 1:
    raise SystemExit("AssistStructure password property: expected one match")
source = source.replace("if (!node.isPassword) {", "if (!isSensitiveNode(node)) {", 1)
method_marker = "    private fun launchJarvis(startListening: Boolean) {"
method = """    private fun isSensitiveNode(node: android.app.assist.AssistStructure.ViewNode): Boolean {
        val inputClass = node.inputType and InputType.TYPE_MASK_CLASS
        val variation = node.inputType and InputType.TYPE_MASK_VARIATION
        val textPassword = inputClass == InputType.TYPE_CLASS_TEXT && variation in setOf(
            InputType.TYPE_TEXT_VARIATION_PASSWORD,
            InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD,
            InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD
        )
        val numberPassword = inputClass == InputType.TYPE_CLASS_NUMBER &&
            variation == InputType.TYPE_NUMBER_VARIATION_PASSWORD
        val autofillPassword = node.autofillHints?.any {
            it.equals(View.AUTOFILL_HINT_PASSWORD, ignoreCase = true)
        } == true
        return textPassword || numberPassword || autofillPassword
    }

"""
if source.count(method_marker) != 1:
    raise SystemExit("password filtering helper: expected one insertion point")
source = source.replace(method_marker, method + method_marker, 1)
voice_session.write_text(source, encoding="utf-8")

test_file = project / "app/src/test/java/ai/jarvis/mobile/assistant/core/LocalCommandParserTest.kt"
wifi_assertion = '        assertNull(LocalCommandParser.parse("open Wi-Fi settings"))'
wifi_test = test_file.read_text(encoding="utf-8")
wifi_count = wifi_test.count(wifi_assertion)
if wifi_count < 1:
    raise SystemExit("Wi-Fi settings parser test expectation: no stale assertion found")
wifi_test = wifi_test.replace(
    wifi_assertion,
    '        assertEquals(LocalAction.WifiSettings, LocalCommandParser.parse("open Wi-Fi settings"))'
)
test_file.write_text(wifi_test, encoding="utf-8")

print(f"Applied 8 deterministic Android source and test corrections to Jarvis Beta02 (updated {wifi_count} Wi-Fi assertions).")
