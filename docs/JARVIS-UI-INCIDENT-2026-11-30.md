# Jarvis UI blank-screen incident

**Date:** 2026-11-30  
**Affected service:** `https://jarvis.biplopbeee.workers.dev/`  
**Affected Worker:** `jarvis`

## Symptom

The root HTML and CSS loaded, but Chromium showed only the dark page background. Both the sign-in panel (`#login`) and workspace (`#app`) remained hidden.

## Root cause

The browser-side startup script called `inferCloudBuilderTask()` from `updateCloudIntegrationHelpers()`, but the helper existed only in the Worker module scope. The browser's inline script is a separate JavaScript realm and cannot access Worker module functions.

Chromium reproduced:

```text
ReferenceError: inferCloudBuilderTask is not defined
    at updateCloudIntegrationHelpers
```

The exception occurred before `bootstrap()`, leaving both entry panels hidden. The unauthenticated `/api/me` 401 response was expected and was not the cause.

## Repair

Mirror the pure task/manager helper functions into the browser application script:
- `inferCloudBuilderTask`
- `normalizeCloudManager`
- `inferCloudManagerFromGoal`
- `cloudManagerIntegrationCapabilities`

This preserves the manager/SUSFS guidance and restores the initialization path. The sign-in panel also renders by default as a fail-safe, so a later startup exception cannot leave both the login and workspace hidden.

## Validation

- Live mobile Chromium render reproduced the blank screen before the patch.
- Isolated Chromium replay with the four browser helpers restored completed without JavaScript errors and displayed the sign-in panel.
- The branch includes a Node-based check for Worker-module syntax, embedded UI syntax, required browser helpers, and startup functions.
- A separate manual GitHub Actions workflow can smoke-test the live URL and save a screenshot.

## Deployment state

This branch is a prepared hotfix. The production Worker has **not** been redeployed as part of this repair. No kernel build, ROM upload, or device flash was started.
