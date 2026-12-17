"""Publish truthful, non-sensitive worker status to Supabase."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

from Scripts.runtime import STATUS_TABLE, supabase_config


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def status_payload(
    state: str,
    stage: str,
    *,
    downloaded_bytes: int = 0,
    total_bytes: int | None = None,
    checksum_verified: bool = False,
    cache_restored: bool = False,
    inference_verified: bool = False,
    available_memory_bytes: int | None = None,
    required_memory_bytes: int | None = None,
    available_disk_bytes: int | None = None,
    required_disk_bytes: int | None = None,
    message: str | None = None,
    worker_active: bool = False,
) -> dict[str, Any]:
    if state not in {"offline", "initializing", "ready", "error"}:
        raise ValueError("Invalid system state")
    now = utc_now()
    expires_in = 90 if state == "ready" and worker_active else 1800 if state == "initializing" else None
    return {
        "id": 1,
        "state": state,
        "stage": stage[:80],
        "product": "High3.0",
        "model": "Qwen3-14B",
        "downloaded_bytes": max(0, int(downloaded_bytes)),
        "total_bytes": max(0, int(total_bytes)) if total_bytes is not None else None,
        "checksum_verified": bool(checksum_verified),
        "cache_restored": bool(cache_restored),
        "inference_verified": bool(inference_verified),
        "available_memory_bytes": available_memory_bytes,
        "required_memory_bytes": required_memory_bytes,
        "available_disk_bytes": available_disk_bytes,
        "required_disk_bytes": required_disk_bytes,
        "message": message[:240] if message else None,
        "worker_expires_at": (now + timedelta(seconds=expires_in)).isoformat() if expires_in else None,
        "updated_at": now.isoformat(),
    }


def publish(payload: dict[str, Any]) -> None:
    base_url, key = supabase_config()
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        f"{base_url}/rest/v1/{STATUS_TABLE}",
        data=data,
        method="POST",
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Prefer": "resolution=merge-duplicates,return=minimal",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            if response.status not in (200, 201, 204):
                raise RuntimeError(f"Status update failed with HTTP {response.status}")
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"Status update failed with HTTP {error.code}") from error


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", choices=("offline", "initializing", "ready", "error"), required=True)
    parser.add_argument("--stage", required=True)
    parser.add_argument("--message")
    args = parser.parse_args()
    try:
        publish(status_payload(args.state, args.stage, message=args.message))
    except Exception as error:
        print(f"Could not publish system status: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"state": args.state, "stage": args.stage}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
