#!/usr/bin/env python3
"""Release gate for Jarvis Android Beta11 independent-agent Work experience."""
import sys
from pathlib import Path

project = Path(sys.argv[1]).resolve()
main = project / "app/src/main"
gradle = (project / "app/build.gradle.kts").read_text(encoding="utf-8")
app = (main / "java/ai/jarvis/mobile/assistant/JarvisApp.kt").read_text(encoding="utf-8")
api = (main / "java/ai/jarvis/mobile/assistant/core/JarvisApi.kt").read_text(encoding="utf-8")
parser = (main / "java/ai/jarvis/mobile/assistant/core/LocalCommandParser.kt").read_text(encoding="utf-8")

if "versionCode = 11" not in gradle or 'versionName = "1.23.0-beta11"' not in gradle:
    raise SystemExit("Wrong Android release identity; expected 1.23.0-beta11")

required_app = (
    "AgentActivityScreen",
    "refreshAgentActivity",
    "watchAgentJob",
    'api.fetchAgentJob("android", jobId)',
    'client = "android"',
    "StopAllActions",
    "stopAllPhoneActions",
)
for item in required_app:
    if item not in app:
        raise SystemExit(f"Missing Beta11 Android app capability: {item}")

required_api = (
    "data class AgentJob",
    "data class AgentActivityLine",
    "fun fetchAgentActivity()",
    "fun fetchAgentJob(client: String, jobId: String)",
    "/api/agent/activity",
    "/api/agent/jobs?agentId=$client&jobId=$jobId",
    'put("client", client)',
    "jobId = jobId, queued = true",
)
for item in required_api:
    if item not in api:
        raise SystemExit(f"Missing Android agent API integration: {item}")

if "StopAllActions" not in parser or "stop all active actions" not in parser.lower():
    raise SystemExit("Stop All Actions natural-language command is missing")
if "The independent Android Agent has picked up this task." not in api:
    raise SystemExit("Queued Android agent response is missing")
if "Web Agent" not in app or "Android Agent" not in app:
    raise SystemExit("Cross-client activity labels are missing")

print("Beta11 Android identity, independent queue polling, shared activity and Stop All Actions checks passed.")
