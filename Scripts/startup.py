"""Validate startup configuration and report actual runner resources."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

from Scripts.runtime import MODEL_CONFIG, load_json, supabase_config
from Scripts.state_manager import publish, status_payload


def available_memory_bytes() -> int:
    with Path("/proc/meminfo").open(encoding="ascii") as handle:
        for line in handle:
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    raise RuntimeError("Linux did not report MemAvailable in /proc/meminfo")


def check_configuration() -> dict[str, int | str]:
    supabase_url, _ = supabase_config()
    model = load_json(MODEL_CONFIG)
    if model.get("model_id") != "Qwen/Qwen3-14B-GGUF":
        raise RuntimeError("Only the configured Qwen3-14B GGUF model is supported")
    if "Q4_K_M" not in str(model.get("filename")):
        raise RuntimeError("Configured model file is not the required Q4_K_M quantization")
    memory = available_memory_bytes()
    disk = shutil.disk_usage(Path.home()).free
    result: dict[str, int | str] = {
        "runner": os.environ.get("RUNNER_NAME", "local"),
        "cpu_count": os.cpu_count() or 0,
        "available_memory_bytes": memory,
        "free_disk_bytes": disk,
        "model_id": model["model_id"],
        "filename": model["filename"],
        "supabase_url_configured": bool(supabase_url),
    }
    print(json.dumps(result, indent=2))
    return result


def main() -> int:
    try:
        resources = check_configuration()
        publish(status_payload(
            "initializing",
            "Runner and configuration checks passed",
            available_memory_bytes=int(resources["available_memory_bytes"]),
            available_disk_bytes=int(resources["free_disk_bytes"]),
        ))
        return 0
    except Exception as error:
        print(f"Startup check failed: {error}", file=sys.stderr)
        try:
            if os.environ.get("SUPABASE_URL") and os.environ.get("SUPABASE_SERVICE_ROLE_KEY"):
                publish(status_payload("error", "Startup checks failed", message=str(error)))
        except Exception as status_error:
            print(f"Could not publish failure status: {status_error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
