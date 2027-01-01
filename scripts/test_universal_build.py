#!/usr/bin/env python3
"""Regression tests for the environment the universal builder hands to kernel make."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import universal_build as build


def test_workflow_target_input_does_not_reach_make():
    # bindgen reads TARGET as a compiler target triple. An empty one switched Rust off.
    for value in ("", "onyx_defconfig"):
        env = build.kernel_make_environment({}, {"TARGET": value, "PATH": "/usr/bin"})
        assert "TARGET" not in env
        assert (env["ARCH"], env["LLVM"], env["PATH"]) == ("arm64", "1", "/usr/bin")


def test_device_profile_settings_reach_make():
    profile = {"msm_arch": "sun", "variant": "perf", "kernel_cflags": ["-DX"]}
    env = build.kernel_make_environment(profile, {"KCFLAGS": "-O2"})
    assert (env["MSM_ARCH"], env["VARIANT"], env["KCFLAGS"]) == ("sun", "perf", "-O2 -DX")


def test_rust_toolchain_script_picks_a_compiler_the_tree_builds_with():
    # ".u1" marks Android's patched rustc. Upstream has those features one release later.
    script = Path(__file__).resolve().parent / "kernel_rust_toolchain.sh"
    for named, expected in (("1.81.0.u1", "1.82.0"), ("1.83.0", "1.83.0")):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tree, tools = root / "tree", root / "bin"
            (tree / "arch/arm64/configs").mkdir(parents=True)
            (tree / "scripts").mkdir()
            tools.mkdir()
            (tree / "arch/arm64/configs/gki_defconfig").write_text("CONFIG_RUST=y\n")
            (tree / "build.config.constants").write_text("RUSTC_VERSION=" + named + "\n")
            (tree / "scripts/min-tool-version.sh").write_text('echo 0.65.1\n')
            for tool in ("rustup", "cargo"):
                stub = tools / tool
                stub.write_text('#!/bin/sh\necho "' + tool + ' $*" >> "' + str(root / "calls") + '"\n')
                stub.chmod(0o755)
            env = dict(os.environ, PATH=str(tools) + os.pathsep + os.environ["PATH"], GITHUB_ENV=str(root / "env"))
            subprocess.run(["bash", str(script), str(tree)], env=env, check=True, capture_output=True)
            calls = (root / "calls").read_text()
            assert "rustup toolchain install " + expected + " " in calls, calls
            assert "rust-src" in calls
            assert "cargo +" + expected + " install bindgen-cli --version 0.65.1" in calls, calls
            assert (root / "env").read_text() == "RUSTUP_TOOLCHAIN=" + expected + "\n"


def test_pahole_is_rebuilt_only_when_it_cannot_write_btf_for_this_kernel():
    # pahole 1.26 and older stop at 4096 per-CPU variables. Linux 6.12 GKI has more.
    script = Path(__file__).resolve().parent / "ensure_pahole.sh"
    commit = "52e071dbb1b6886471bf2c90eab95de89c5b3e0d"
    for installed, rebuilds in (("v1.25", True), ("v1.26", True), ("", True), ("v1.27", False), ("v1.30", False)):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tools, prefix, calls = root / "bin", root / "prefix", root / "calls"
            tools.mkdir()
            calls.write_text("")
            stubs = {
                "pahole": "echo " + installed if installed else "exit 127",
                "git": 'echo "git $*" >> "' + str(calls) + '"\ncase "$*" in *rev-parse*) echo ' + commit + ";; esac",
                "cmake": 'echo "cmake $*" >> "' + str(calls) + '"\n'
                         'if [ "$1" = --install ]; then mkdir -p "' + str(prefix / "bin") + '"; '
                         "printf '#!/bin/sh\\necho v1.30\\n' > \"" + str(prefix / "bin/pahole") + '"; '
                         'chmod +x "' + str(prefix / "bin/pahole") + '"; fi',
            }
            for name, body in stubs.items():
                stub = tools / name
                stub.write_text("#!/bin/sh\n" + body + "\n")
                stub.chmod(0o755)
            env = dict(os.environ, PATH=str(tools) + os.pathsep + os.environ["PATH"], GITHUB_PATH=str(root / "path"))
            subprocess.run(["bash", str(script), str(prefix)], env=env, check=True, capture_output=True)
            assert ("cmake --install" in calls.read_text()) is rebuilds, (installed, calls.read_text())
            if rebuilds:
                assert "fetch -q --depth=1 https://github.com/acmel/dwarves.git " + commit in calls.read_text()
                assert (root / "path").read_text() == str(prefix / "bin") + "\n"
            else:
                assert not (root / "path").exists()


def test_built_kernel_is_compared_with_the_frozen_module_abi():
    # Modules already on the phone load only when these symbol CRCs match.
    stg = "".join(
        'elf_symbol {\n  id: 0x1\n  name: "%s"\n  is_defined: true\n%s  full_name: "%s"\n}\n' % (name, crc, name)
        for name, crc in (("kept", "  crc: 0x0000000a\n"), ("changed", "  crc: 0x000000bb\n"),
                          ("uncrced", ""), ("only_in_a_module", "  crc: 0x000000cc\n")))
    symvers = "".join("0x%08x\t%s\tvmlinux\tEXPORT_SYMBOL_GPL\t\n" % pair for pair in ((10, "kept"), (0xdead, "changed"), (1, "vendor_extra")))
    with tempfile.TemporaryDirectory() as temp:
        tree, out = Path(temp) / "tree", Path(temp) / "out"
        out.mkdir()
        (out / "vmlinux.symvers").write_text(symvers)
        assert build.compare_frozen_abi(tree, out)["status"] == "not-compared"
        (tree / "gki/aarch64").mkdir(parents=True)
        (tree / "gki/aarch64/abi.stg").write_text(stg)
        report = build.compare_frozen_abi(tree, out)
        assert report == {"status": "mismatch", "compared": 2, "mismatched_count": 1, "mismatched": ["changed"]}, report
        # Linux 6.6 trees keep the same list under android/.
        (tree / "android").mkdir()
        (tree / "gki/aarch64/abi.stg").rename(tree / "android/abi_gki_aarch64.stg")
        assert build.compare_frozen_abi(tree, out)["compared"] == 2
        (out / "vmlinux.symvers").write_text(symvers.replace("0x0000dead", "0x000000bb"))
        assert build.compare_frozen_abi(tree, out)["status"] == "match"


def test_config_fragments_follow_the_rom_board_file():
    board = ("TARGET_KERNEL_SOURCE := kernel/x\n"
             "TARGET_KERNEL_CONFIG := \\\n    gki_defconfig \\\n    vendor/sun_perf.config \\\n    vendor/onyx_perf.config \\\n\n"
             "BOARD_KERNEL_CMDLINE := not_a_fragment.config\n")
    expected = ["arch/arm64/configs/vendor/sun_perf.config", "arch/arm64/configs/vendor/onyx_perf.config"]
    profile = {"rom_board_config": "https://example.invalid/BoardConfig.mk", "config_fragments": ["fallback.config"]}
    assert build.device_config_fragments(profile, lambda url: board) == (expected, True)

    def unreachable(url):
        raise OSError("offline")

    assert build.device_config_fragments(profile, unreachable) == (["fallback.config"], False)
    assert build.device_config_fragments(profile, lambda url: "nothing here") == (["fallback.config"], False)
    assert build.device_config_fragments({"config_fragments": ["fallback.config"]}, unreachable) == (["fallback.config"], False)
    # The offline fallback for the F7 must not lose the chip's own settings again.
    saved = json.loads((Path(__file__).resolve().parent.parent / "config/device-profiles.json").read_text())
    onyx = saved["devices"]["onyx"]["build"]
    assert onyx["config_fragments"] == expected, onyx["config_fragments"]
    assert onyx["rom_board_config"].endswith("/android_device_xiaomi_onyx/HEAD/BoardConfig.mk")


def make_module(folder: Path, name: str, source: str) -> Path:
    """Compile a tiny ELF object laid out like a kernel module."""
    (folder / (name + ".c")).write_text(source)
    subprocess.run(["cc", "-c", "-o", str(folder / (name + ".ko")), str(folder / (name + ".c"))], check=True)
    return folder / (name + ".ko")


def test_built_kernel_is_checked_against_the_rom_drivers():
    import rom_dissection
    with tempfile.TemporaryDirectory() as temp:
        rom, out = Path(temp) / "rom", Path(temp) / "out"
        rom.mkdir()
        out.mkdir()
        # One module with the classic version table and one with the Linux 6.12 extended one.
        make_module(rom, "user", (
            'struct v { unsigned long crc; char name[56]; };\n'
            'static const struct v t[] __attribute__((used, section("__versions"))) = '
            '{{0x11, "kept"}, {0x22, "changed"}, {0x33, "gone"}, {0x44, "from_a_module"}};\n'
            'static const char i[] __attribute__((used, section(".modinfo"))) = "vermagic=6.12.122-x SMP";\n'))
        make_module(rom, "extended", (
            'static const unsigned int c[] __attribute__((used, section("__version_ext_crcs"))) = {0x55};\n'
            'static const char n[] __attribute__((used, section("__version_ext_names"))) = "long_name";\n'))
        make_module(rom, "provider", "const long __ksymtab_from_a_module __attribute__((used)) = 0;\n")
        (rom / "broken.ko").write_bytes(b"not a module")
        abi = rom_dissection.read_module_abi([rom])
        assert abi["modules"] == 3 and abi["unreadable"] == 1, abi
        assert abi["imports"]["changed"] == [0x22] and abi["imports"]["long_name"] == [0x55], abi
        assert abi["exports"] == ["from_a_module"], abi
        assert abi["built_for"] == ["6.12.122-x"], abi
        abi_file = out / "rom-module-abi.json"
        abi_file.write_text(json.dumps(abi))
        symvers = out / "vmlinux.symvers"
        line = lambda crc, symbol: crc + "\t" + symbol + "\tvmlinux\tEXPORT_SYMBOL\t\n"
        symvers.write_text(line("0x00000011", "kept") + line("0x000000ee", "changed") + line("0x00000055", "long_name"))
        report = build.compare_rom_modules(abi_file, out)
        assert report["status"] == "mismatch" and report["symbols_checked"] == 5, report
        assert report["mismatched"] == ["changed"] and report["missing"] == ["gone"], report
        symvers.write_text(symvers.read_text().replace("0x000000ee", "0x00000022") + line("0x00000033", "gone"))
        assert build.compare_rom_modules(abi_file, out)["status"] == "match"
        # Drivers for another kernel series say nothing about this build.
        release = out / "include/config/kernel.release"
        release.parent.mkdir(parents=True)
        release.write_text("6.6.164-x\n")
        assert build.compare_rom_modules(abi_file, out)["status"] == "other-kernel"
        release.write_text("6.12.123-y\n")
        assert build.compare_rom_modules(abi_file, out)["status"] == "match"
        assert build.compare_rom_modules(out / "absent.json", out)["status"] == "not-compared"


def test_rom_kernel_names_its_compiler():
    import rom_dissection
    with tempfile.TemporaryDirectory() as temp:
        kernel, reports = Path(temp) / "Image", Path(temp) / "reports"
        for banner, expected in (
            (b"(Android (15071444, +pgo, +bolt, +lto, +mlgo, based on r596125) clang version 22.0.2, LLD 22.0.2)", "r596125"),
            (b"(Android (11368308, +pgo, based on r510928b) clang version 18.0.0, LLD 18.0.0)", "r510928b"),
            (b"(Ubuntu clang version 18.1.3, Ubuntu LLD 18.1.3)", None),
        ):
            kernel.write_bytes(b"\0\0Linux version 6.6.1-x (a@b) " + banner + b" #1 SMP\n\0")
            assert rom_dissection.kernel_evidence(kernel, reports).get("compiler_revision") == expected, banner


def test_the_compiler_that_built_the_rom_kernel_is_fetched():
    script = Path(__file__).resolve().parent / "rom_compiler.py"
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        remote = root / "remote"

        def git(*words):
            subprocess.run(["git", "-C", str(remote), "-c", "user.name=t", "-c", "user.email=t@t", *words],
                           check=True, capture_output=True)

        def commit(revision):
            clang = remote / ("clang-" + revision) / "bin/clang"
            clang.parent.mkdir(parents=True)
            clang.write_text("#!/bin/sh\necho 'Android clang version 22.0.2'\n")
            clang.chmod(0o755)
            git("add", "-A")
            git("commit", "-qm", revision)

        remote.mkdir()
        git("init", "-q", "-b", "main")
        git("config", "uploadpack.allowFilter", "true")
        commit("r111")
        git("checkout", "-q", "--orphan", "main-kernel")
        git("rm", "-rqf", ".")
        commit("r998")
        commit("r999")

        def run(report, name):
            paths = root / (name + ".path"), root / (name + ".env")
            report_file = root / (name + ".json")
            if report is not None:
                report_file.write_text(json.dumps(report))
            env = dict(os.environ, GITHUB_PATH=str(paths[0]), GITHUB_ENV=str(paths[1]))
            done = subprocess.run([sys.executable, "-B", str(script), "--report", str(report_file),
                                   "--dest", str(root / name), "--remote", "file://" + str(remote)],
                                  env=env, capture_output=True, text=True)
            return done, [p.read_text() if p.exists() else "" for p in paths]

        done, (path, env) = run({"kernel_candidates": [{"compiler_revision": "r999"}, {}]}, "found")
        folder = root / "found/clang-r999"
        assert done.returncode == 0, done.stderr
        assert path == str(folder / "bin") + "\n" and env == "JARVIS_CLANG_DIR=" + str(folder) + "\n", (path, env)
        assert not (root / "found/clang-r998").exists()
        # A revision kept only on another branch is still found.
        done, (path, _) = run({"kernel_candidates": [{"compiler_revision": "r111"}]}, "older")
        assert done.returncode == 0 and path.endswith("clang-r111/bin\n"), (done.stderr, path)
        # Without a ROM, or a ROM not built with Android clang, the system compiler stays.
        for report, name in ((None, "none"), ({"kernel_candidates": [{}]}, "gcc")):
            done, written = run(report, name)
            assert done.returncode == 0 and written == ["", ""], (name, done.stderr, written)
        # Never fall back silently when the ROM's compiler is known but cannot be had.
        done, written = run({"kernel_candidates": [{"compiler_revision": "r12345"}]}, "absent")
        assert done.returncode != 0 and "r12345" in done.stderr and written == ["", ""], done.stderr


def test_rust_bindings_use_the_rom_compiler_library_when_it_works():
    script = Path(__file__).resolve().parent / "kernel_rust_toolchain.sh"
    for libclang, record, bindgen, uses_library in (
        ("22.0.2", "x: i32", "0.72.1", True),
        ("22.0.2", "_address: u8", "0.72.1", False),
        ("18.0.0", "x: i32", "0.65.1", True),
    ):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tree, tools, clang = root / "tree", root / "bin", root / "clang-r1"
            (tree / "arch/arm64/configs").mkdir(parents=True)
            (tree / "scripts").mkdir()
            (clang / "lib").mkdir(parents=True)
            tools.mkdir()
            (clang / "AndroidVersion.txt").write_text(libclang + "\nbased on r1\n")
            (tree / "arch/arm64/configs/gki_defconfig").write_text("CONFIG_RUST=y\n")
            (tree / "build.config.constants").write_text("RUSTC_VERSION=1.83.0\n")
            (tree / "scripts/min-tool-version.sh").write_text("echo 0.65.1\n")
            stubs = {"rustup": "exit 0", "cargo": 'echo "cargo $*" >> "' + str(root / "calls") + '"',
                     "bindgen": "echo 'pub struct probe_b { pub " + record + " }'"}
            for name, body in stubs.items():
                (tools / name).write_text("#!/bin/sh\n" + body + "\n")
                (tools / name).chmod(0o755)
            env = dict(os.environ, PATH=str(tools) + os.pathsep + os.environ["PATH"],
                       GITHUB_ENV=str(root / "env"), JARVIS_CLANG_DIR=str(clang))
            subprocess.run(["bash", str(script), str(tree)], env=env, check=True, capture_output=True)
            assert "install bindgen-cli --version " + bindgen + " " in (root / "calls").read_text()
            written = (root / "env").read_text()
            assert (("LIBCLANG_PATH=" + str(clang / "lib")) in written) is uses_library, (libclang, record, written)


if __name__ == "__main__":
    test_workflow_target_input_does_not_reach_make()
    test_device_profile_settings_reach_make()
    test_rust_toolchain_script_picks_a_compiler_the_tree_builds_with()
    test_pahole_is_rebuilt_only_when_it_cannot_write_btf_for_this_kernel()
    test_built_kernel_is_compared_with_the_frozen_module_abi()
    test_config_fragments_follow_the_rom_board_file()
    test_built_kernel_is_checked_against_the_rom_drivers()
    test_rom_kernel_names_its_compiler()
    test_the_compiler_that_built_the_rom_kernel_is_fetched()
    test_rust_bindings_use_the_rom_compiler_library_when_it_works()
    print("Universal builder environment tests passed.")
