# Jarvis phone command center

This document describes the native Android capabilities in Jarvis 1.18.0 Beta05. Local commands are parsed on-device before a prompt is sent to the cloud. Unknown or ambiguous language remains a cloud-assistant request.

## Voice and assistant surfaces

- Android ROLE_ASSISTANT request and VoiceInteractionService / VoiceInteractionSessionService integration.
- System assistant invocation and tap-to-talk.
- Continuous speech recognition and spoken replies, with on-device recognition preferred where Android exposes it.
- Optional, visible-notification local software wake listener. It is opt-in, battery intensive compared with a DSP hotword, and can be stopped from the notification or Settings.
- Screen Lens using Android assist context and user-selected images. Context is temporary and explicit inclusion is required before upload.

## Local tool families

### Device and settings

Flashlight, media volume, battery percentage, internal storage capacity, active network transport, device/Android version, date and time, notification summary, Jarvis app settings, assistant/voice-input settings, and system panels for Wi-Fi, Bluetooth, location, display, sound, battery saver, applications, notifications, privacy, accessibility, storage, date/time, security, input methods, NFC, airplane mode, mobile-data usage and Do Not Disturb.

### Apps and content

Open installed apps by launcher label; camera, photo picker, Android file picker, clock/alarms, phone dialer, messaging app, email app, music app, maps, calculator, browser, calendar and contacts.

### Productivity

Set alarms and timers; open a prefilled calendar event editor; create a contact draft; send note text to a notes app when one supports Android's create-note intent.

### Communication and sharing

Prepare a dialer number, SMS/MMS draft, email draft or Android share sheet. The user reviews the recipient/content and confirms the final send or call in the system app.

### Media and discovery

Play, pause, toggle play/pause, next and previous track requests through Android's active media-key route; web search and Maps/geo search.

## Example commands

```text
Hey Jarvis
Open settings
Turn on flashlight
Open location settings
Open NFC settings
Battery status
Storage status
Network status
What phone is this
Open camera
Open photos
Browse files
Open clock
Open calculator
Open calendar
Create event CSE lab review
Remind me to submit the assignment
Create contact Ada Lovelace
Create note Buy milk
Open phone
Call +8801712345678
Text 01712345678 Hello
Compose email
Compose email to ada@example.com subject Hello body Let's meet
Share text: Hello from Jarvis
Pause music
Next track
Search the web for Android documentation
Find nearby cafes
Set alarm for 7:30 pm
Timer for 5 minutes
Read notifications
Stop listening
```

Use `create event <title>` or `remind me to <task>` for a quick title-only calendar draft. Pick the date, time, location and reminder in the calendar app before saving.

## Privacy and platform boundaries

- Jarvis does not request broad contacts, calendar, SMS, call-log, precise-location or all-files permissions for these tools. Calendar/contact creation uses Android editor intents, and file/photo selection uses Android pickers.
- Calls, SMS, email and sharing are review-first handoffs. Jarvis does not silently place calls or send messages.
- Wi-Fi, Bluetooth, NFC, airplane mode, location, DND and other protected system toggles are not silently changed. Jarvis opens the corresponding system panel.
- Notification access is optional and user-enabled. The app's bounded in-memory notification buffer is not automatically uploaded.
- Flashlight control needs the Camera permission because Android's camera service owns the torch API; the camera stream is not used for image capture by the torch command.
- App launching depends on Android package visibility and installed app labels. Device manufacturers may hide or rename system settings panels.
- Android secure windows and apps can deny assist text or screenshots. Google's proprietary Circle to Search SystemUI is not replaceable by a third-party app; Screen Lens is Jarvis's independent alternative.
- Software wake listening is not a low-power DSP hotword. Android/OEM background restrictions and offline speech-language support vary by device.

## Not claimed complete in Beta05

Always-on DSP enrollment, full contacts/calendar database sync, direct notification replies, background proactive routines, unrestricted cross-app UI automation, full offline LLM inference, and parity with privileged Google SystemUI features are not shipped by this release. They require hardware/vendor support, additional user-granted permissions or separate integrations and must be implemented and tested as their own subsystems.
