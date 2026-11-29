# Jarvis SUSFS configuration and compatibility guide

Jarvis exposes the SUSFS feature set as selectable build-time kernel configuration. It does not silently enable old or removed options. The build reads the selected SUSFS GKI branch and validates the generated kernel configuration after `olddefconfig`/Kleaf resolves dependencies.

## Version selection

| Mode | Behaviour | Recommendation |
|---|---|---|
| `latest-compatible` (Jarvis default) | Resolves the newest dated maintained GKI release-matrix row for the detected Android/GKI branch and root-manager family. It checks the exact immutable GitLab commit, version header, kernel patch and manager compatibility before touching the provider tree. | Recommended. It currently resolves the supported GKI rows to v2.4.0. |
| `verified` (dedicated GKI workflow) | Uses the audited per-kernel/per-flavor commit pins maintained by the imported GKI builder. The currently verified GKI baseline is SUSFS v2.4.0. | Reproducible stable builds |
| Exact version | Enter a version such as `2.4.0`. The resolver only accepts it if the maintained matrix exposes that exact version for the selected branch and manager. | Reproducibility / compatibility testing |

The upstream GKI release matrix inspected on 2026-11-29 reports v2.4.0 commits for its supported GKI families. Jarvis does not claim that SUSFS v2.5.x is an official, compatible GKI patch set unless the selected branch actually exposes it and the patch/config checks pass. A fork/tag's version label alone is not proof of ABI or patch compatibility. The resolver does not silently downgrade to a different version when a requested version fails.

## SUSFS feature switches

These are the current v2.x GKI config switches surfaced by the upstream GKI workflow. Older v1.x options such as `AUTO_ADD_SUS_BIND_MOUNT`, `AUTO_ADD_TRY_UMOUNT_FOR_BIND_MOUNT`, `SUS_OVERLAYFS`, and historical `SUS_MAPS` are not silently carried forward: they may be removed, renamed, or unavailable in the selected v2.x Kconfig. Jarvis first checks what the selected patch set actually defines.

| Feature | Kconfig | What it does | Trade-off / when to disable |
|---|---|---|---|
| Core SUSFS | `CONFIG_KSU_SUSFS` | Enables the SUSFS kernel integration. Required by every SUSFS feature below. | Requires a compatible KernelSU-family integration; cannot be enabled as an independent ordinary kernel patch. |
| Suspicious paths | `CONFIG_KSU_SUSFS_SUS_PATH` | Enables path-hiding rules configured by the matching userspace SUSFS module/tool. | Useful baseline. Requires correct runtime rules; build-time enablement alone does not populate paths. |
| Suspicious mounts | `CONFIG_KSU_SUSFS_SUS_MOUNT` | Enables mount-hiding behaviour and related SUSFS mount handling. | Useful baseline. Incorrect runtime mount rules can cause incomplete hiding or confusing mount diagnostics. |
| Suspicious kstat | `CONFIG_KSU_SUSFS_SUS_KSTAT` | Enables spoofing of selected file/directory stat metadata. | Needs corresponding runtime configuration; stat inconsistencies can confuse diagnostics and filesystem tools. |
| Uname spoofing | `CONFIG_KSU_SUSFS_SPOOF_UNAME` | Enables userspace-configured kernel identity reporting through uname-related handling. | Can make reported kernel identity differ from the actual kernel. Keep off unless you have a deliberate, internally consistent target identity. |
| SUSFS logging | `CONFIG_KSU_SUSFS_ENABLE_LOG` | Enables SUSFS kernel logging for troubleshooting. | Adds diagnostic noise and may expose operational details in logs. Enable while diagnosing; disable for a quieter production build. |
| Hide SUSFS/KSU symbols | `CONFIG_KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS` | Hides relevant KernelSU/SUSFS symbols from `/proc/kallsyms`. | Can make kernel debugging, symbol-based tooling, and support diagnosis harder. |
| Spoof cmdline / bootconfig | `CONFIG_KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG` | Enables spoofing of `/proc/cmdline` on non-GKI paths or `/proc/bootconfig` on GKI. | Only enable when you have a correct stock-compatible source configuration. Incorrect spoof data creates inconsistencies and can break diagnostics. |
| SUS map | `CONFIG_KSU_SUSFS_SUS_MAP` | Enables hiding selected mapped real-file information from proc map interfaces such as maps/smaps/map_files. | Applies to supported Zygote-spawned user-app contexts. Does not hide anonymous memory, inline hooks, PLT hooks, or guarantee evasion of strong injection detection. |
| Open redirect | `CONFIG_KSU_SUSFS_OPEN_REDIRECT` | Enables redirecting a requested path to a configured alternate path. | Experimental. Upstream documents UID/context limits and notes that processes with access to both paths may detect it. Keep off unless a specific supported use case requires it. |

## Profiles

### Recommended (default)
- Enable: SUS_PATH, SUS_MOUNT, SUS_KSTAT, HIDE_KSU_SUSFS_SYMBOLS, SUS_MAP.
- Disable: SPOOF_UNAME, ENABLE_LOG, SPOOF_CMDLINE_OR_BOOTCONFIG, OPEN_REDIRECT.
- Rationale: enables the core path/mount/stat and map/symbol functionality while avoiding identity overrides, persistent diagnostic logging, and the experimental redirect feature unless explicitly needed.

### All
Enables every one of the nine current v2.x Kconfig options, including uname spoofing, command-line/bootconfig spoofing, logging and open redirect. This is the broadest profile, not a promise that every runtime capability is automatically configured.

### Core
Enables SUS_PATH, SUS_MOUNT, and SUS_KSTAT only. Use this to reduce the selected kernel feature surface while retaining the core path/mount/stat mechanisms.

### Custom
Accepts a comma-separated list of the exact feature keys:
`SUS_PATH,SUS_MOUNT,SUS_KSTAT,SPOOF_UNAME,ENABLE_LOG,HIDE_KSU_SUSFS_SYMBOLS,SPOOF_CMDLINE_OR_BOOTCONFIG,SUS_MAP,OPEN_REDIRECT`.

Unknown names are rejected. Options absent from the list are explicitly set to `n`, not left to whatever happened to be in the stock defconfig.

## Userspace companion version and packaging

The SUSFS kernel patch version and the userspace module release are separate version tracks. Jarvis resolves the kernel patch against the selected GKI branch and manager; the userspace control module is independently resolved from the maintained `sidex15/susfs4ksu-module` stable releases. The default is `latest`, and an exact userspace release can be entered separately. The current integration packages this companion only for KernelSU and KernelSU-Next, where the pairing is validated; other manager families receive an explicit skip report instead of a guessed module. The ZIP is inspected and packaged, never installed or flashed by the builder.

## Existing modified kernel source: upgrade and reuse

The live Jarvis builder includes a **Saved Kernel Sources** library. A previously modified source archive can be selected again for later SUSFS or manager updates; the original archive is retained in the private `jarvis-files` bucket until explicitly deleted. New archives are uploaded in resumable 10 MiB chunks, individually verified by SHA-256, and recorded in D1. A dropped connection can resume by selecting the same file again in the same browser. Completed archives can be reused without another upload.

- Accepted source archives: ZIP, TAR, TAR.GZ, TGZ, TAR.XZ and TAR.BZ2.
- Maximum source archive size: 700 MiB per upload, subject to the 950 MiB Jarvis private-storage soft quota.
- Operation choices: **Upgrade existing modified source**, **Continue custom source**, or **Inspect only**.
- A short-lived signed download link streams the archive to the GitHub runner. The saved private object remains unchanged; every build works on a fresh extracted copy.
- Each 10 MiB part is stored as a separate private object to fit the configured Supabase Free object-size limit. The saved checksum is a SHA-256 chunk-manifest digest; each chunk also has its own verified SHA-256 value. The runner separately records the downloaded source archive digest in its source metadata.
- The builder can only patch a kernel source tree. An already compiled `Image`, `Image.gz`, `Image.lz4`, `boot.img` or `init_boot.img` is not a source tree. The boot images are optional reference inputs; they do not replace source.
- When upgrading an older classic SUSFS integration, Jarvis resolves the exact previous version/branch patch and checks that its managed SUSFS files still match that upstream version before reversing and replacing them. Any locally modified SUSFS-managed file or unknown patch state blocks the upgrade rather than overwriting it. A copy of the replaced managed SUSFS files is included in the preparation report.

Saved archives can be deleted from the source library when no longer needed. Deletion removes their private storage parts and the corresponding D1 records.

## boot.img and init_boot.img references

The Jarvis form accepts either a public URL or a manual private upload for each image. Uploads are limited to 45 MiB per image, must have the Android `ANDROID!` boot-image header, and are recorded with a SHA-256 report. The builder passes a short-lived private link to the runner. These images are device-reference evidence only: they do not contain the full kernel build tree and cannot replace the matching device kernel source repository/archive. The builder does not flash either image.

## Root implementation compatibility

| Root flavor | SUSFS handling |
|---|---|
| KernelSU-Next | Uses the SUSFS-integrated Next branch and the additional compatibility commits used by the GKI builder. |
| KernelSU | Applies the SUSFS-for-KernelSU integration patch to the selected official KernelSU source. |
| BakaSU | Uses BakaSU's integrated SUSFS plus its compatibility layer. |
| SukiSU-Ultra | Uses its integrated SUSFS-capable source; the builder checks that the selected branch actually provides the required kernel-side integration. |
| FinaSU | Requires SUSFS; its integration and manager-signature compatibility steps are mandatory. |
| KowSU | SUSFS is unsupported by the imported builder combination. Jarvis rejects this pairing instead of producing a misleading build. |
| No Root | A standalone SUSFS/KSU integration is not applicable. Jarvis disables the SUSFS request and explains why. |

The manager APK must match the selected root flavor and kernel integration. The builder resolves manager artifacts against the same source commit where upstream CI provides them, otherwise it reports the mismatch rather than pairing arbitrary managers.

## Validation and output

Every SUSFS build should record:
- Requested version mode/profile and each selected feature.
- SUSFS branch, detected version, immutable commit SHA, and source URL.
- Root flavor, manager artifact/source commit, Android/GKI family, kernel sublevel and patch level.
- Patch application results, compatibility fixes, and all rejected hunks.
- Final resolved `.config` values for every selected SUSFS Kconfig option (`susfs-config-validation.json`).
- Userspace companion release tag, asset SHA-256, module metadata and explicit compatibility/skip status (`susfs-userspace-report.json`).
- boot.img/init_boot.img SHA-256 reference reports when either image is supplied.
- Build artifact SHA-256 and a clear distinction between compile success, device compatibility validation, and flashability.

A missing Kconfig symbol, failed patch, unsupported root pairing, or dependency that silently turns a requested option off is a build error or explicit warning in the report. It must never be presented as a successful fully featured SUSFS build.
