# Jarvis Root Manager Variants and Update Channels

Jarvis keeps three different concepts separate: manager application flavour, manager release channel, and kernel-side implementation/backend. A selector is exposed only when the upstream project actually publishes that choice.

| Manager | Update source / channel | Selectable choice | Recommended default | Notes |
|---|---|---|---|---|
| KernelSU-Next | Public Telegram CI channel (default `https://t.me/ksunext_ci`); official GitHub Actions fallback if the public preview cannot provide a complete pinned post | **Normal** / **Spoofed** | **Normal** | The selected post/run must resolve to a full 40-character upstream commit. Spoofed changes app/package identity; switching may require uninstalling the prior Spoofed manager. |
| SukiSU-Nova | Official rolling `manager-ci` GitHub release | **Release** | **Release** | The maintained `manager-ci` tag currently publishes an ARM64 release APK. It does not publish a Normal/Spoofed pair. |
| BakaSU | Latest successful official Build Manager workflow on `main` | **Release** / **Debug** | **Release** | Artifact names are matched case-insensitively. Debug is intended for testing. |
| APatch | Latest successful official Build Manager workflow on `main` | **Release** / **Debug** | **Release** | APatch is a boot-image/KPM manager path, not a `CONFIG_KSU` kernel driver. Do not request the classic KernelSU SUSFS patch profile for APatch. |
| FinaSU | Official FinaSU source and its Kconfig | **Tracepoint** / **SUSFS Inline** | **Tracepoint** | This is a compile-time syscall-hook backend, not an APK flavour. SUSFS Inline is accepted only when ARM64, built-in KernelSU and SUSFS all remain enabled after `olddefconfig`. |
| KernelSU, Magisk, KernelPatch and other managers | Their maintained stable/dev sources and explicit source/ref overrides | No generic variant invented | Maintainer-supported stable path | Jarvis only shows a variant when upstream evidence confirms one. |

## How Autopilot chooses

When a kernel update request asks for the latest manager build, Autopilot uses the verified CI channel for KernelSU-Next, SukiSU-Nova, BakaSU and APatch. It selects Normal for KernelSU-Next and Release for the other manager families. A user can override the channel, exact ref, source URL or variant in the advanced controls. The custom manager source/helper field also accepts a direct public HTTPS APK URL: choose the matching manager, then Jarvis validates the APK ZIP structure and `AndroidManifest.xml`, records its SHA-256, and packages it instead of the automatically discovered companion. This direct-file path is marked user-supplied because there is no maintainer-published digest to authenticate it; FinaSU's certificate-pinning requirement still refuses an unverified APK.

For KernelSU-Next, the Telegram channel is separate from the manager Git repository URL. The resolver parses the public channel, extracts the requested variant's release evidence and resolves a full immutable commit. If Telegram's public preview is unavailable or lacks an exact commit, the helper may use the official successful GitHub Actions build for that same variant. It never substitutes Spoofed for Normal, or vice versa.

For BakaSU/APatch, the helper selects a successful official workflow run and the exact named artifact. A failed or missing requested artifact stops the resolver instead of silently falling back to another variant. For SukiSU-Nova, only the official rolling `manager-ci` Release package is offered.

## Output and safeguards

- The exact upstream channel/release, commit, CI run and selected APK are recorded in the root-manager report.
- APK downloads are integrity-checked when upstream publishes a SHA-256 digest; CI archive APKs are structurally checked and their computed SHA-256 is recorded.
- APKs are packaged as build artifacts. Jarvis does not install them on a phone or flash a boot image.
- Manager kernel sources are synchronized against the selected source/compatibility path. SUSFS resolution remains a separate kernel feature/version decision.
- Existing provider changes are not overwritten merely to force a manager switch. Conflicting or unverified source layouts stop with a report.
