"""Private document object storage abstraction (Local dev, Supabase Storage, Vercel Blob)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

import httpx

from backend.app.config import Settings, get_settings


@dataclass
class SignedUploadTarget:
    storage_key: str
    upload_url: str
    method: str
    headers: dict[str, str]
    provider: str


class StorageProvider(Protocol):
    provider_name: str

    def put_bytes(self, storage_key: str, data: bytes, content_type: str) -> None: ...
    def get_bytes(self, storage_key: str) -> bytes: ...
    def delete_object(self, storage_key: str) -> None: ...
    def create_signed_upload(
        self, storage_key: str, content_type: str, expires_seconds: int = 300
    ) -> SignedUploadTarget | None: ...
    def create_signed_download_url(
        self, storage_key: str, expires_seconds: int = 120
    ) -> str | None: ...


class LocalStorageProvider:
    """Local filesystem storage for development and automated tests ONLY."""

    provider_name = "local"

    def __init__(self, base_dir: str) -> None:
        self.base_path = Path(base_dir).resolve()
        self.base_path.mkdir(parents=True, exist_ok=True)

    def _safe_path(self, storage_key: str) -> Path:
        clean = storage_key.lstrip("/").replace("..", "")
        target = (self.base_path / clean).resolve()
        if not str(target).startswith(str(self.base_path)):
            raise ValueError("Invalid storage key path traversal attempt")
        return target

    def put_bytes(self, storage_key: str, data: bytes, content_type: str) -> None:
        target = self._safe_path(storage_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def get_bytes(self, storage_key: str) -> bytes:
        target = self._safe_path(storage_key)
        if not target.exists():
            raise FileNotFoundError(f"Stored source file missing: {storage_key}")
        return target.read_bytes()

    def delete_object(self, storage_key: str) -> None:
        target = self._safe_path(storage_key)
        if target.exists():
            target.unlink()

    def create_signed_upload(
        self, storage_key: str, content_type: str, expires_seconds: int = 300
    ) -> SignedUploadTarget | None:
        return None

    def create_signed_download_url(
        self, storage_key: str, expires_seconds: int = 120
    ) -> str | None:
        return None


class SupabaseStorageProvider:
    """Private Supabase Storage bucket integration using short-lived signed URLs."""

    provider_name = "supabase"

    def __init__(self, supabase_url: str, service_role_key: str, bucket: str) -> None:
        self.base_url = supabase_url.rstrip("/")
        self.service_key = service_role_key
        self.bucket = bucket
        self._headers = {
            "Authorization": f"Bearer {self.service_key}",
            "apikey": self.service_key,
        }

    def put_bytes(self, storage_key: str, data: bytes, content_type: str) -> None:
        url = f"{self.base_url}/storage/v1/object/{self.bucket}/{quote(storage_key)}"
        headers = {**self._headers, "Content-Type": content_type, "x-upsert": "true"}
        resp = httpx.post(url, content=data, headers=headers, timeout=30.0)
        resp.raise_for_status()

    def get_bytes(self, storage_key: str) -> bytes:
        url = f"{self.base_url}/storage/v1/object/authenticated/{self.bucket}/{quote(storage_key)}"
        resp = httpx.get(url, headers=self._headers, timeout=30.0)
        if resp.status_code == 404:
            raise FileNotFoundError(f"Stored object not found: {storage_key}")
        resp.raise_for_status()
        return resp.content

    def delete_object(self, storage_key: str) -> None:
        url = f"{self.base_url}/storage/v1/object/{self.bucket}"
        resp = httpx.request(
            "DELETE", url, json={"prefixes": [storage_key]}, headers=self._headers, timeout=20.0
        )
        if resp.status_code not in (200, 204, 404):
            resp.raise_for_status()

    def create_signed_upload(
        self, storage_key: str, content_type: str, expires_seconds: int = 300
    ) -> SignedUploadTarget | None:
        url = f"{self.base_url}/storage/v1/object/upload/sign/{self.bucket}/{quote(storage_key)}"
        resp = httpx.post(url, headers=self._headers, json={}, timeout=15.0)
        resp.raise_for_status()
        payload = resp.json()
        signed_path = payload.get("url") or ""
        full_url = signed_path if signed_path.startswith("http") else f"{self.base_url}/storage/v1{signed_path}"
        return SignedUploadTarget(
            storage_key=storage_key,
            upload_url=full_url,
            method="PUT",
            headers={"Content-Type": content_type},
            provider=self.provider_name,
        )

    def create_signed_download_url(
        self, storage_key: str, expires_seconds: int = 120
    ) -> str | None:
        url = f"{self.base_url}/storage/v1/object/sign/{self.bucket}/{quote(storage_key)}"
        resp = httpx.post(
            url, headers=self._headers, json={"expiresIn": expires_seconds}, timeout=15.0
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        signed_path = resp.json().get("signedURL") or ""
        if not signed_path:
            return None
        return signed_path if signed_path.startswith("http") else f"{self.base_url}/storage/v1{signed_path}"


class VercelBlobStorageProvider:
    """Private Vercel Blob REST integration (v12 private store API)."""

    provider_name = "vercel_blob"
    api_base = "https://blob.vercel-storage.com"

    def __init__(self, rw_token: str, transport: httpx.BaseTransport | None = None) -> None:
        self.rw_token = rw_token.strip()
        parts = self.rw_token.split("_")
        if len(parts) < 5 or not parts[3]:
            raise ValueError("Invalid BLOB_READ_WRITE_TOKEN format for Vercel Blob")
        self.store_id = parts[3].lower()
        self._transport = transport

    def _client(self, timeout: float = 30.0) -> httpx.Client:
        if self._transport is not None:
            return httpx.Client(transport=self._transport, timeout=timeout)
        return httpx.Client(timeout=timeout)

    @staticmethod
    def _clean_key(storage_key: str) -> str:
        clean = storage_key.lstrip("/")
        if not clean or ".." in clean.split("/"):
            raise ValueError("Invalid storage key")
        return clean

    def _delivery_url(self, storage_key: str) -> str:
        clean = self._clean_key(storage_key)
        return f"https://{self.store_id}.private.blob.vercel-storage.com/{quote(clean, safe='/')}"

    def put_bytes(self, storage_key: str, data: bytes, content_type: str) -> None:
        clean = self._clean_key(storage_key)
        headers = {
            "authorization": f"Bearer {self.rw_token}",
            "x-api-version": "12",
            "x-vercel-blob-access": "private",
            "x-content-type": content_type,
            "x-allow-overwrite": "1",
            "x-add-random-suffix": "0",
        }
        with self._client(timeout=30.0) as client:
            resp = client.put(self.api_base, params={"pathname": clean}, content=data, headers=headers)
            resp.raise_for_status()

    def get_bytes(self, storage_key: str) -> bytes:
        url = self._delivery_url(storage_key)
        headers = {"authorization": f"Bearer {self.rw_token}", "x-api-version": "12"}
        with self._client(timeout=30.0) as client:
            resp = client.get(url, headers=headers, follow_redirects=True)
            if resp.status_code == 404:
                raise FileNotFoundError(f"Blob not found: {storage_key}")
            resp.raise_for_status()
            return resp.content

    def delete_object(self, storage_key: str) -> None:
        url = f"{self.api_base}/delete"
        headers = {
            "authorization": f"Bearer {self.rw_token}",
            "x-api-version": "12",
            "content-type": "application/json",
        }
        delivery_url = self._delivery_url(storage_key)
        with self._client(timeout=20.0) as client:
            resp = client.post(url, json={"urls": [delivery_url]}, headers=headers)
            if resp.status_code not in (200, 204, 404):
                resp.raise_for_status()

    def create_signed_upload(
        self, storage_key: str, content_type: str, expires_seconds: int = 300
    ) -> SignedUploadTarget | None:
        return None

    def create_signed_download_url(
        self, storage_key: str, expires_seconds: int = 120
    ) -> str | None:
        # Private Vercel Blob reads are proxied through authorized FastAPI endpoint
        return None


def get_storage_provider(settings: Settings | None = None) -> StorageProvider:
    cfg = settings or get_settings()
    backend = cfg.storage_backend.lower()
    if backend == "supabase" and cfg.supabase_url and cfg.supabase_service_role_key:
        return SupabaseStorageProvider(
            cfg.supabase_url, cfg.supabase_service_role_key, cfg.supabase_storage_bucket
        )
    if backend == "vercel_blob" and cfg.blob_read_write_token:
        return VercelBlobStorageProvider(cfg.blob_read_write_token)
    if cfg.is_production:
        raise RuntimeError(
            "Local disk storage is forbidden in production. Configure Supabase Storage or Vercel Blob."
        )
    return LocalStorageProvider(cfg.local_storage_dir)


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
