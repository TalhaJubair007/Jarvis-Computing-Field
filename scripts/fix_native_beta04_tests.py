#!/usr/bin/env python3
"""Normalize a stale local Wi-Fi command assertion after the Beta04 source patch."""
from pathlib import Path
import sys

test_file = Path(sys.argv[1]).resolve()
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
