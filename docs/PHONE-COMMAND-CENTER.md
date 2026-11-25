# Jarvis Phone Assistant 1.19.0 Beta07

Jarvis is a native Kotlin/Jetpack Compose Android assistant. The phone experience is optimized for one-handed use and voice-first invocation; it is deliberately not a copy of the web workspace.

## Launch and invocation

- Android `ROLE_ASSISTANT` integration with `VoiceInteractionService` and `VoiceInteractionSessionService`. Once selected as the default assistant, Jarvis can be opened through Android's supported assistant gesture or hardware-button entry point, subject to the device manufacturer's configuration.
- Home-screen launcher entry and a dedicated Quick Settings tile. Add **Jarvis** from the Quick Settings tile editor; tapping it unlocks the device when necessary, opens Jarvis and starts a voice session.
- Tap-to-talk from the main interface and optional software wake phrases: **Hey Jarvis**, **Okay Jarvis**, **Hello Jarvis**, or **Jarvis**.
- The wake phrase is explicitly opt-in, uses Android's on-device speech recognizer where available, and runs as a visible microphone foreground service. It is not a hardware DSP hotword and can consume more battery than a system-integrated hotword.

## Living voice experience

- Streaming speech recognition with partial transcription and on-device recognition preferred when supported; Android's configured recognizer is used as a fallback.
- Spoken responses through Android Text-to-Speech, with a continuous speak/listen conversation mode and an explicit stop/interrupt path.
- A reactive molecular assistant orb and live states for idle/ready, listening, thinking, speaking and acting. The screen acknowledges invocation and reports work instead of leaving the user with an unexplained spinner.
- The orb responds to the current state; motion respects Android's normal power and accessibility behavior.
- The assistant role, microphone permission, speech-recognizer availability and offline language data are checked before the app promises voice capability.

## Screen Lens and notifications

- Screen Lens reads Android-provided assist text and screenshot context when the foreground app allows it. A user-selected image or file can also be supplied through Android's system picker.
- Password/autofill-sensitive text nodes are filtered before temporary screen context is stored. Screen context is short-lived and is only included in a cloud request when the user turns on **Include screen context**.
- Optional Notification Listener access collects a bounded, in-memory summary for user-requested notification reading. Notifications are not silently uploaded, and the buffer is not a persistent notification archive.
- Secure windows and some apps can block assist text or screenshots. This is an Android/app privacy boundary, not a Jarvis rendering bug.

## Local Phone Tools

Commands are classified on-device before a prompt is sent to the cloud. The local parser has explicit regression tests for supported actions; unknown or ambiguous language remains a normal assistant request.

### Device and system surfaces
- Flashlight/torch, media volume up/down, battery status, storage capacity, network transport, device/build information, date and time.
- Open Android settings panels for Wi-Fi, Bluetooth, location, display, sound, battery, app details, notifications, privacy, accessibility, storage, date/time, security, input methods, NFC, airplane mode, data usage and Do Not Disturb.
- Open Jarvis's default-assistant, notification-access and voice-input settings.

### Apps and content
- Launch installed apps using their visible launcher labels.
- Open camera, photos, file picker, clock, phone dialer, SMS/MMS app, email app, music app, Maps, calculator, browser, calendar and contacts.
- Search the web and open Maps/geo searches, including nearby-place searches when the user supplies or grants the necessary location context.

### Productivity and communication
- Set alarms and timers through Android's clock handoff.
- Create calendar event and contact drafts through Android's editor intents.
- Prepare notes using a supported note-app handoff.
- Prepare dialer numbers, SMS/MMS, email and share-sheet content. The user reviews the recipient and content in the target app before making the call or sending anything.

### Media
- Play/pause, next and previous track requests through Android's active media-key route.

## Appearance and composition

Android appearance is independent from the web workspace.

- **Themes:** Midnight, Aurora, Paper and true-black AMOLED.
- **Screen designs:** Balanced, Compact and Cinematic.
- Theme and layout are separate selectors and persist locally in Android preferences. Changing one does not change the other, and neither changes the web app.
- The internal alignment rules apply to the phone UI itself: readable text hierarchy, consistent baselines, measured spacing, image/orb breathing room, touch-target sizing and adaptive layout for narrow screens.

## Privacy and Android limits

- Jarvis does not request broad contacts, calendar, SMS, call-log, precise-location or all-files permissions for these tools. Calendar/contact creation uses Android editor intents; files and photos use Android pickers.
- Calls, SMS, email and sharing are review-first handoffs. Jarvis does not silently place calls or send messages.
- Protected Wi-Fi, Bluetooth, NFC, airplane-mode, location and Do Not Disturb controls are not silently changed. Jarvis opens their system panels for the user to confirm.
- Notification access and microphone access are optional user-granted permissions. The wake listener displays Android's foreground microphone notification and can be stopped.
- Torch use needs Camera permission because Android's camera service owns that API; the torch command does not capture camera images.
- App discovery and settings-panel availability depend on Android package visibility and OEM implementation. Some manufacturers hide, rename or replace system panels.
- A normal third-party app cannot replace Google's privileged SystemUI/Circle to Search, acquire hidden always-on DSP hotword access, read every app's private data, or perform unrestricted background UI automation. Those capabilities require privileged system/OEM integration or additional explicit access and cannot honestly be claimed for this build.
- Local commands can work without a cloud round trip, but generative chat, web search and cloud-backed memory require the configured Worker connection. The Android client is not an entirely offline LLM.

## Verification status

Beta07's release workflow validates source/permission rules, runs the Android unit tests, assembles the debug APK, verifies APK signing and checks the package/version metadata. The feature set still needs on-device validation on the target phone for OEM assistant gestures, Quick Settings tile appearance, speech language-pack availability, wake-listener reliability and battery behavior.
