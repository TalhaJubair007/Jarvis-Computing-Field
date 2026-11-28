#!/usr/bin/env python3
"""Generate harmless, non-running security training fixtures for scanner validation."""
from pathlib import Path
import argparse, json

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--output",required=True)
    a=p.parse_args()
    root=Path(a.output).resolve()
    files={
      "README.md": """# Jarvis Security Lab training fixture

This directory contains intentionally insecure *source examples* for validating the static scanner.
They are not a server, do not listen on a port, do not access a network, and should not be deployed.

Exercises:
1. Replace dynamic evaluation with a fixed parser/allowlist.
2. Replace SQL string concatenation with parameterized queries.
3. Restore TLS certificate verification.
4. Remove debug mode and cleartext Android traffic.
5. Remove example secrets and rotate any real credential that was ever exposed.

Run the Jarvis Security Lab source profile against this directory and compare findings with the remediation notes.
""",
      "python/insecure_examples.py": """# Intentionally insecure training examples. Nothing in this file is executed by the lab.
EXAMPLE_API_KEY = "EXAMPLE_ONLY_NOT_A_REAL_SECRET_123456789"
def unsafe_expression(user_input):
    return eval(user_input)  # Replace with an allowlisted parser.
def unsafe_query(cursor, user_id):
    cursor.execute("SELECT * FROM users WHERE id = " + str(user_id))  # Use placeholders.
def unsafe_deserialize(payload):
    import pickle
    return pickle.loads(payload)  # Use a safe, schema-validated format.
def insecure_tls_context():
    import requests
    return requests.get("https://example.invalid", verify=False)  # Keep verification enabled.
""",
      "web/config-example.js": """// Training-only examples. Not a running web server.
const cors = { origin: "*" }; // Restrict to known origins.
const debug = true; // Disable debug mode in production.
""",
      "android/AndroidManifest.xml": """<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <application android:label="Training Fixture" android:debuggable="true" android:usesCleartextTraffic="true">
        <activity android:name=".ExampleActivity" android:exported="true" />
    </application>
</manifest>
""",
      "remediation/secure-examples.md": """# Remediation patterns

- Use parameterized SQL statements.
- Avoid dynamic evaluation of untrusted input.
- Enforce certificate verification for TLS.
- Restrict CORS to explicit trusted origins.
- Disable debug flags and cleartext traffic in release Android builds.
- Never commit real credentials. Rotate secrets that have been exposed.
"""
    }
    root.mkdir(parents=True,exist_ok=True)
    for name,data in files.items():
        path=root/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(data,encoding="utf-8")
    (root/"fixture-metadata.json").write_text(json.dumps({"generated_by":"Jarvis Security Lab","kind":"non-running-training-fixture","network_access":False,"executed":False,"files":list(files)},indent=2),encoding="utf-8")
    print("Created "+str(len(files))+" harmless training fixtures at "+str(root))
if __name__=="__main__":
    main()
