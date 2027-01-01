"""Run the GKI builder's version resolver with a fake git and check which SUSFS each root gets.

KernelSU-Next is always built from the newest fork, and that fork calls functions
only the newest SUSFS declares. A pinned SUSFS therefore stops compiling.
"""
import hashlib
import os
import re
import subprocess
import tempfile
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/main.yml"
FAMILIES = ["android12_5_10", "android13_5_10", "android13_5_15", "android14_5_15",
            "android14_6_1", "android15_6_6", "android16_6_12"]

FAKE_GIT = """#!/usr/bin/env python3
import hashlib, sys
repo, ref = sys.argv[2], sys.argv[3]
print(hashlib.sha1(f"{repo} {ref}".encode()).hexdigest() + "\\t" + ref)
"""


def tip(family):
    android, version = family.split("_", 1)
    branch = f"gki-{android}-{version.replace('_', '.')}"
    key = f"https://gitlab.com/simonpunk/susfs4ksu.git refs/heads/{branch}"
    return hashlib.sha1(key.encode()).hexdigest()


def resolver_script(text):
    block = text.split("        id: resolve\n", 1)[1].split("        run: |\n", 1)[1]
    lines = []
    for line in block.split("\n"):
        if line and not line.startswith(" " * 10):
            break
        lines.append(line[10:])
    return "\n".join(lines)


def resolve(mode, root="KernelSU-Next"):
    values = {"github.event_name": "workflow_dispatch", "inputs.use_susfs": "true",
              "inputs.commit_mode || 'verified'": "verified",
              "inputs.root_flavor || 'All (KernelSU-Next + KernelSU + BakaSU)'": root}
    script = re.sub(r"\$\{\{\s*(.*?)\s*\}\}", lambda m: values.get(m.group(1), ""),
                    resolver_script(WORKFLOW.read_text()))
    with tempfile.TemporaryDirectory() as tmp:
        fake = Path(tmp) / "git"
        fake.write_text(FAKE_GIT)
        fake.chmod(0o755)
        output = Path(tmp) / "output"
        env = dict(os.environ, PATH=f"{tmp}:{os.environ['PATH']}", GITHUB_OUTPUT=str(output),
                   SUSFS_VERSION_MODE=mode, SUSFS_CUSTOM_COMMIT="", SUSFS_ENABLED="true",
                   INPUT_KERNEL_BUILD_VERSION="6.12.x-android16", INPUT_ROOT_FLAVOR=root)
        done = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr[-2000:]
        return dict(line.split("=", 1) for line in output.read_text().splitlines() if "=" in line)


def test_kernelsu_next_gets_the_newest_susfs_even_in_verified_mode():
    outputs = resolve("verified")
    for family in FAMILIES:
        assert outputs.get(f"susfs_commit_{family}_next") == tip(family), f"{family}: next is not at the newest SUSFS"
        assert outputs[f"susfs_commit_{family}"] != tip(family), f"{family}: the other roots lost their pin"


def test_latest_compatible_mode_gives_every_root_the_newest_susfs():
    outputs = resolve("latest-compatible")
    for family in FAMILIES:
        assert outputs[f"susfs_commit_{family}"] == tip(family)
        assert outputs.get(f"susfs_commit_{family}_next") == tip(family)


def test_every_build_job_hands_kernelsu_next_its_own_susfs():
    text = WORKFLOW.read_text()
    for family in FAMILIES:
        declared = (f"      susfs_commit_{family}_next: "
                    f"${{{{ steps.resolve.outputs.susfs_commit_{family}_next }}}}")
        assert declared in text, f"{family}: resolve-sources does not publish the next commit"
        chosen = (f"      susfs_commit: ${{{{ matrix.root.root_flavor == 'next' && "
                  f"needs.resolve-sources.outputs.susfs_commit_{family}_next || ")
        assert chosen in text, f"{family}: the build job does not use it"


if __name__ == "__main__":
    for name, check in list(globals().items()):
        if name.startswith("test_"):
            check()
    print("GKI SUSFS resolver tests passed.")
