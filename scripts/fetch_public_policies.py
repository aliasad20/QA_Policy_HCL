"""Download the public policy documents used alongside the synthetic corpus.

Source: strongDM "Comply" open-source SOC 2 policy templates
        https://github.com/strongdm/comply  (Apache License 2.0)

The files are fetched from a pinned commit, saved unmodified and checked against the
SHA-256 values below, so the corpus is reproducible. They are public templates, not the
policies of any real company, and they carry no version, effective date or approval
status: the assistant must therefore flag their version status as unknown (FR-04).

Run:  python scripts/fetch_public_policies.py
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
COMMIT = "aab484948d71417e35a079c0395bcf42e16a8dd9"
RAW = f"https://raw.githubusercontent.com/strongdm/comply/{COMMIT}"

# local file name -> (path in the repository, expected sha256)
FILES = {
    "password_policy.md": ("themes/comply-soc2/policies/password.md", "04643c61531daed96281c57f0436dc2099b65e76c1766da598a6599edf72ca0a"),
    "remote_access_policy.md": ("themes/comply-soc2/policies/remote.md", "4d876b157f93ad1e2bf4562f25475572b717cacb6c40b6ecd941820570deb522"),
    "data_retention_policy.md": ("themes/comply-soc2/policies/retention.md", "aa51f23781c3815b4eee21d8b9697913b8b66eac42a2f8d746c24a930a17b064"),
    "security_incident_response_policy.md": ("themes/comply-soc2/policies/incident.md", "8f8e5600f6ddeba97b360295ba7fe8c953755214690338f2837d5fb2b12d2415"),
    "access_onboarding_termination_policy.md": ("themes/comply-soc2/policies/access.md", "bfdcdaaa8e208aedf4687f6fad73720e4af1cad660acfe8184479634013d4ef9"),
    "workstation_policy.md": ("themes/comply-soc2/policies/workstation.md", "e11d7533b7b99d72c5f8dbdb387c7d3d833f0adac7d6a84bae7448871bca7680"),
    "LICENSE-APACHE-2.0": ("LICENSE.txt", "58d1e17ffe5109a7ae296caafcadfdbe6a7d176f0bc4ab01e12a689b0499d8bd"),
}


def main(target: Path | None = None) -> int:
    target = Path(target or ROOT / "data" / "policies" / "public")
    target.mkdir(parents=True, exist_ok=True)
    failures = 0
    for name, (repo_path, expected) in FILES.items():
        response = requests.get(f"{RAW}/{repo_path}", timeout=30)
        response.raise_for_status()
        digest = hashlib.sha256(response.content).hexdigest()
        if digest != expected:
            print(f"HASH MISMATCH {name}: got {digest}, expected {expected}; file not written")
            failures += 1
            continue
        (target / name).write_bytes(response.content)
        print(f"ok {name} ({len(response.content)} bytes)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else None))
