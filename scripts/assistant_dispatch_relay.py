#!/usr/bin/env python3
"""Validated, one-shot GitHub Actions workflow_dispatch relay."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import unittest
import uuid
from unittest.mock import patch
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

REPO_ROOT = Path(__file__).resolve().parents[1]
REQUEST_PREFIX = ".github/dispatch-requests/"
REQUEST_RE = re.compile(r"^\.github/dispatch-requests/request-([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.json$")
MAX_REQUEST_BYTES = 65_535
MAX_INPUT_PROPERTIES = 25
MAX_STRING_LENGTH = 60_000
DEFAULT_BRANCH = "main"
ALLOWED_REQUEST_ACTORS = {"TalhaJubair007"}

# Explicitly allowlisted entry points. Reusable workflow_call-only files are not
# dispatchable through this bridge. The workflow YAML remains the source of truth
# for input names, types, required flags, defaults, and choice values.
ALLOWED_WORKFLOWS = {
    "jarvis-universal-builder.yml",
    "jarvis-android-build.yml",
    "kernel-build.yml",
    "kpm-build.yml",
    "main.yml",
    "builder-validation.yml",
    "validate.yml",
    "jarvis-native-android.yml",
}

SENSITIVE_INPUT_NAME = re.compile(
    r"(?i)(token|secret|password|passwd|api[_-]?key|private[_-]?key|authorization|cookie|credential)"
)
SECRET_VALUE_PATTERNS = [
    re.compile(r"(?i)\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"(?i)\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"(?i)\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bAKIA[A-Z0-9]{16}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{20,}"),
    re.compile(r"-----BEGIN (?:OPENSSH |RSA |EC )?PRIVATE KEY-----"),
]
SENSITIVE_QUERY_KEY = re.compile(
    r"(?i)(token|secret|password|passwd|api[_-]?key|signature|sig|auth|credential|x-amz-)"
)


class RelayError(RuntimeError):
    pass


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise RelayError(f"Duplicate JSON property: {key}")
        result[key] = value
    return result


def _read_json_bytes(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_REQUEST_BYTES:
        raise RelayError(f"Request exceeds the {MAX_REQUEST_BYTES}-byte limit")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_reject_duplicate_keys)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RelayError(f"Request is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise RelayError("Request root must be a JSON object")
    return value


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        import yaml  # type: ignore
    except ImportError as exc:
        raise RelayError("PyYAML is required by the relay; install it with: python -m pip install pyyaml") from exc
    try:
        parsed = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    except Exception as exc:
        raise RelayError(f"Cannot parse workflow YAML {path.name}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise RelayError(f"Workflow {path.name} is not a YAML mapping")
    return parsed


def load_dispatch_schema(repo_root: Path, workflow_name: str) -> dict[str, dict[str, Any]]:
    if workflow_name not in ALLOWED_WORKFLOWS:
        raise RelayError(f"Workflow is not allowlisted: {workflow_name}")
    if Path(workflow_name).name != workflow_name or not workflow_name.endswith((".yml", ".yaml")):
        raise RelayError("Workflow must be an allowlisted filename, not a path")
    path = repo_root / ".github" / "workflows" / workflow_name
    if not path.is_file():
        raise RelayError(f"Allowlisted workflow file is missing: {workflow_name}")
    workflow = _load_yaml(path)
    triggers = workflow.get("on")
    if not isinstance(triggers, dict) or "workflow_dispatch" not in triggers:
        raise RelayError(f"Workflow does not declare workflow_dispatch: {workflow_name}")
    dispatch = triggers.get("workflow_dispatch") or {}
    if not isinstance(dispatch, dict):
        raise RelayError(f"workflow_dispatch must be a mapping in {workflow_name}")
    raw_inputs = dispatch.get("inputs") or {}
    if not isinstance(raw_inputs, dict):
        raise RelayError(f"workflow_dispatch.inputs must be a mapping in {workflow_name}")
    if len(raw_inputs) > MAX_INPUT_PROPERTIES:
        raise RelayError(f"Workflow declares more than {MAX_INPUT_PROPERTIES} dispatch inputs: {workflow_name}")
    schema: dict[str, dict[str, Any]] = {}
    for name, definition in raw_inputs.items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,99}", name):
            raise RelayError(f"Invalid input name in {workflow_name}: {name!r}")
        if not isinstance(definition, dict):
            raise RelayError(f"Input definition must be a mapping: {workflow_name}.{name}")
        kind = str(definition.get("type", "string"))
        if kind not in {"string", "choice", "boolean", "number", "environment"}:
            raise RelayError(f"Unsupported input type {kind!r} for {workflow_name}.{name}")
        choices = definition.get("options", []) or []
        if kind == "choice" and (not isinstance(choices, list) or not choices):
            raise RelayError(f"Choice input has no options: {workflow_name}.{name}")
        schema[name] = {
            "type": kind,
            "required": str(definition.get("required", "false")).lower() == "true",
            "has_default": "default" in definition,
            "options": [str(option) for option in choices],
        }
    return schema


def _check_public_value(name: str, value: Any) -> None:
    if SENSITIVE_INPUT_NAME.search(name):
        raise RelayError(f"Input name {name!r} looks secret-bearing. Use GitHub Secrets instead.")
    if isinstance(value, str):
        if len(value) > MAX_STRING_LENGTH:
            raise RelayError(f"Input {name!r} exceeds the {MAX_STRING_LENGTH}-character limit")
        for pattern in SECRET_VALUE_PATTERNS:
            if pattern.search(value):
                raise RelayError(f"Input {name!r} resembles a credential or private key; refusing to commit it")
        # The request is committed to a public repository. Reject authenticated or
        # signed URLs instead of accidentally preserving credentials in Git history.
        from urllib.parse import parse_qsl, urlsplit
        if value.startswith(("https://", "http://")):
            parsed = urlsplit(value)
            if parsed.username or parsed.password:
                raise RelayError(f"Input {name!r} contains URL credentials")
            for query_key, _ in parse_qsl(parsed.query, keep_blank_values=True):
                if SENSITIVE_QUERY_KEY.search(query_key):
                    raise RelayError(f"Input {name!r} contains a credential-like URL query parameter")


def validate_request(data: dict[str, Any], filename: str, repo_root: Path) -> tuple[str, dict[str, Any]]:
    expected_keys = {"version", "request_id", "workflow", "ref", "inputs"}
    extra = set(data) - expected_keys
    missing = expected_keys - set(data)
    if extra or missing:
        raise RelayError(f"Request keys mismatch; missing={sorted(missing)}, unexpected={sorted(extra)}")
    if data["version"] != 1 or isinstance(data["version"], bool):
        raise RelayError("Request version must be integer 1")
    request_id = data["request_id"]
    if not isinstance(request_id, str):
        raise RelayError("request_id must be a UUID string")
    try:
        parsed_id = str(uuid.UUID(request_id))
    except (ValueError, AttributeError) as exc:
        raise RelayError("request_id must be a canonical UUID") from exc
    match = REQUEST_RE.fullmatch(filename)
    if not match or match.group(1) != parsed_id:
        raise RelayError("Request filename must be request-<request_id>.json")

    workflow = data["workflow"]
    if not isinstance(workflow, str):
        raise RelayError("workflow must be a filename string")
    schema = load_dispatch_schema(repo_root, workflow)

    ref = data["ref"]
    if ref != DEFAULT_BRANCH:
        raise RelayError(f"Only the protected default ref {DEFAULT_BRANCH!r} is permitted")

    inputs = data["inputs"]
    if not isinstance(inputs, dict):
        raise RelayError("inputs must be a JSON object")
    if len(inputs) > MAX_INPUT_PROPERTIES:
        raise RelayError(f"Dispatch API supports at most {MAX_INPUT_PROPERTIES} input properties")
    unknown = set(inputs) - set(schema)
    if unknown:
        raise RelayError(f"Unknown inputs for {workflow}: {sorted(unknown)}")

    missing_required = [
        name for name, spec in schema.items()
        if spec["required"] and not spec["has_default"] and name not in inputs
    ]
    if missing_required:
        raise RelayError(f"Missing required inputs for {workflow}: {sorted(missing_required)}")

    for name, value in inputs.items():
        spec = schema[name]
        _check_public_value(name, value)
        kind = spec["type"]
        if kind == "boolean":
            if not isinstance(value, bool):
                raise RelayError(f"Input {name!r} must be a JSON boolean")
        elif kind == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise RelayError(f"Input {name!r} must be a JSON number")
        elif not isinstance(value, str):
            raise RelayError(f"Input {name!r} must be a string")
        if kind == "choice" and value not in spec["options"]:
            raise RelayError(f"Invalid choice for {name!r}: {value!r}; allowed={spec['options']}")

    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_REQUEST_BYTES:
        raise RelayError(f"Request exceeds the {MAX_REQUEST_BYTES}-byte payload limit")
    return workflow, inputs


def _run_git(*args: str) -> str:
    completed = subprocess.run(["git", *args], check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return completed.stdout.strip()


def _api_request(method: str, path: str, token: str, api_url: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any] | None]:
    url = api_url.rstrip("/") + path
    payload = None if body is None else json.dumps(body, separators=(",", ":")).encode("utf-8")
    request = Request(
        url,
        data=payload,
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "Jarvis-Assistant-Dispatch-Relay",
        },
    )
    try:
        with urlopen(request, timeout=30) as response:
            raw = response.read()
            parsed = json.loads(raw.decode("utf-8")) if raw else None
            return response.status, parsed if isinstance(parsed, dict) else None
    except HTTPError as exc:
        raw = exc.read()
        try:
            details = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            details = {"message": raw.decode("utf-8", errors="replace")[:1000]}
        if exc.code == 404:
            return exc.code, details if isinstance(details, dict) else {}
        raise RelayError(f"GitHub API {method} failed ({exc.code}): {details}") from exc
    except (URLError, TimeoutError) as exc:
        raise RelayError(f"GitHub API {method} could not be reached: {exc}") from exc


def _changed_request_paths(event: dict[str, Any], after: str) -> list[str]:
    before = event.get("before")
    candidates: set[str] = set()
    zero = "0" * 40
    if isinstance(before, str) and before and before != zero:
        try:
            diff = _run_git("diff", "--name-status", before, after, "--", REQUEST_PREFIX)
            for line in diff.splitlines():
                columns = line.split("\t")
                if len(columns) >= 2 and columns[0] in {"A", "M"}:
                    candidates.add(columns[-1])
        except subprocess.CalledProcessError:
            # Fall back to the checked-out commit and webhook payload below.
            pass
    # A shallow checkout cannot compare the push's before SHA. Inspect the pushed
    # commit itself as a safe fallback; full-history checkout is also enabled in
    # the relay workflow so multi-commit pushes are handled by the diff above.
    if not candidates:
        try:
            latest = _run_git("show", "--name-status", "--format=", after, "--", REQUEST_PREFIX)
            for line in latest.splitlines():
                columns = line.split("\t")
                if len(columns) >= 2 and columns[0] in {"A", "M"}:
                    candidates.add(columns[-1])
        except subprocess.CalledProcessError:
            pass
    for commit in event.get("commits", []) or []:
        if not isinstance(commit, dict):
            continue
        for field in ("added", "modified"):
            for path in commit.get(field, []) or []:
                if isinstance(path, str):
                    candidates.add(path)
    return sorted(path for path in candidates if REQUEST_RE.fullmatch(path))


def is_authorized_request_actor(event: dict[str, Any]) -> bool:
    sender = event.get("sender")
    if not isinstance(sender, dict):
        return False
    return sender.get("login") in ALLOWED_REQUEST_ACTORS


def dispatch_new_requests() -> int:
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("GITHUB_TOKEN", "")
    api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    after = os.environ.get("GITHUB_SHA", "")
    if not event_path or not Path(event_path).is_file():
        raise RelayError("GITHUB_EVENT_PATH is missing or unreadable")
    if not repository or "/" not in repository:
        raise RelayError("GITHUB_REPOSITORY is missing or invalid")
    if not token:
        raise RelayError("GITHUB_TOKEN was not provided to the relay job")
    if not after:
        raise RelayError("GITHUB_SHA is missing")
    event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    if not is_authorized_request_actor(event):
        sender = event.get("sender", {})
        actor = sender.get("login") if isinstance(sender, dict) else None
        print(f"Ignoring dispatch request from untrusted repository actor: {actor!r}")
        return 0
    ref = event.get("ref", "")
    if ref != f"refs/heads/{DEFAULT_BRANCH}":
        print(f"Ignoring event on non-default branch: {ref}")
        return 0

    paths = _changed_request_paths(event, after)
    if not paths:
        print("No new assistant dispatch request files were found in this push.")
        return 0

    completed = 0
    for path in paths:
        print(f"Validating request file: {path}")
        try:
            raw = subprocess.run(
                ["git", "show", f"{after}:{path}"],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ).stdout
        except subprocess.CalledProcessError:
            print(f"Skipping {path}: request file does not exist at the push SHA.")
            continue
        data = _read_json_bytes(raw)
        workflow_name, inputs = validate_request(data, path, REPO_ROOT)
        expected_blob = _run_git("rev-parse", f"{after}:{path}")

        # Consume the marker before dispatch. This prevents a manual re-run of the
        # relay from launching the same build twice.
        encoded_path = quote(path, safe="/")
        content_api = f"/repos/{repository}/contents/{encoded_path}?{urlencode({'ref': DEFAULT_BRANCH})}"
        get_status, current = _api_request("GET", content_api, token, os.environ.get("GITHUB_API_URL", "https://api.github.com"))
        if get_status == 404 or current is None:
            print(f"Skipping {path}: it has already been consumed or removed.")
            continue
        if current.get("sha") != expected_blob:
            print(f"Skipping {path}: the current file no longer matches the push event.")
            continue

        delete_status, _ = _api_request(
            "DELETE",
            f"/repos/{repository}/contents/{encoded_path}",
            token,
            os.environ.get("GITHUB_API_URL", "https://api.github.com"),
            {
                "message": f"Consume assistant dispatch request {data['request_id']}",
                "sha": expected_blob,
                "branch": DEFAULT_BRANCH,
            },
        )
        if delete_status not in (200, 201):
            raise RelayError(f"Could not consume request {data['request_id']} (HTTP {delete_status}); dispatch was not attempted")

        workflow_api = quote(workflow_name, safe="")
        dispatch_path = f"/repos/{repository}/actions/workflows/{workflow_api}/dispatches?return_run_details=true"
        status, result = _api_request(
            "POST",
            dispatch_path,
            token,
            os.environ.get("GITHUB_API_URL", "https://api.github.com"),
            {"ref": DEFAULT_BRANCH, "inputs": inputs},
        )
        if status not in (200, 201, 202, 204):
            raise RelayError(f"Workflow dispatch returned unexpected HTTP status {status}")
        run_id = result.get("workflow_run_id") if result else None
        run_url = result.get("html_url") if result else None
        if run_id:
            print(f"Dispatched {workflow_name}; workflow_run_id={run_id}; run_url={run_url or 'not returned'}")
        else:
            print(f"Dispatched {workflow_name}; GitHub accepted the request (HTTP {status}).")
        completed += 1
    print(f"Relay completed: {completed} workflow(s) dispatched.")
    return completed


class RelaySelfTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = REPO_ROOT

    def test_all_allowlisted_workflows_have_dispatch_triggers(self) -> None:
        for name in sorted(ALLOWED_WORKFLOWS):
            with self.subTest(workflow=name):
                load_dispatch_schema(self.root, name)

    def test_universal_builder_choice_validation(self) -> None:
        request_id = "6c5d2448-bb38-48a8-8721-76940ef4fbcd"
        request = {
            "version": 1,
            "request_id": request_id,
            "workflow": "jarvis-universal-builder.yml",
            "ref": "main",
            "inputs": {"task": "kernel", "mode": "build", "device": "onyx"},
        }
        workflow, inputs = validate_request(request, f"{REQUEST_PREFIX}request-{request_id}.json", self.root)
        self.assertEqual(workflow, "jarvis-universal-builder.yml")
        self.assertEqual(inputs["device"], "onyx")

    def test_invalid_choice_is_rejected(self) -> None:
        request_id = "6c5d2448-bb38-48a8-8721-76940ef4fbcd"
        request = {"version": 1, "request_id": request_id, "workflow": "jarvis-universal-builder.yml", "ref": "main", "inputs": {"task": "not-a-task"}}
        with self.assertRaises(RelayError):
            validate_request(request, f"{REQUEST_PREFIX}request-{request_id}.json", self.root)

    def test_boolean_inputs_must_remain_json_booleans(self) -> None:
        request_id = "6c5d2448-bb38-48a8-8721-76940ef4fbcd"
        request = {"version": 1, "request_id": request_id, "workflow": "jarvis-universal-builder.yml", "ref": "main", "inputs": {"susfs_requested": "true"}}
        with self.assertRaises(RelayError):
            validate_request(request, f"{REQUEST_PREFIX}request-{request_id}.json", self.root)

    def test_unknown_workflow_and_input_are_rejected(self) -> None:
        request_id = "6c5d2448-bb38-48a8-8721-76940ef4fbcd"
        request = {"version": 1, "request_id": request_id, "workflow": "delete-everything.yml", "ref": "main", "inputs": {}}
        with self.assertRaises(RelayError):
            validate_request(request, f"{REQUEST_PREFIX}request-{request_id}.json", self.root)
        request["workflow"] = "jarvis-universal-builder.yml"
        request["inputs"] = {"unlisted_field": "x"}
        with self.assertRaises(RelayError):
            validate_request(request, f"{REQUEST_PREFIX}request-{request_id}.json", self.root)

    def test_credentials_are_rejected(self) -> None:
        with self.assertRaises(RelayError):
            _check_public_value("source_url", "https://example.com/archive?access_token=abc")
        with self.assertRaises(RelayError):
            _check_public_value("project_brief", "please use ghp_" + "A" * 36)

    def test_duplicate_json_properties_are_rejected(self) -> None:
        with self.assertRaises(RelayError):
            _read_json_bytes(b'{"version":1,"version":1}')

    def test_non_main_ref_is_rejected(self) -> None:
        request_id = "6c5d2448-bb38-48a8-8721-76940ef4fbcd"
        request = {"version": 1, "request_id": request_id, "workflow": "validate.yml", "ref": "dev", "inputs": {}}
        with self.assertRaises(RelayError):
            validate_request(request, f"{REQUEST_PREFIX}request-{request_id}.json", self.root)

    def test_request_file_detection_uses_git_diff(self) -> None:
        path = f"{REQUEST_PREFIX}request-6c5d2448-bb38-48a8-8721-76940ef4fbcd.json"
        with patch(__name__ + "._run_git", return_value=f"M{chr(9)}{path}"):
            found = _changed_request_paths({"before": "1" * 40, "commits": []}, "2" * 40)
        self.assertEqual(found, [path])

    def test_only_repository_owner_can_submit_requests(self) -> None:
        self.assertTrue(is_authorized_request_actor({"sender": {"login": "TalhaJubair007"}}))
        self.assertFalse(is_authorized_request_actor({"sender": {"login": "untrusted-user"}}))
        self.assertFalse(is_authorized_request_actor({}))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", help="run validation tests without calling GitHub APIs")
    args = parser.parse_args()
    if args.self_test:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(RelaySelfTests)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if result.wasSuccessful() else 1
    try:
        dispatch_new_requests()
        return 0
    except (RelayError, OSError, subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        print(f"::error::Assistant dispatch relay failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
