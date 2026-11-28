# Jarvis Build and Security Labs

This document describes the plain-language entry points and the specialist workflows behind them.

For Autopilot/Guided/Hybrid modes, the complete optional settings schema and currently deferred controls are documented in [Advanced Builder Options](ADVANCED-BUILDER-OPTIONS.md). One-sentence Telegram commands remain the default; the advanced JSON is only an override surface.

## Start from Telegram

Use the private owner-only Jarvis Telegram chat. You do not need to know compiler names, Git branches, commit hashes, kernel defconfigs, ABIs, or Gradle tasks for ordinary requests.

### Build something

Send:

```text
/build <describe what you want to make or compile>
```

Examples:

```text
/build build the ARM64 kernel for my phone from https://sourceforge.net/projects/example/files/kernel.zip
/build create a simple Android app from zero that tracks expenses
/build create a Zygisk module that reports the current process name
/build create a KernelPatch demo KPM from zero
/build package this Magisk module https://example.org/module-source.zip
/build build generic AOSP from zero
/build build a ROM for POCO F7 from https://example.org/rom-manifest
```

Jarvis classifies the request, calls the matching specialist brain, chooses a build profile, resolves defaults and dispatches the unified workflow. Branches and tags are optional. When no ref is given, Git uses its default branch; archive downloads have no Git ref.

### Security testing

Send:

```text
/securitylab <describe what you want audited or tested>
```

Examples:

```text
/securitylab audit this APK for risky permissions and signing issues https://example.org/app.apk
/securitylab inspect this source archive for security weaknesses https://example.org/source.zip
/securitylab check the security headers on my website https://example.org
/securitylab create a local practice lab and test the scanner
```

Jarvis's Security Lab brain selects one of the supported profiles:

| Profile | What runs |
|---|---|
| Source review | Secret-pattern scan, risky API/config heuristics, Android manifest checks |
| APK review | APK container structure, DEX/native ABI inventory, signature verification, permissions, JADX Java-like decompilation and Apktool Smali/resource decoding |
| Web baseline | One HTTPS origin request and a low-impact review of TLS/HTTP security headers and cookie flags |
| Local lab | Generates harmless source fixtures, then runs the source scanner against them |

Web testing requires you to state that you own the site or have permission to test it. The current web profile is intentionally non-invasive: it does not crawl, fuzz, exploit, brute-force, authenticate to, or modify the target. Source/APK review is static analysis, not a full penetration test or certification.

The APK profile also packages a `apk-decompilation.zip` containing JADX source output and Apktool Smali/resources when decompilation completes within the safety limits. JADX output is reconstructed Java-like code, not original Kotlin/Java source; Apktool output is Smali and decoded Android resources. These are inspection artifacts, not a trustworthy source tree for production rebuilds.

The Security Lab uploads a JSON report, a Markdown report, context/evidence files, decompilation output when applicable and SHA-256 checksums. Artifacts are retained for 30 days.

## Supported source inputs

The source intake accepts public HTTPS Git repositories and downloadable source archives. It is not restricted to GitHub.

Supported common paths include:

- GitHub, GitLab, Android Gitiles and other public Git endpoints supported by Git.
- SourceForge project file pages and direct downloads.
- Direct HTTPS ZIP, TAR, TAR.GZ, TGZ, TAR.XZ and TAR.BZ2 source archives.
- Public Dropbox, Google Drive, OneDrive and MediaFire share/download links.
- Public direct-download URLs from other HTTPS file hosts.

The source fetcher follows HTTPS redirects, rejects private/local network destinations, checks archive paths before extraction, calculates a source digest and limits source archives to 6 GB. Private/login-only links are not public sources. Private GitHub/GitLab access requires a separately configured `SOURCE_ACCESS_TOKEN` secret; credentials must not be placed in a message or URL.

A browser page that requires a login, consent click or JavaScript-only interaction may not be a downloadable source. For those cases, use a public direct download or make the file available to the configured builder.

## What "from zero" means in each lab

| Lab | From-zero foundation | Output / important boundary |
|---|---|---|
| Android app | Jarvis's app-builder brain generates project source and Gradle files | Debug APK. It must still pass compilation and tests before release signing. |
| Script module ZIP | Jarvis's module-builder brain generates module metadata and scripts | Installable ZIP package. Compilation/packaging does not install or flash it. |
| Zygisk | Official Zygisk sample framework plus Jarvis-generated native module overlay | ABI-specific shared libraries and a module ZIP. The sample API/framework is an upstream dependency. |
| KPM | KernelPatch framework plus Jarvis-generated KPM overlay | `.kpm` output and artifact ZIP. Runtime kernel compatibility must be checked separately. |
| Generic ARM64 kernel | Official upstream Linux kernel source from kernel.org | Generic kernel build output. This is **not** a phone-ready kernel for a specific device. |
| Device kernel (Kbuild) | Requires the correct vendor/device kernel tree, defconfig/fragments, toolchain and packaging data | Jarvis discovers configs and compiles only when a target is unique. |
| Device kernel (Kleaf/Bazel) | Requires the actual Bazel/Kleaf workspace and its repository-provided `tools/bazel` launcher | Jarvis detects `kernel_aarch64_dist` in the BUILD files, chooses a unique target, and runs the Kleaf dist command. If more than one target exists, it reports candidates instead of guessing. |
| Generic AOSP | Official `android-latest-release` manifest | Requires the dedicated `aosp64` runner. Generic AOSP targets are not a custom phone ROM. |
| Device ROM | Requires the ROM manifest plus device tree, vendor/device dependencies and firmware compatibility | The AOSP job can discover a lunch target from the synced tree. A device name alone cannot generate proprietary vendor blobs or a complete device tree. |

The dedicated AOSP runner is currently disabled in the Telegram gateway. It must be provisioned separately with Linux x86-64, at least 64 GiB RAM and at least 400 GiB free disk, then enabled by an administrator. A request is not queued while that flag is off.

## How kernel target discovery works

You do not need to supply an ARM64 target string. The kernel builder fixes the architecture to ARM64 and inspects the source tree.

For Kbuild it scans `arch/arm64/configs` and tries to find a unique defconfig matching the device codename. For Kleaf it looks for the repository's `tools/bazel` launcher and a `kernel_aarch64_dist` declaration in the Bazel BUILD files.

- One unique match: Jarvis can continue to compilation.
- Several matches: Jarvis returns the candidate list instead of choosing randomly.
- No match: Jarvis produces a discovery report and stops before compilation.
- Kleaf/Bazel-only trees: Jarvis detects the `kernel_aarch64_dist` dist target when unique; a Kbuild defconfig is not interchangeable.

The same rule applies to KPM project directories and AOSP lunch targets: discovery happens first, and ambiguous targets are not silently guessed.

## What each job produces

A successful build normally uploads:

- The compiled artifact(s), module ZIP or APK.
- Build logs and a build metadata file.
- Source Git revision or archive SHA-256 digest.
- A SHA-256 checksum for the final package.
- Relevant source/target discovery and security-review reports.

The universal build workflow retains artifacts for 14 days. The Security Lab retains its report bundle for 30 days. The exact retention is defined in the respective workflow files.

## Follow-up commands

```text
/status
/job <run-id>
```

Legacy shortcuts remain available but are no longer the preferred path:

- `/kernelrepo <source-link>`
- `/zygiskrepo <source-link>`
- `/kpmrepo <source-link>`
- `/modulezip <description-or-source-link>`

## Manual GitHub Actions entry point

The unified workflow is here:

https://github.com/TalhaJubair007/Jarvis-Computing-Field/actions/workflows/jarvis-universal-builder.yml

Security Lab:

https://github.com/TalhaJubair007/Jarvis-Computing-Field/actions/workflows/jarvis-security-lab.yml

The GitHub mobile website may hide the workflow button; the Telegram commands avoid that manual UI entirely.

## Important accuracy notes

- A completed build means the compiler and the workflow's configured checks completed. It does not prove a kernel boots or a module is safe on a real phone.
- Static scans are heuristic and can produce false positives and false negatives.
- Source/build scripts are treated as untrusted input. The builder does not automatically run arbitrary installer scripts or flash images to a device.
- A generated starter is a source project, not an assertion that the entire requested product is production-ready. The workflow must compile it and the user-facing result must distinguish successful compilation from functional/device testing.
