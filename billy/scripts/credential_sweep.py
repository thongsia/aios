#!/usr/bin/env python3
"""Credential sweep for a staged study repo before commit (Billy step 3/5).

Usage:
    python3 credential_sweep.py <repo_dir>

Loads ~/.hermes/.env values into memory and scans every file under <repo_dir>
(excluding .git/) for them. Prints only the env KEY NAME of a hit — never the
value. Second layer: regex for common token shapes (ghp_/sk-/xox-/AKIA/JWT).

Exit 0 = clean, 1 = hits found, 2 = bad usage.
Never cat or grep-print the .env values themselves — that triggers an
interactive consent prompt and can block the upload.
"""
import os
import re
import sys


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    repo = sys.argv[1].rstrip("/")
    env = {}
    env_path = os.path.expanduser("~/.hermes/.env")
    try:
        for line in open(env_path):
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            v = v.strip().strip('"').strip("'")
            if v:
                env[k.strip()] = v
    except OSError as e:
        print(f"warn: cannot read {env_path}: {e}")
    pat = re.compile(
        r"(ghp_[A-Za-z0-9]{20,}|xox[bap]-[A-Za-z0-9-]{10,}"
        r"|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{12,}"
        r"|eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,})"
    )
    hits, phits, scanned = [], [], 0
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d != ".git"]
        for f in files:
            p = os.path.join(root, f)
            try:
                data = open(p, "rb").read().decode("utf-8", errors="ignore")
            except OSError:
                continue
            scanned += 1
            rel = os.path.relpath(p, repo)
            for k, v in env.items():
                if len(v) >= 12 and v in data:
                    hits.append(f"{rel}: env key {k} (value not shown)")
            if pat.search(data):
                phits.append(rel)
    print(f"env keys loaded: {len(env)}")
    print(f"files scanned: {scanned}")
    print("env-value hits:\n" + "\n".join(hits) if hits else "env-value hits: NONE")
    print("token-pattern hits:\n" + "\n".join(phits) if phits else "token-pattern hits: NONE")
    return 1 if (hits or phits) else 0


if __name__ == "__main__":
    sys.exit(main())
