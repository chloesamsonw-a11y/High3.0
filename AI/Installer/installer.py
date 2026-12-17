"""Download, verify, and exercise the configured Qwen3-14B GGUF model."""

from __future__ import annotations

import hashlib
import argparse
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from Scripts.runtime import MODEL_CONFIG, load_json
from Scripts.state_manager import publish, status_payload
from Scripts.startup import available_memory_bytes


MODEL_CACHE = Path(os.environ.get("HIGH3_MODEL_CACHE", Path.home() / ".cache" / "high3" / "models"))
MODEL_STATE = MODEL_CACHE / "model-state.json"
CHUNK_SIZE = 8 * 1024 * 1024
DOWNLOAD_DISK_SAFETY_BYTES = 536870912


def model_url(config: dict[str, object]) -> str:
    repo = str(config["model_id"])
    revision = str(config["revision"])
    filename = str(config["filename"])
    return f"https://huggingface.co/{repo}/resolve/{revision}/{filename}?download=true"


def remote_metadata(url: str) -> tuple[int | None, str | None]:
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "High3.0/1.0"})
    total: int | None = None
    etag: str | None = None
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            size_header = response.headers.get("x-linked-size") or response.headers.get("Content-Length")
            total = int(size_header) if size_header and size_header.isdigit() else None
            etag = response.headers.get("x-linked-etag") or response.headers.get("ETag")
            etag = etag.strip('"') if etag else None
    except urllib.error.HTTPError as error:
        if error.code not in (405, 501):
            raise RuntimeError(f"Could not inspect model artifact (HTTP {error.code})") from None
    if total is None:
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "High3.0/1.0", "Range": "bytes=0-0"},
        )
        try:
            with urllib.request.urlopen(request, timeout=45) as response:
                content_range = response.headers.get("Content-Range", "")
                match = re.fullmatch(r"bytes\s+\d+-\d+/(\d+)", content_range, re.IGNORECASE)
                if match:
                    total = int(match.group(1))
                elif response.status == 200:
                    size_header = response.headers.get("x-linked-size") or response.headers.get("Content-Length")
                    total = int(size_header) if size_header and size_header.isdigit() else None
                response_etag = response.headers.get("x-linked-etag") or response.headers.get("ETag")
                if response_etag:
                    etag = response_etag.strip('"')
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"Could not inspect model artifact size (HTTP {error.code})") from None
    return total, etag


def report_progress(downloaded: int, total: int | None, checksum_verified: bool = False) -> None:
    percent = f"{downloaded * 100 / total:.2f}%" if total else "unknown"
    print(f"Model download: {downloaded} / {total if total is not None else 'unknown'} bytes ({percent})", flush=True)
    publish(status_payload(
        "initializing",
        "Downloading High3.0",
        downloaded_bytes=downloaded,
        total_bytes=total,
        checksum_verified=checksum_verified,
    ))


def download(
    url: str,
    destination: Path,
    total: int | None,
    expected_etag: str | None,
    progress: Callable[[int, int | None], None] = report_progress,
) -> tuple[int, str]:
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix(destination.suffix + ".part")
    if partial.exists():
        partial.unlink()
    digest = hashlib.sha256()
    downloaded = 0
    last_progress_at = time.monotonic()
    last_progress_bytes = 0
    request = urllib.request.Request(url, headers={"User-Agent": "High3.0/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response, partial.open("wb") as output:
            response_etag = response.headers.get("x-linked-etag") or response.headers.get("ETag")
            response_etag = response_etag.strip('"') if response_etag else None
            if expected_etag and response_etag and expected_etag != response_etag:
                if not (
                    re.fullmatch(r"[a-fA-F0-9]{64}", expected_etag)
                    and not response.headers.get("x-linked-etag")
                ):
                    raise RuntimeError("Model changed between metadata check and download")
            response_size = response.headers.get("x-linked-size") or response.headers.get("Content-Length")
            if total is None and response_size and response_size.isdigit():
                total = int(response_size)
            if total is not None:
                free_disk = shutil.disk_usage(destination.parent).free
                required_disk = total + DOWNLOAD_DISK_SAFETY_BYTES
                if free_disk < required_disk:
                    raise RuntimeError(
                        f"Insufficient runner disk space: {free_disk} bytes free; "
                        f"at least {required_disk} bytes required to download this model."
                    )
            while True:
                chunk = response.read(CHUNK_SIZE)
                if not chunk:
                    break
                output.write(chunk)
                digest.update(chunk)
                downloaded += len(chunk)
                now = time.monotonic()
                if downloaded - last_progress_bytes >= 64 * 1024 * 1024 or now - last_progress_at >= 30:
                    progress(downloaded, total)
                    last_progress_at = now
                    last_progress_bytes = downloaded
            output.flush()
            os.fsync(output.fileno())
    except urllib.error.HTTPError as error:
        partial.unlink(missing_ok=True)
        raise RuntimeError(f"Model download failed with HTTP {error.code}") from None
    except urllib.error.URLError:
        partial.unlink(missing_ok=True)
        raise RuntimeError("Model download could not reach the configured model host") from None
    except RuntimeError:
        partial.unlink(missing_ok=True)
        raise
    except Exception as error:
        partial.unlink(missing_ok=True)
        raise RuntimeError(f"Model download failed ({type(error).__name__})") from None
    if total is not None and downloaded != total:
        partial.unlink(missing_ok=True)
        raise RuntimeError(f"Incomplete model download: received {downloaded} of {total} bytes")
    actual_sha256 = digest.hexdigest()
    expected_sha256 = expected_etag.lower() if expected_etag and re.fullmatch(r"[a-fA-F0-9]{64}", expected_etag) else None
    if expected_sha256 and actual_sha256 != expected_sha256:
        partial.unlink(missing_ok=True)
        raise RuntimeError("Downloaded model SHA-256 does not match the Hugging Face LFS checksum")
    partial.replace(destination)
    progress(downloaded, total)
    return downloaded, actual_sha256


def model_path(config: dict[str, object]) -> Path:
    return MODEL_CACHE / str(config["filename"])


def cached_model_info(
    config: dict[str, object],
    destination: Path,
    total: int,
    etag: str | None,
) -> dict[str, object] | None:
    if not destination.exists() or not destination.stat().st_size or not MODEL_STATE.exists():
        return None
    try:
        state = json.loads(MODEL_STATE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(f"Ignoring invalid model cache manifest: {error}", file=sys.stderr)
        return None
    if not isinstance(state, dict) or (
        state.get("model_id") != config["model_id"]
        or state.get("revision") != config["revision"]
        or state.get("etag") != etag
    ):
        return None
    actual_sha256 = hashlib.sha256()
    with destination.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK_SIZE), b""):
            actual_sha256.update(block)
    digest = actual_sha256.hexdigest()
    expected_sha256 = etag.lower() if etag and re.fullmatch(r"[a-fA-F0-9]{64}", etag) else None
    if (
        destination.stat().st_size != total
        or state.get("total_bytes") != total
        or state.get("sha256") != digest
        or (expected_sha256 and digest != expected_sha256)
    ):
        return None
    return {
        "downloaded_bytes": 0,
        "total_bytes": total,
        "sha256": digest,
        "checksum_verified": bool(expected_sha256),
        "cached": True,
    }


def inspect_resources() -> tuple[dict[str, object], Path, int, str | None, int, int, dict[str, object] | None]:
    config = load_json(MODEL_CONFIG)
    url = model_url(config)
    destination = model_path(config)
    MODEL_CACHE.mkdir(parents=True, exist_ok=True)
    total, etag = remote_metadata(url)
    if total is None:
        raise RuntimeError("The model host did not report a total artifact size; refusing an unsafe download.")
    memory = available_memory_bytes()
    safety = int(config["memory_safety_bytes"])
    required = total + safety
    cache = cached_model_info(config, destination, total, etag)
    free_disk = shutil.disk_usage(MODEL_CACHE).free
    required_disk = DOWNLOAD_DISK_SAFETY_BYTES if cache else total + DOWNLOAD_DISK_SAFETY_BYTES
    publish(status_payload(
        "initializing",
        "Checking runner memory and disk",
        total_bytes=total,
        cache_restored=bool(cache),
        available_memory_bytes=memory,
        required_memory_bytes=required,
        available_disk_bytes=free_disk,
        required_disk_bytes=required_disk,
    ))
    if memory < required:
        raise RuntimeError(
            f"Insufficient runner memory: {memory} bytes available; "
            f"at least {required} bytes required for this model and runtime."
        )
    if free_disk < required_disk:
        raise RuntimeError(
            f"Insufficient runner disk space: {free_disk} bytes free; "
            f"at least {required_disk} bytes required."
        )
    return config, destination, total, etag, memory, required, cache


def ensure_model() -> tuple[Path, dict[str, object]]:
    config, destination, total, etag, _memory, _required, cache = inspect_resources()
    if cache:
        return destination, cache
    url = model_url(config)
    downloaded, actual_sha256 = download(url, destination, total, etag)
    result = {
        "model_id": config["model_id"],
        "revision": config["revision"],
        "filename": config["filename"],
        "downloaded_bytes": downloaded,
        "total_bytes": total,
        "etag": etag,
        "sha256": actual_sha256,
        "checksum_verified": bool(etag and re.fullmatch(r"[a-fA-F0-9]{64}", etag)),
    }
    temporary = MODEL_STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, indent=2), encoding="utf-8")
    temporary.replace(MODEL_STATE)
    return destination, result


def test_inference(path: Path) -> str:
    try:
        from llama_cpp import Llama
    except ImportError as error:
        raise RuntimeError("llama-cpp-python is not installed; inference was not attempted") from error
    config = load_json(MODEL_CONFIG)
    required_memory = path.stat().st_size + int(config["memory_safety_bytes"])
    available_memory = available_memory_bytes()
    if available_memory < required_memory:
        raise RuntimeError(
            f"Insufficient runner memory before inference: {available_memory} bytes available; "
            f"at least {required_memory} bytes required."
        )
    model = Llama(
        model_path=str(path),
        n_ctx=int(config["context_size"]),
        n_threads=max(1, os.cpu_count() or 1),
        verbose=False,
    )
    result = model.create_chat_completion(
        messages=[
            {"role": "system", "content": "You are High3.0. Reply briefly."},
            {"role": "user", "content": "Respond with the exact text: HIGH3_READY"},
        ],
        max_tokens=24,
        temperature=0,
    )
    text = result["choices"][0]["message"]["content"]
    if not isinstance(text, str) or not text.strip():
        raise RuntimeError("The configured model returned an empty inference result")
    del model
    return text.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight", action="store_true", help="check model size and runner resources without downloading")
    args = parser.parse_args()
    try:
        if args.preflight:
            config, path, total, _etag, memory, required, cache = inspect_resources()
            print(json.dumps({
                "model_id": config["model_id"],
                "filename": path.name,
                "total_bytes": total,
                "available_memory_bytes": memory,
                "required_memory_bytes": required,
                "cache_restored": bool(cache),
            }, indent=2))
            return 0
        config = load_json(MODEL_CONFIG)
        publish(status_payload("initializing", "Inspecting model artifact"))
        path, details = ensure_model()
        publish(status_payload(
            "initializing",
            "Restoring verified Qwen3-14B from model cache" if details.get("cached")
            else "Loading Qwen3-14B and verifying inference",
            downloaded_bytes=int(details["downloaded_bytes"]),
            total_bytes=int(details["total_bytes"]) if details.get("total_bytes") is not None else None,
            checksum_verified=bool(details["checksum_verified"]),
            cache_restored=bool(details.get("cached")),
        ))
        inference = test_inference(path)
        publish(status_payload(
            "ready",
            "Installation and inference verified",
            downloaded_bytes=int(details["downloaded_bytes"]),
            total_bytes=int(details["total_bytes"]) if details.get("total_bytes") is not None else None,
            checksum_verified=bool(details["checksum_verified"]),
            cache_restored=bool(details.get("cached")),
            inference_verified=True,
            worker_active=False,
        ))
        print(json.dumps({
            "product": "High3.0",
            "model_id": config["model_id"],
            "filename": path.name,
            **details,
            "inference_verified": True,
            "inference_sample": inference,
        }, indent=2))
        return 0
    except Exception as error:
        print(f"Installation failed: {error}", file=sys.stderr)
        try:
            publish(status_payload("error", "Model installation or inference failed", message=str(error)))
        except Exception as status_error:
            print(f"Could not publish failure status: {status_error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
