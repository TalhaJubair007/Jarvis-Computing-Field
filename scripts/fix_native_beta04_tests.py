#!/usr/bin/env python3
"""Normalize Beta04 unit-test expectations and the wake feature status label."""
from pathlib import Path
import sys

test_file = Path(sys.argv[1]).resolve()
project = Path(sys.argv[2]).resolve()
source = test_file.read_text(encoding="utf-8")
old = '        assertNull(LocalCommandParser.parse("open Wi-Fi settings"))'
new = '        assertEquals(LocalAction.WifiSettings, LocalCommandParser.parse("open Wi-Fi settings"))'
count = source.count(old)
if count:
    source = source.replace(old, new)
    test_file.write_text(source, encoding="utf-8")
    print(f"Updated {count} Wi-Fi settings assertion(s) to match the explicit local parser route.")
else:
    print("Wi-Fi settings test expectations already match the local parser route.")

app_file = project / "app/src/main/java/ai/jarvis/mobile/assistant/JarvisApp.kt"
app_source = app_file.read_text(encoding="utf-8")
old_label = 'StatusLine("Hey Jarvis", "OEM/DSP hotword enrollment check needed", Icons.Default.GraphicEq)'
new_label = 'StatusLine("Hey Jarvis", "Opt-in local software wake phrase", Icons.Default.GraphicEq)'
label_count = app_source.count(old_label)
if label_count == 1:
    app_source = app_source.replace(old_label, new_label, 1)
    app_file.write_text(app_source, encoding="utf-8")
    print("Updated the Home status label to reflect the shipped software wake listener.")
elif label_count == 0 and new_label in app_source:
    print("Home wake phrase status label is already current.")
else:
    raise SystemExit(f"Wake phrase status label expected one old or one current match; got old={label_count}.")

