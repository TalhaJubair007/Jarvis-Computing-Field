#!/usr/bin/env python3
"""Discover a safe AOSP/ROM lunch target from the checked-out product tree."""
from __future__ import annotations
import argparse, json, re
from pathlib import Path

SKIP={".repo","out",".git","prebuilts","external"}
TARGET_RE=re.compile(r"\b([A-Za-z0-9_.+]+-(?:[A-Za-z0-9_.+]+-)?(?:userdebug|user|eng))\b")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--root",required=True)
    p.add_argument("--device",default="")
    p.add_argument("--target",default="")
    p.add_argument("--output",required=True)
    a=p.parse_args()
    root=Path(a.root).resolve()
    candidates=set()
    files_seen=0
    if a.target.strip():
        result={"state":"selected","target":a.target.strip(),"reason":"Explicit target supplied."}
    else:
        for base,dirs,names in __import__("os").walk(root):
            dirs[:]=[d for d in dirs if d not in SKIP and not d.startswith(".")]
            if "AndroidProducts.mk" not in names: continue
            file=Path(base)/"AndroidProducts.mk"
            try:
                if file.stat().st_size>512_000: continue
                text=file.read_text(encoding="utf-8",errors="ignore")
            except OSError: continue
            files_seen+=1
            active=False
            for line in text.splitlines():
                stripped=line.strip()
                if re.match(r"COMMON_LUNCH_CHOICES\s*[:+?]?=",stripped):
                    active=True
                elif active and re.match(r"[A-Z][A-Z0-9_]*\s*[:+?]?=",stripped):
                    active=False
                if active:
                    candidates.update(TARGET_RE.findall(line))
        ordered=sorted(candidates)
        device=a.device.strip().lower()
        hits=[x for x in ordered if device and device in x.lower()]
        preferred=[x for x in hits if x.endswith("-userdebug")]
        if len(preferred)==1:
            result={"state":"selected","target":preferred[0],"reason":"Unique userdebug lunch target matched the device codename; userdebug is preferred for device development."}
        elif len(hits)==1:
            result={"state":"selected","target":hits[0],"reason":"Unique lunch target matched the device codename."}
        elif len(hits)>1:
            result={"state":"needs-target","target":"","reason":"More than one compatible lunch target matched the device codename after userdebug preference.","candidates":hits[:80]}
        elif not device and "aosp_cf_x86_64_only_phone-aosp_current-userdebug" in ordered:
            result={"state":"selected","target":"aosp_cf_x86_64_only_phone-aosp_current-userdebug","reason":"Default generic Cuttlefish phone target from the current AOSP release tree."}
        elif not device:
            generic=[x for x in ordered if re.search(r"(?:aosp_cf_x86_64|aosp_arm64)",x,re.I)]
            if len(generic)==1:
                result={"state":"selected","target":generic[0],"reason":"Only one generic AOSP target was found."}
            else:
                result={"state":"needs-target","target":"","reason":"No unique generic AOSP target was found.","candidates":generic[:80] or ordered[:80]}
        else:
            result={"state":"needs-target","target":"","reason":"No lunch target uniquely matched the device codename. A matching device tree/product definition may be missing.","candidates":ordered[:80]}
        result["android_products_files_seen"]=files_seen
    Path(a.output).write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps(result,indent=2))
if __name__=="__main__":
    main()
