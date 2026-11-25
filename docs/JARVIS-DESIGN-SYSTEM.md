# Jarvis shared design system · Beta06

The Android phone assistant and Jarvis web workspace are two surfaces of one product. They share the same palette, hierarchy, radius scale, status language and user-facing terms; each keeps navigation suited to its screen size.

## Shared visual tokens

| Token | Value | Use |
|---|---|---|
| Background | `#0B1220` | Main canvas |
| Panel | `#121E2D` | Cards, conversation surface |
| Raised panel | `#19283B` | Interactive rows, secondary surfaces |
| Border | `#293C53` | Quiet surface boundaries |
| Primary text | `#EAF1F9` | Headings and body copy |
| Muted text | `#9EB0C4` | Helper text and metadata |
| Primary blue | `#9DC1FF` | Actions, selected states, focus |
| Violet | `#B8A5FF` | Secondary highlight and identity glow |
| Mint | `#83D7B2` | Connected, ready and successful states |

The interface uses 12/16/24 px radius steps, clear heading/body/meta hierarchy, 8-point spacing increments, restrained glow, and visible focus indicators. Motion respects `prefers-reduced-motion` on the web. Android uses the same color tokens and a compact five-destination navigation row.

## Shared product vocabulary

- **Jarvis**: the assistant and product brand.
- **Personal AI Workspace**: the web application.
- **Phone Assistant**: the native Android companion.
- **Chat**: the conversation surface on both apps.
- **Screen Lens**: Android assist context and user-selected image/screenshot analysis.
- **Phone Tools**: Android's grouped, local-first command center.
- **Jarvis workspace**: the authenticated cloud endpoint shared by both clients.
- **Free-first routing**: model routing preference; it does not mean every external provider has unlimited free usage.

Navigation labels, status language, headings and helper text should use these terms consistently. Avoid alternate labels such as "cloud brain", "personal intelligence", or "linked" for the same concepts.

## Layout roles

The web workspace keeps a persistent, adaptive desktop sidebar, a compact horizontal mobile tab row, an editorial welcome panel, and consistent cards for its specialist areas. Android keeps a narrow header, five compact destinations, a prominent voice/orb hero, quick actions, grouped Phone Tools, Screen Lens and a dedicated settings/permissions surface.
