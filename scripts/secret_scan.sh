#!/usr/bin/env bash
# Purpose: fail if tokens or webhook URLs appear in tracked files or evidence.
# Usage: bash scripts/secret_scan.sh   (exit 1 on any finding; matches are printed redacted)
set -u
cd "$(dirname "$0")/.."
fail=0
if git ls-files --error-unmatch .env >/dev/null 2>&1; then echo "FAIL: .env is tracked"; fail=1; fi
# Real-looking secrets only; the mock token "mock-token" and placeholders are allowed.
pat='hooks\.slack\.com/services/T[A-Z0-9]+/|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|Bearer [A-Za-z0-9._-]{20,}'
files=$( { git ls-files; git ls-files --others --exclude-standard; } | grep -v '^dvc-store/' | sort -u)
hits=$(printf '%s\n' "$files" | while read -r f; do [ -f "$f" ] && grep -EnoI "$pat" "$f" 2>/dev/null | sed "s|^|$f:|"; done)
if [ -n "$hits" ]; then
  echo "FAIL: possible secrets:"; printf '%s\n' "$hits" | sed -E 's/(services\/|ghp_|github_pat_|xox.-|AKIA|Bearer ).*/\1<redacted>/'; fail=1
fi
[ $fail -eq 0 ] && echo "secret scan: clean ($(printf '%s\n' "$files" | wc -l) files)"
exit $fail
