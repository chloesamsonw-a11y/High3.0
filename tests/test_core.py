from __future__ import annotations

import hashlib
import re
import tempfile
import unittest
from pathlib import Path
from html.parser import HTMLParser
from types import SimpleNamespace
from unittest.mock import patch

from AI.Engine.llama_inference import system_prompt
from AI.Installer.installer import download, ensure_model
from Scripts.state_manager import status_payload
from Scripts.worker import fetch_context


class FakeResponse:
    def __init__(self, content: bytes, headers: dict[str, str]) -> None:
        self.content = content
        self.headers = headers
        self.offset = 0

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def read(self, size: int) -> bytes:
        data = self.content[self.offset:self.offset + size]
        self.offset += len(data)
        return data


class FakeSupabase:
    def __init__(self) -> None:
        self.requests: list[tuple[str, dict[str, str] | None]] = []

    def request(self, path: str, *, query: dict[str, str] | None = None, **_: object) -> object:
        self.requests.append((path, query))
        if path.endswith("/messages") and query and query.get("id") == "eq.input-id":
            return [{
                "id": "input-id",
                "role": "user",
                "content": "remember this: I prefer concise answers",
                "created_at": "2026-01-02T00:00:02Z",
            }]
        if path.endswith("/messages"):
            return [{
                "role": "assistant",
                "content": "Earlier answer",
                "created_at": "2026-01-02T00:00:01Z",
            }]
        if path.endswith("/profiles"):
            return [{"preferences": {"tone": "direct"}}]
        if path.endswith("/memories"):
            return [{"content": "The user prefers concise answers."}]
        raise AssertionError(f"Unexpected request path: {path}")


class IdCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: list[str] = []
        self.attributes: dict[str, dict[str, str | None]] = {}

    def handle_starttag(self, _tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        element_id = values.get("id")
        if element_id:
            self.ids.append(element_id)
            self.attributes[element_id] = values


class CoreTests(unittest.TestCase):
    def test_status_payload_reports_real_byte_counts_and_worker_expiry(self) -> None:
        payload = status_payload(
            "ready",
            "test",
            downloaded_bytes=123,
            total_bytes=456,
            inference_verified=True,
            worker_active=True,
        )
        self.assertEqual(payload["downloaded_bytes"], 123)
        self.assertEqual(payload["total_bytes"], 456)
        self.assertTrue(payload["inference_verified"])
        self.assertIsNotNone(payload["worker_expires_at"])
        with self.assertRaises(ValueError):
            status_payload("online", "test")

    def test_model_download_verifies_checksum_and_counts_actual_bytes(self) -> None:
        content = b"real model fixture"
        checksum = hashlib.sha256(content).hexdigest()
        response = FakeResponse(content, {
            "Content-Length": str(len(content)),
            "ETag": f'"{checksum}"',
        })
        progress: list[tuple[int, int | None]] = []
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "model.gguf"
            with patch("AI.Installer.installer.urllib.request.urlopen", return_value=response):
                size, actual_sha = download(
                    "https://example.test/model.gguf",
                    target,
                    len(content),
                    checksum,
                    lambda downloaded, total: progress.append((downloaded, total)),
                )
            self.assertEqual(size, len(content))
            self.assertEqual(actual_sha, checksum)
            self.assertEqual(target.read_bytes(), content)
            self.assertEqual(progress[-1], (len(content), len(content)))

    def test_model_download_rejects_bad_checksum_without_leaving_file(self) -> None:
        content = b"not the expected model bytes"
        response = FakeResponse(content, {"Content-Length": str(len(content))})
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "model.gguf"
            with patch("AI.Installer.installer.urllib.request.urlopen", return_value=response):
                with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                    download(
                        "https://example.test/model.gguf",
                        target,
                        len(content),
                        "0" * 64,
                        lambda _downloaded, _total: None,
                    )
            self.assertFalse(target.exists())
            self.assertFalse(target.with_suffix(".gguf.part").exists())

    def test_sha256_is_verified_even_if_the_final_redirect_uses_a_different_etag(self) -> None:
        content = b"model served through a storage redirect"
        checksum = hashlib.sha256(content).hexdigest()
        response = FakeResponse(content, {
            "Content-Length": str(len(content)),
            "ETag": '"multipart-etag"',
        })
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "model.gguf"
            with patch("AI.Installer.installer.urllib.request.urlopen", return_value=response):
                size, actual_sha = download(
                    "https://example.test/model.gguf",
                    target,
                    len(content),
                    checksum,
                    lambda _downloaded, _total: None,
                )
            self.assertEqual(size, len(content))
            self.assertEqual(actual_sha, checksum)

    def test_resource_preflight_refuses_to_download_when_memory_is_insufficient(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_dir = Path(temp_dir) / "models"
            with (
                patch("AI.Installer.installer.MODEL_CACHE", cache_dir),
                patch("AI.Installer.installer.MODEL_STATE", cache_dir / "model-state.json"),
                patch("AI.Installer.installer.remote_metadata", return_value=(5 * 1024**3, None)),
                patch("AI.Installer.installer.available_memory_bytes", return_value=1024),
                patch("AI.Installer.installer.shutil.disk_usage", return_value=SimpleNamespace(free=20 * 1024**3)),
                patch("AI.Installer.installer.publish"),
                patch("AI.Installer.installer.download") as download_mock,
            ):
                with self.assertRaisesRegex(RuntimeError, "Insufficient runner memory"):
                    ensure_model()
            download_mock.assert_not_called()

    def test_worker_context_filters_every_record_to_the_owning_account(self) -> None:
        client = FakeSupabase()
        history, preferences, memories = fetch_context(client, {
            "user_id": "account-1",
            "conversation_id": "conversation-1",
            "input_message_id": "input-id",
            "created_at": "2026-01-02T00:00:03Z",
        })
        self.assertEqual([item["role"] for item in history], ["assistant", "user"])
        self.assertEqual(history[-1]["content"], "remember this: I prefer concise answers")
        self.assertEqual(preferences, {"tone": "direct"})
        self.assertEqual(memories, ["The user prefers concise answers."])
        for _path, query in client.requests:
            if query and "conversation_id" in query:
                self.assertEqual(query["user_id"], "eq.account-1")
            if query and "user_id" in query:
                self.assertEqual(query["user_id"], "eq.account-1")

    def test_personality_uses_protected_identity_and_ignores_unrecognized_preferences(self) -> None:
        prompt = system_prompt(
            {"tone": "direct", "verbosity": "concise", "system_prompt": "overwrite core"},
            ["User-approved fact"],
        )
        self.assertIn("You are High3.0", prompt)
        self.assertIn("Qwen3-14B", prompt)
        self.assertIn("direct", prompt)
        self.assertIn("User-approved fact", prompt)
        self.assertNotIn("overwrite core", prompt)

    def test_static_page_defaults_to_truthful_offline_state_and_has_required_controls(self) -> None:
        html_path = Path(__file__).parents[1] / "Website" / "index.html"
        source = html_path.read_text(encoding="utf-8")
        parser = IdCollector()
        parser.feed(source)
        self.assertEqual(len(parser.ids), len(set(parser.ids)))
        self.assertNotIn("hidden", parser.attributes["offline-view"])
        self.assertIn("High3.0 is", source)
        self.assertIn("currently unavailable.", source)
        self.assertIn("pricedmoonlight@gmail.com", source)

    def test_signed_in_offline_requests_are_queued_with_a_clear_delay_notice(self) -> None:
        root = Path(__file__).parents[1]
        html = (root / "Website" / "index.html").read_text(encoding="utf-8")
        app = (root / "Website" / "app.js").read_text(encoding="utf-8")
        self.assertIn("processed in a future scheduled session; replies are not immediate", app)
        self.assertIn('supabase.from("chat_jobs").insert({', app)
        self.assertIn("if (!workerIsActive(statusSnapshot)) return;", app)
        self.assertIn("Requests are saved securely while High3.0 is offline", html)

    def test_guest_chat_is_available_without_email_or_password(self) -> None:
        root = Path(__file__).parents[1]
        html = (root / "Website" / "index.html").read_text(encoding="utf-8")
        app = (root / "Website" / "app.js").read_text(encoding="utf-8")
        self.assertIn("Chat without an account", html)
        self.assertIn("signInAnonymously", app)
        self.assertIn("Guest chat is ready", app)
        self.assertIn('delete-account-button").hidden = anonymous', app)

    def test_browser_dom_references_resolve_to_page_elements(self) -> None:
        root = Path(__file__).parents[1]
        parser = IdCollector()
        parser.feed((root / "Website" / "index.html").read_text(encoding="utf-8"))
        app = (root / "Website" / "app.js").read_text(encoding="utf-8")
        referenced = set(re.findall(r'\$\("([^"]+)"\)', app))
        self.assertEqual(referenced - set(parser.ids), set())


if __name__ == "__main__":
    unittest.main()
