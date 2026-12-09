"""Verify the fixed baselines and screen the Git index or an exported tree."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys


BASELINES = {
    "00_正式依据/企业AI经营系统_北极星_唯一最高原则_v1.1_20261207.md":
        "541369f644026407df4e09fa31321ffa89f728949c2e89e8bc777a49bca0aa8b",
    "00_正式依据/企业AI经营系统_第一代建设纲领_主笔修订版_v1.1.2_20261207.md":
        "1a171d0640c3e90fc8901aa932c55db5b14bb0d039dfed89c4e6efb6a91708a6",
    "00_正式依据/企业AI经营系统_第一代建设纲领_主笔修订版_v1.1.3_20261208.md":
        "1c0727ba1141f4ba2585e57a72dde816b9315408b19adcc79f62465c73f24346",
}

PATTERNS = {
    "private-key": re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"),
    "service-token": re.compile(
        r"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{35,}"
        r"|(?:AKIA|ASIA)[A-Z0-9]{16}|sk-[A-Za-z0-9_-]{24,}"
        r"|xox[baprs]-[A-Za-z0-9-]{20,})"
    ),
    "credential-field": re.compile(
        r"""(?i)(?<![A-Za-z0-9_-])(?:password|passwd|api[_ -]?(?:key|token)|access[_ -]?token|token|cookie|密钥|密码)"""
        r"""["']?\s*[:=：]\s*["']?[A-Za-z0-9+/=_@.!-]{7,}"""
    ),
    "authorization-header": re.compile(r"(?i)\bBearer[ \t]+[A-Za-z0-9._~+/=-]{12,}"),
    "mobile-number": re.compile(
        r"(?<![A-Za-z0-9])(?:\+?86[- ]?)?(?:1[3-9][0-9][- ]?[0-9]{4}[- ]?[0-9]{4})(?![A-Za-z0-9])"
    ),
    "identity-number": re.compile(
        r"(?<![A-Za-z0-9])[0-9]{6}(?:19|20)[0-9]{2}(?:0[1-9]|1[0-2])"
        r"(?:0[1-9]|[12][0-9]|3[01])[0-9]{3}[0-9Xx](?![A-Za-z0-9])"
    ),
    "account-number": re.compile(r"(?<![A-Za-z0-9])[0-9]{13,19}(?![A-Za-z0-9])"),
    "payment-field": re.compile(
        r"""(?:收款账[号户]|银行卡号|支付宝账[号户])["']?\s*[:=：]\s*["']?[A-Za-z0-9@._+-]{5,}"""
    ),
}


def staged_files():
    entries = subprocess.check_output(["git", "ls-files", "--stage", "-z"])
    for entry in entries.split(b"\0"):
        if not entry:
            continue
        fields, raw_name = entry.split(b"\t", 1)
        mode, oid, stage = fields.decode("ascii").split()
        if stage != "0" or mode not in {"100644", "100755", "120000"}:
            raise ValueError("Index contains a conflicted or unsupported entry.")
        name = os.fsdecode(raw_name)
        yield name, subprocess.check_output(["git", "cat-file", "blob", oid])


def exported_files(root):
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if ".git" in relative.parts:
            continue
        if path.is_symlink():
            yield relative.as_posix(), os.fsencode(os.readlink(path))
        elif path.is_file():
            yield relative.as_posix(), path.read_bytes()


def check(files):
    seen = set()
    failures = 0
    count = 0
    for name, data in files:
        count += 1
        if name in BASELINES:
            seen.add(name)
            if hashlib.sha256(data).hexdigest() != BASELINES[name]:
                print(f"Baseline fingerprint mismatch: {name}", file=sys.stderr)
                failures += 1
        for line_number, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
            for category, pattern in PATTERNS.items():
                if pattern.search(line):
                    # Paths and matched text can themselves carry sensitive identifiers.
                    safe_name = name
                    for redaction in PATTERNS.values():
                        safe_name = redaction.sub("[redacted]", safe_name)
                    print(f"{safe_name!r}:{line_number}: {category}", file=sys.stderr)
                    failures += 1
        if any(pattern.search(name) for pattern in PATTERNS.values()):
            print("Sensitive filename detected; name omitted.", file=sys.stderr)
            failures += 1
    for name in sorted(BASELINES.keys() - seen):
        print(f"Required baseline missing: {name}", file=sys.stderr)
        failures += 1
    print(f"Files checked: {count}. Baselines present: {len(seen)}. Findings: {failures}.")
    return 1 if failures else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, help="check an exported directory instead of the Git index")
    args = parser.parse_args()
    try:
        source = exported_files(args.directory) if args.directory else staged_files()
        sys.exit(check(source))
    except (OSError, ValueError, subprocess.CalledProcessError):
        sys.exit("Unable to read the full input for the integrity check.")
