import sys, re
sys.dont_write_bytecode = True
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import universal_build as build
out = Path(sys.argv[1]); tree = Path(sys.argv[2])
pairs = {}
for cmd in out.rglob(".*.o.cmd"):
    for name, crc in re.findall(r"^#SYMVER (\S+) (0x[0-9a-f]+)", cmd.read_text(errors="replace"), re.M):
        pairs[name] = crc
work = out / "abi-probe"; work.mkdir(exist_ok=True)
(work / "vmlinux.symvers").write_text("".join(f"{c}\t{n}\tvmlinux\tEXPORT_SYMBOL\t\n" for n, c in pairs.items()))
r = build.compare_frozen_abi(tree, work)
print(len(pairs), "exports;", r["status"], r["compared"], "compared,", r["mismatched_count"], "mismatched")
print(r["mismatched"][:12])
