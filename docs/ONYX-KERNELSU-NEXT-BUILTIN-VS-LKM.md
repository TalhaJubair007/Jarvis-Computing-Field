# Onyx KernelSU-Next: built-in GKI and LKM upgrade tracks

## Keep the two flavours separate

Jarvis maintains two valid GKI deployment flavours for POCO F7 (Onyx / SM8735 / ARM64, Android 15, Linux 6.6):

| Flavour | Kernel image contains | How updates work |
|---|---|---|
| Built-in GKI | KernelSU-Next and SUSFS are compiled into the kernel | Changes to KSU kernel code or kernel-side SUSFS require rebuilding the kernel. The manager APK and userspace companion can be updated separately. |
| GKI + LKM | A plain compatible GKI kernel; KSU and SUSFS are loaded as modules | KSU's LKM bootstrap is installed/patched into `init_boot`; the spoofed manager APK updates as an ordinary app; SUSFS Guard is installed/updated as a separate KernelSU module ZIP. |

**Do not mix the flavours.** Build #142 is the built-in flavour: KSU-Next and SUSFS v2.4.0 are already integrated into its `Image`. Do not add the separate SUSFS LKM to that kernel. The standalone module checks for an existing built-in SUSFS interface and will skip loading, but this is not a conversion path from built-in KSU to KSU LKM.

## Modular upgrade lifecycle

For a clean Android 15 / GKI 6.6 LKM baseline:

1. Install the matching KernelSU-Next spoofed manager APK.
2. Use KernelSU-Next's boot-patch process to add its LKM bootstrap to the correct `init_boot` image/partition. This is the part that changes when the KSU LKM itself is upgraded.
3. Reboot and verify that KernelSU reports LKM mode.
4. Install the SUSFS Guard v2.4.0 KSU module ZIP from KernelSU Manager and reboot. SUSFS module upgrades do not require repatching `init_boot`.
5. Update the spoofed manager APK independently when a newer matching CI build is selected.

The manager APK, KSU LKM bootstrap, and SUSFS Guard module are separate deliverables. Updating only the APK does not update the KSU LKM; updating SUSFS Guard does not update the KSU LKM.

## Current Onyx companion package

The currently assembled companion pack is named:

`Onyx-POCO-F7-KSU-Next-LKM-Android15-6.6-SUSFS-v2.4.0.zip`

It includes:
- KernelSU-Next spoofed manager APK from successful upstream Build Manager CI run #2354
- ARM64 Android `ksud` and `ksuinit` from the same upstream CI build
- `android15-6.6_kernelsu.ko`
- SUSFS Guard v2.4.0 KSU module ZIP and its Android 15 / 6.6 module
- source/build provenance and SHA-256 checksums

This is a companion/update pack, **not** a kernel Image, patched `init_boot.img`, or a signed flashable image.

## Compatibility and safety gates

- The target Onyx kernel identified for this work is `6.6.162-ZeroKernel-ge79650549a6e`.
- The supplied modules target KMI `android15-6.6`, but their build-time vermagic is `6.6.127-4k-g46a034eca005-dirty`. KMI-family match does not prove exact device-kernel ABI compatibility. A device-side module-load and boot test is required before declaring the LKM flavour production-ready.
- The inspected stock ZeroOne `init_boot.img` has an AVB footer. Jarvis must not fabricate an AVB-signed patched image. Back up the active-slot image and verify vbmeta/AVB policy before flashing a patched `init_boot`.
- The current standalone SUSFS release/build source is v2.4.0. Jarvis must not label this as SUSFS 2.5.x. If a later compatible version appears in the Android 15 / 6.6 integration matrix, discovery must verify its source commit, KMI asset and module package before selecting it.
- The official KernelSU-Next CI daemon used in the companion pack contains its own embedded SUSFS LKM asset. Its optional SUSFS auto-load should not be enabled when the separately packaged v2.4.0 module is the chosen SUSFS source; install/update the standalone module ZIP instead.

## Jarvis build status

The universal builder's default path remains the built-in integration path. A fully automated, separately selected LKM kernel-production mode and exact Onyx device boot test are still outstanding; this document records the intended split and the verified companion deliverables, not a claim that those remaining tasks are complete.
