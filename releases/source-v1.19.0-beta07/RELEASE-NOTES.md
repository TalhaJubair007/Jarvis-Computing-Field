# Jarvis 1.19.0 Beta07

## Android Phone Assistant
- Keeps the Phone Tools command center, default-assistant integration, Screen Lens, voice, optional local wake phrase and encrypted workspace session.
- Moves primary navigation to a persistent bottom rail.
- Rebuilds Home around a responsive assistant hero with compact orb, clear state, primary Talk to Jarvis action and aligned two-column quick actions.
- Adds distinct icons to grouped Phone Tools, clearer status rows and consistent touch geometry.
- Makes the main content keyboard-aware so Chat's composer remains visible when typing.
- Fixes the hero headline newline as a valid Kotlin string and improves connection-error state presentation.

## Web Personal AI Workspace
- Cloudflare Worker preview version 63 adds a desktop vertical section rail, editorial text/avatar hero, aligned shortcut cards, responsive specialist grids and improved text widths.
- Tablet and phone use a separate horizontal navigation and compact stacked hero.
- The version is preview-only and does not replace production traffic.

## Release validation
- GitHub Actions restores a checksum-verified source snapshot, applies the final UI refinement, runs the static permission/source gate and Android unit tests, assembles the debug APK, verifies signature/package metadata and uploads the APK plus test reports.
- The POCO F7/HyperOS physical-device pass remains a separate final verification step.
