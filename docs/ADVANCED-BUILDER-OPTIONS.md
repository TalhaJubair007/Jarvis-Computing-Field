# Jarvis Advanced Builder Controls

Jarvis has two ways to work:

- **Autopilot**: describe the outcome in one sentence. The specialist inspects accessible uploads, looks for relevant maintainer sources, identifies the project/build system, selects compatible defaults and runs the workflow.
- **Guided**: supply only the overrides you know. Every other field remains automatic.
- **Hybrid**: Autopilot discovers the project and its compatibility needs, then applies the explicit overrides.

The controls below are optional. Blank values do not become missing prerequisites.

## One-command entry points

In the private Telegram bot:

```text
/build build and validate the latest compatible ARM64 kernel for my device, preserve its existing manager, add the latest compatible SUSFS and include its userspace companion
/securitylab audit the attached APK for risky permissions, exported components, secrets and dependency risks
```

Attach a file in the same Telegram message or caption it with the command. Jarvis stores supported attachments in the private file store, discovers them by filename/type/context and uses a short-lived signed URL for the build runner. Telegram uploads are subject to the private store's per-file limit; larger sources should use a public HTTPS share/download URL.

A normal request does not need a path, branch, defconfig, KPM folder, compiler version or scanner list.

## Guided JSON shape

For direct GitHub Actions runs, the Universal Builder, Kernel Builder and Security Lab expose an optional `advanced_options_json` input. The Telegram planner can populate the same object automatically from a natural-language request.

Use grouped JSON to keep it readable:

```json
{
  "builder_mode": "hybrid",
  "source": {
    "strategy": "upload-first",
    "provider_order": ["telegram", "gitlab", "sourceforge", "github", "xda", "official"],
    "max_gb": 6
  },
  "kernel": {
    "build_system": "auto",
    "config_policy": "preserve",
    "toolchain": "auto",
    "llvm_ias": "auto",
    "lto": "auto",
    "jobs": 2,
    "ccache": true
  },
  "manager": {
    "implementation": "kernelsu-next",
    "mode": "ci-latest",
    "variant": "spoofed",
    "ci_channel": "https://t.me/ksunext_ci",
    "switch_policy": "preserve"
  },
  "susfs": {
    "enabled": true,
    "kernel_version": "latest",
    "userspace_version": "latest",
    "android_version": "android15",
    "profile": "hide-core",
    "features": {
      "KSU_SUSFS_SUS_PATH": true,
      "KSU_SUSFS_SUS_MOUNT": true,
      "KSU_SUSFS_OPEN_REDIRECT": false
    },
    "allow_experimental": false
  },
  "security": {
    "depth": "deep",
    "secret_scan": true,
    "dependency_scan": true,
    "android_manifest": true,
    "decompile": true,
    "web_headers": true,
    "tls_check": true,
    "include_evidence": true
  }
}
```

The schema accepts grouped objects and equivalent flat keys. Unknown keys are retained in the options report as unapplied; unsupported values are not silently treated as active settings. The normalized report is included in build preparation artifacts.

## Source discovery and intake

| Key | Choices / meaning | Current behavior |
|---|---|---|
| `source.strategy` | `auto`, `search`, `upload-first`, `link-first`, `preserve`, `from-zero` | Controls source preference. `preserve` stops rather than substituting a blank project. `from-zero` deliberately starts from a supported clean foundation. |
| `source.provider` | `auto`, `github`, `gitlab`, `googlesource`, `sourceforge`, `telegram`, `xda`, `official`, `direct` | Search preference, not a single-host restriction. Relevant authoritative alternatives remain eligible. |
| `source.provider_order` | Array of provider names | Ordered search priority. |
| `source.url`, `source.ref` | HTTPS source URL and branch/tag/commit string | Overrides inferred source/ref. Credentials in URLs are rejected. |
| `source.max_gb` | 1 to 6 | Archive intake limit used by the standard Universal, Kernel and Security source-fetch paths. |
| `source.subdirectory` | Safe relative path | Selects a project nested within an extracted source archive. |

Autopilot considers the source ecosystem appropriate to the target. KernelSU Next release variants may originate in its Telegram CI channel; SUSFS kernel source and matrix evidence come from different upstreams; some projects publish through GitLab, SourceForge, Android Gitiles, XDA-linked maintainer pages or Telegram.

Public HTTPS retrieval rejects private/local network destinations and unsafe archive paths. Login-only content must be made available through an allowed private upload or public download/share link. The currently connected database contains file metadata and a private upload bucket, not a general-purpose source-code checkout registry; Jarvis does not pretend that an arbitrary database is a source repository.

## Kernel and compiler options

| Key | Choices / meaning |
|---|---|
| `kernel.build_system` | `auto`, `kbuild`, `kleaf`, `bazel`, `custom` |
| `kernel.defconfig` | Exact relative ARM64 defconfig; omitted means source/device discovery |
| `kernel.bazel_target` | Exact Bazel label such as `//common:kernel_aarch64_dist` |
| `kernel.build_script` | Safe relative maintainer script path |
| `kernel.config_policy` | `auto`, `preserve`, `defconfig`, `fragment`, `merge` |
| `kernel.config_fragments` | Array of relative Kconfig fragment paths |
| `config_overrides` | Object of Kconfig symbol names to `y`, `m`, `n` or a numeric value |
| `kernel.toolchain` | `auto`, `llvm`, `gcc` |
| `kernel.compiler_version` | Exact compiler version preference |
| `kernel.llvm_ias` | `auto`, `true`, `false` |
| `kernel.lto` | `auto`, `none`, `thin`, `full` |
| `kernel.jobs` | 1 to 4; recovery may reduce parallelism after memory pressure |
| `kernel.ccache` | Try ccache when the runner provides it |
| `kernel.make_args` | Additional final make arguments, excluding output-dir/job overrides |
| `kernel.cross_compile`, `kernel.cross_compile_arm32` | Cross-compiler prefixes |
| `kernel.extra_env` | Array of `KEY=value` entries, excluding protected runner variables |
| `kernel.allow_maintainer_build_script` | Must be explicitly true before a custom maintainer script can execute |

The compiler resolver inspects the source's `build.config`, declared compiler path, bundled toolchains and source-compatible compiler settings before using a generic runner compiler. A requested exact Clang version is checked; it is not silently substituted.

Provider `.config` and source files are preserved by default. Use `kernel.config_policy=defconfig` when intentionally starting from a clean discovered defconfig. A custom build script is a deliberate guided action and is not executed merely because it exists in a source archive.

A generic upstream Linux build is a generic kernel baseline, not a phone-ready kernel. A device build needs the matching device kernel tree, device/vendor dependencies, compatible configuration and packaging information.

## Root managers and SUSFS

| Key | Choices / meaning |
|---|---|
| `manager.implementation` | `auto`, `none`, `kernelsu-next`, `kernelsu`, `bakasu`, `sukisu-nova`, `kowsu`, `finasu`, `apatch`, `magisk`, `kernelpatch`, `custom` |
| `manager.mode` | `latest`, `latest-dev`, `ci-latest` |
| `manager.variant` | `auto`, `normal`, `spoofed` |
| `manager.ci_channel` | Manager CI/release channel URL |
| `manager.ref`, `manager.source_url` | Exact manager revision or source override |
| `manager.switch_policy` | `preserve`, `additive`, `replace`, `never-switch` |
| `manager.allow_switch` | Explicit permission for a manager migration |
| `manager.package_apk` | Whether a verified companion manager APK should be bundled |
| `susfs.enabled` | Enable SUSFS discovery/application |
| `susfs.kernel_version` | Kernel patch version or `latest` |
| `susfs.userspace_version` | Separate userspace companion version or `latest` |
| `susfs.android_version` | Android GKI branch hint such as `android15` |

The Cloud Workspace exposes these as guided controls instead of requiring a JSON edit: manager family, release channel, KernelSU Next Normal/Spoofed CI variant, optional manager branch/tag/commit pin, custom manager source and CI channel, verified manager APK packaging, and existing-manager policy (`preserve`, `additive`, `replace`, `never-switch`). `preserve` and `never-switch` protect the active KSU driver. `additive` may package separate boot-image-manager or KPM tooling alongside the existing KSU driver, but it refuses to put two KSU-family drivers in the same `drivers/kernelsu` slot. `replace` explicitly authorizes switching that slot; an existing provider directory is backed up before rewiring, and provider source remains in the build artifact. The SUSFS helper separately controls enablement, kernel patch version, Android GKI branch, userspace module version and companion ZIP packaging. Blank version hints mean latest compatible; no path or defconfig is needed.

The default manager policy preserves a different provider manager. Replacing it requires an explicit switch policy/permission. Jarvis reports the integration family before applying changes:
- **KernelSU Next, KernelSU, BakaSU, SukiSU Nova, KOWSU and FinaSU** use KSU-family kernel integration helpers. The source and exact manager-specific compatibility are checked before the provider tree is mutated.
- **APatch and Magisk** are boot-image manager/tooling paths. They are synchronized and their verified companion APK may be packaged, but they are not inserted as `CONFIG_KSU` kernel drivers.
- **KernelPatch** is handled as the KPM engine, not as a KSU root-manager driver.
- **Custom** manager sources must expose a unique, verifiable KSU kernel Kconfig/Makefile integration. Jarvis does not execute arbitrary remote setup scripts.

The helper rejects known unsupported combinations before source mutation: KOWSU with SUSFS, SUSFS with APatch/Magisk/KernelPatch/none, and FinaSU without SUSFS. The selected source is still checked against the live kernel and versioned compatibility matrix; a UI selection is not treated as proof of compatibility.

For KernelSU Next CI, the default evidence source is `https://t.me/ksunext_ci`. The helper checks the newest channel posts and verifies the selected variant, workflow run and source commit before downloading a matching APK. When both Normal and Spoofed variants are present, the builder requires an explicit choice. Spoofed may be recommended for the selected workflow, but it is never silently chosen or substituted.

SUSFS kernel patch and userspace module versions are tracked separately. The kernel patch is selected through the maintained GKI release matrix, exact SUSFS implementation commit and manager-specific compatibility patch set. The userspace companion is resolved from its own release source and is packaged only for verified KernelSU/KernelSU Next support, never installed or flashed by the builder. A userspace ZIP does not make a kernel SUSFS-enabled.

The SUSFS feature selector reads the active manager's actual Kconfig. It displays the options that exist in that exact integration, upstream help text, dependency lines, defaults, hiding relevance and warning flags. `hide-core` is the recommended hiding-focused profile; `balanced`, `minimal`, `all-compatible` and `custom` are alternatives. A JSON `susfs.features` object can explicitly enable/disable individual `KSU_SUSFS_*` symbols; unsupported symbols are rejected. Options marked experimental/caution require `susfs.allow_experimental=true`. The builder writes a report and Kconfig fragment, applies only the selected feature set, runs `olddefconfig`, then verifies every selected and disabled symbol in the actual `.config`. If a requested feature is removed by dependencies or a disabled feature remains on, the compile is blocked and the mismatch report is retained.

## Android, Zygisk, KPM and module options

| Key | Choices / meaning |
|---|---|
| `android.framework` | `auto`, `gradle`, `cmake`, `ndk`, `maven` |
| `android.language` | `auto`, `kotlin`, `java`, `c`, `cpp`, `rust` |
| `android.min_sdk`, `android.target_sdk` | SDK level hints |
| `android.gradle_version`, `android.ndk_version` | Toolchain version hints |
| `zygisk_abis` | Array containing `arm64-v8a`, `armeabi-v7a`, `x86`, `x86_64` |
| `test_profile` | `auto`, `smoke`, `unit`, `integration`, `full` |
| `run_tests` | Request project tests; detected available project tests are run automatically |

Universal Builder detects the actual Gradle/NDK/CMake/KPM layout. ABI labels are checked against the ELF class and machine type of built native libraries. Tests and artifact checks are not disabled by a lower scan/build profile.

## Security Lab options

| Key | Meaning |
|---|---|
| `security.profile` | `auto`, `source`, `apk`, `web`, `local-lab` |
| `security.depth` | `quick`, `standard`, `deep`, `forensic` |
| `security.max_files` | 100 to 50,000 files |
| `security.max_file_mb` | 1 to 20 MiB per file |
| `security.secret_scan` | Secret-pattern checks |
| `security.dependency_scan` | Dependency manifest pinning heuristics |
| `security.android_manifest` | Android manifest and exported-component checks |
| `security.decompile` | JADX and Apktool inspection when available |
| `security.web_headers` | HTTP security-header and cookie review |
| `security.tls_check` | TLS handshake/certificate validation using the default trust store |
| `security.web_timeout_seconds` | 3 to 15 seconds through guided JSON |
| `security.include_evidence` | Include source evidence excerpts in findings |
| `security.network_policy` | `offline`, `low-impact-authorized`, `disabled` |

The depth preset supplies defaults: quick 5,000 files/2 MiB, standard 20,000/5 MiB, deep 50,000/10 MiB, forensic 50,000/20 MiB. Explicit max-file settings override these limits.

Web testing remains one low-impact HTTPS origin and requires explicit ownership/permission. There is no crawling, exploitation, fuzzing, brute force, authentication or state-changing request. TLS certificate verification is not bypassed. Dependency manifest review is a pinning heuristic, not a CVE database audit. Source review is static analysis, not a penetration test or security certification.

## Recovery and mandatory verification

Every supported execution path uses the recovery engine for source downloads, selected package/tool installations, compiler/build commands, scanner execution, the top-level Kernel Builder/Universal Builder controller and packaging stages where command-level recovery is safe.

It records stage, attempt count, failure classification, action, exit code and output tail. Known low-risk repairs include transient-network retries, Gradle dependency refresh, Gradle wrapper permission correction, memory-aware parallelism reduction, source-unpinned assembler fallback, source-auto LLVM-to-GCC fallback and disposable-cache cleanup after disk pressure.

After build stages Jarvis checks expected output types, archive CRCs, APK structure, native ELF class/ABI and checksums. Corrupt Jarvis-generated ZIP packages can be rebuilt from their generated staging files and rechecked.

Recovery is intentionally bounded. An unknown compiler, source-layout, ABI or compatibility error is preserved with a diagnosis instead of changing random settings. A repaired compile is still not proof that a phone boots or that a security finding is a complete penetration test.

## Options that are recognized but not yet applied

The normalized advanced-options report lists these as deferred, with a reason:

- Custom compiler archive URL/SHA installation.
- A separately supplied manager companion APK URL or arbitrary manager variant ID.
- Arbitrary SUSFS source repository/branch/method overrides; the maintained matrix remains authoritative.
- Blind dependency updates; existing lockfiles are preserved.
- Alternative artifact formats/names.
- Full reproducible-build guarantees across all toolchains.
- Destructive clean-build requests.

These fields are not silently ignored. Use the actual supported controls above when available, and inspect the `advanced-options.json` report for an `_unapplied_options` list.

## Current safety boundaries

- No source installer or maintainer shell script is executed just because it is in an archive. Custom kernel build scripts require explicit guided authorization.
- Existing provider source and manager integrations are preserved unless an explicit switch is authorized.
- No generated generic kernel is labelled device-ready.
- Build packaging never flashes, installs or writes to a physical device.
- Website tests require explicit scope authorization.
