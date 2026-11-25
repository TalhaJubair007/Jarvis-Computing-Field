# Jarvis interface composition · 1.19.0 Beta07

Jarvis is one product with two different interfaces. Android is a personal phone assistant, designed for one-handed use and quick actions. The web application is a cloud productivity workspace, designed for long sessions, specialist workflows and a wide screen. They share identity and capabilities, not a forced layout.

## Android Phone Assistant

### Navigation and screen frame
- Five persistent destinations: Home, Chat, Screen Lens, Phone Tools and Settings.
- Navigation stays in a bottom rail, outside the scrollable content area, with the main screen receiving the remaining height.
- The content shell respects system status/navigation bars and the keyboard inset. Chat's composer rises above the keyboard instead of becoming obscured.
- Header copy and connection state use a fixed hierarchy. Long assistant names and status messages truncate or wrap without colliding with icons.

### Home composition
- Greeting and supporting line are left-aligned with consistent spacing.
- The assistant headline and molecular orb sit side by side in a single card. Orb size responds to the available card width, protecting the headline from cramped columns.
- The state indicator inherits the actual assistant state (ready, listening, thinking, speaking or connection attention).
- Talk to Jarvis is the single primary action. Quick actions use equal-height two-column tiles with fixed icon boxes and aligned text baselines.
- Recent conversation and phone readiness are separate cards so history does not visually compete with controls.

### Phone Tools and settings
- Tools are searchable and divided into Device & Settings, Productivity & Personal, Communication, and Media & Discovery.
- Every tile uses a stable icon column, consistent inset, equal minimum height and predictable text wrapping.
- Settings are grouped by system assistant, voice/presence, screen/notifications and workspace connection.
- Status rows align icon boxes, labels and helper text. Toggles and row actions keep comfortable touch targets.
- Communication and personal-data changes remain review-first Android handoffs. The UI does not imply silent access or hidden permissions.

### Chat and Screen Lens
- Chat uses bounded message widths, clear speaker labels, readable line-height and a separate composer surface.
- The composer supports text, tap-to-talk and send actions. Keyboard insets are respected.
- Screen Lens presents the image/context before the privacy gate and action buttons. Images preserve aspect ratio and never compete with the heading.
- Empty states use the same card width, icon centerline and typography rhythm as populated states.

## Web Personal AI Workspace

### Desktop composition
- A persistent vertical section rail sits to the left of the content canvas, with the identity header spanning the top.
- The active workspace content starts on one shared left edge. Cards use a consistent gutter and min-width so dense tools do not collide.
- The welcome hero uses an editorial left copy column and a separate right visual column. The molecular avatar and orbit decorations stay within their own visual frame and never overlap the heading.
- Specialist sections use adaptive card grids with consistent spacing and equal alignment. Runtime and settings panels use clear primary/secondary column proportions.
- Conversation widths and paragraph line lengths remain readable instead of stretching across the entire desktop canvas.

### Tablet and mobile composition
- The persistent rail becomes a horizontally scrollable navigation row.
- The hero stacks copy first and visual second with a reduced orb and tighter orbit frame.
- Shortcut cards become a two-column grid on normal phones and one column on very narrow screens.
- Specialist grids collapse without clipping labels or forcing horizontal page scrolling.
- Header identity and connection controls wrap onto their own row when needed.

## Visual and content alignment rules
- One primary heading per screen. Eyebrow labels are metadata, not competing headings.
- Icons share a stable visual box and centerline. Text always begins at the same inset within a card family.
- Headings use balanced wrapping; body text uses natural paragraph widths and consistent line-height.
- Images retain their intended aspect ratio and have clear breathing room around adjacent text.
- Card padding, corner radius, column gaps, field labels and action rows follow a consistent scale within each app.
- Responsive breakpoints change composition deliberately instead of merely shrinking desktop elements.
- Reduced-motion preferences are respected on the web. Native animations remain subtle and decorative.

## Preview and release boundaries
- The web layout is stored in a versioned Cloudflare Worker preview (version 63); it is not deployed to production.
- Android Beta07 is built and tested in GitHub Actions. Physical POCO F7/HyperOS behavior still needs a device pass before a production APK is declared verified.
