"""Small REST client used only by the Actions worker's service-role identity."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from Scripts.runtime import supabase_config


class SupabaseClient:
    def __init__(self) -> None:
        self.base_url, self.key = supabase_config()

    def request(
        self,
        path: str,
        *,
        method: str = "GET",
        payload: Any = None,
        query: dict[str, str] | None = None,
        prefer: str | None = None,
    ) -> Any:
        url = f"{self.base_url}/{path.lstrip('/')}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {
            "apikey": self.key,
            "Authorization": f"Bearer {self.key}",
            "Accept": "application/json",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        if prefer:
            headers["Prefer"] = prefer
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                body = response.read()
                if not body:
                    return None
                return json.loads(body)
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"Supabase request failed (HTTP {error.code})") from None

    def publish_status(self, payload: dict[str, Any]) -> None:
        self.request(
            "/rest/v1/system_status",
            method="POST",
            payload=payload,
            prefer="resolution=merge-duplicates,return=minimal",
        )

    def delete_account_data(self, user_id: str) -> None:
        rows = self.request(
            "/rest/v1/workspace_files",
            query={"select": "storage_key", "user_id": f"eq.{user_id}"},
        )
        for row in rows or []:
            storage_key = str(row.get("storage_key", ""))
            if not storage_key.startswith(f"{user_id}/") or ".." in storage_key.split("/"):
                raise RuntimeError("Account workspace contains an invalid storage key")
            object_path = urllib.parse.quote(storage_key, safe="/")
            self._delete_endpoint(f"/storage/v1/object/high3-workspaces/{object_path}", ignore_missing=True)
        self._delete_endpoint(f"/auth/v1/admin/users/{urllib.parse.quote(user_id, safe='')}")

    def _delete_endpoint(self, path: str, *, ignore_missing: bool = False) -> None:
        request = urllib.request.Request(
            f"{self.base_url}/{path.lstrip('/')}",
            method="DELETE",
            headers={
                "apikey": self.key,
                "Authorization": f"Bearer {self.key}",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30):
                return
        except urllib.error.HTTPError as error:
            if ignore_missing and error.code == 404:
                return
            raise RuntimeError(f"Supabase deletion failed (HTTP {error.code})") from None
