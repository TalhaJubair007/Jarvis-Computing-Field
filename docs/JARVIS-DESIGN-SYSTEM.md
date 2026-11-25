# Jarvis design systems 1.19.0 Beta07

Jarvis has two independent applications: a native Android phone assistant and a responsive web AI workspace. They share the Jarvis identity, product vocabulary and assistant-state language, **not a forced common layout**. Each app has its own visual system and its own theme/design controls.

## Android phone assistant

The native Kotlin/Compose app uses a compact, voice-first hierarchy with a persistent five-destination bottom navigation, a prominent living assistant orb, quick actions, grouped Phone Tools, Screen Lens and a dedicated settings/permissions surface.

- **Color themes:** Midnight, Aurora, Paper and AMOLED.
- **Screen designs:** Balanced, Compact and Cinematic.
- Theme and design are selected independently and persisted in Android preferences.
- The Android screen presets adjust phone-specific spacing, card treatment, navigation height and assistant-orb scale. They do not change the web workspace.

## Web AI workspace

The Cloudflare Worker/PWA keeps the wide-screen workspace/navigation model suited to long conversations and specialist workspaces, and collapses to its own mobile navigation on small screens.

- **Color themes:** Midnight, Aurora and Paper.
- **Workspace designs:** Command rail, Focus canvas and Studio wide.
- Theme and layout are independent controls. Their choices are stored in this browser under the Jarvis web appearance preference; they do not alter Android.
- The existing specialist tools, conversation history, identity and workspace data remain separate from these appearance preferences.

## What “alignment” means

Alignment is the quality of composition *inside each app*, not making Android and web look alike. Every surface should keep:
- consistent spacing and card padding within its own grid;
- text baselines, labels, icons and controls aligned to shared local component geometry;
- enough space between artwork, images, headings and supporting copy;
- a clear heading/body/helper-text hierarchy with readable line lengths;
- responsive behavior without clipped labels, overlapping controls or horizontal overflow;
- adequate touch targets, focus indication and reduced-motion support.

A future theme change should only replace the palette. A screen-design change should only select that app's layout tokens and composition. Neither should require rebuilding the other application.
