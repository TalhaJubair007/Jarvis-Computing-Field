# Jarvis Free Remote Builder Kit 1.0.0

A hardware-light add-on for the existing Jarvis 1.14.0 Cloudflare Worker.

- Telegram updates arrive at a Cloudflare Worker webhook. No always-on PC, VPS, WSL, Python daemon or local agent is required.
- General/specialist chat is forwarded to the existing Jarvis Worker `/api/bot/chat` endpoint.
- Kernel, Zygisk NDK and APatch KPM jobs are dispatched to GitHub Actions public runners.
- A full AOSP workflow is included only for a trusted, separately provisioned self-hosted Linux x86-64 runner that meets Google's current 64 GB RAM / 400 GB free-disk baseline. It is disabled in the bot by default.

## Important limits

GitHub's free standard public-repository Linux runner is currently 4 vCPU, 16 GB RAM and 14 GB SSD, with unlimited standard-runner usage for public repositories and a 6-hour maximum job duration. It is suitable for many small/medium kernel builds, Zygisk libraries and KPMs, but disk, toolchain and source-specific build requirements may still make a particular kernel fail.

It is not an AOSP build machine. Google documents 64 GB RAM and 400 GB free disk for current AOSP builds. Do not try to work around that by running full AOSP on a 12 GB i3.

Because the builder repository is public, workflow files, logs and artifacts may be visible to people who can read the repository. Use public source trees only. Never put API keys, Telegram tokens, private vendor blobs or private code in this repository or its build logs.

## Simplified build entry points

The preferred interface is natural language in the private Telegram chat:

```text
/build <describe the project; paste a source or download link if you have one>
/securitylab <describe what you want audited or tested>
/status
/job <run-id>
```

Jarvis selects the specialist builder, accepts public Git or direct archive/share links, uses the repository default when no branch is supplied, discovers kernel defconfigs and ROM lunch targets when possible, and returns build artifacts and reports. You no longer need to manually enter an ARM64 target or commit hash for ordinary builds.

A no-source project can be generated for Android apps, script modules, Zygisk and KPM. A generic ARM64 Linux kernel and generic AOSP can start from their official upstream foundations. A device-ready kernel/ROM still needs device-specific kernel/device/vendor sources; a generated prompt cannot replace those hardware foundations.

Security Lab profiles include source review, APK structure/signing review, a low-impact authorized web baseline and generated local scanner-training fixtures. Web mode requires an explicit ownership/permission statement and does not perform exploitation, fuzzing or crawling.

See [the complete build and Security Lab guide](docs/JARVIS-BUILD-AND-SECURITY-LABS.md) for supported sources, from-zero behaviour, target discovery, artifact outputs and limitations.

The dedicated AOSP runner is disabled until a trusted self-hosted Linux x86-64 runner with at least 64 GiB RAM and 400 GiB free disk is configured.

## Quick start

Follow `SETUP-GUIDE.md` for the initial Cloudflare, GitHub and Telegram connection. After that one-time setup, use the natural-language commands above. You do not need to open GitHub's mobile workflow editor for ordinary builds.

## Core builder files

- `cloudflare-gateway/worker.js`: private Telegram gateway, natural-language build router and Security Lab router.
- `.github/workflows/jarvis-universal-builder.yml`: unified Android, kernel, Zygisk, KPM, module ZIP and AOSP front door.
- `.github/workflows/jarvis-security-lab.yml`: source, APK, web-baseline and local-lab security reports.
- `scripts/fetch_source.py`: multi-source intake for Git repositories and public downloadable source archives.
- `scripts/universal_build.py`: source detection, specialist compilation, packaging and static review.
- `scripts/scaffold_from_zero.py` and `scripts/write_generated_files.py`: safe from-zero project scaffolding and generated-source materialization.
- `scripts/security_lab.py` and `scripts/create_security_fixture.py`: source/APK/web checks and local Security Lab fixtures.
- `scripts/discover_aosp_lunch.py`: device-aware AOSP lunch target discovery.
- `.github/workflows/builder-validation.yml` and `tests.mjs`: automated syntax, fixture and gateway regression validation.

Legacy specialist workflows remain in the repository for direct maintenance and fallback use.

## Offline validation

```bash
node --check cloudflare-gateway/worker.js
node --test tests.mjs
```

The tests do not deploy to Cloudflare, access Telegram, trigger GitHub Actions, or prove that a specific device kernel's source-specific build procedure is correct.
