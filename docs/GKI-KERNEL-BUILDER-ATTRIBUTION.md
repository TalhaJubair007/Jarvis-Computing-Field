# GKI builder attribution and licensing

Jarvis Computing Field vendors the kernel-build workflows, reusable workflows, composite actions, compatibility patches, kernel configuration matrices, helper scripts, and documentation from:

- Upstream project: https://github.com/TalhaJubair007/GKI_KernelSU_SUSFS
- License: GNU GPL version 3 or later
- Inspected upstream branch: `main`, 2026-11-29

The imported source files retain their upstream notices and are subject to GPL-3.0-or-later. The full license text is stored at [GKI_KernelSU_SUSFS-LICENSE](../licenses/GKI_KernelSU_SUSFS-LICENSE). Upstream reference documentation is preserved in [docs/gki-upstream](gki-upstream/).

Kernel source trees, manager implementations, patch repositories, and other third-party dependencies fetched during builds retain their own licenses. Their license notices must be preserved in build distributions. Jarvis-specific orchestration, device intake, upload, inspection, and UI additions are additive and are not represented as upstream work.
