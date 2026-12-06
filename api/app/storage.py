"""Object storage for proof-of-delivery photos (#16), behind `PhotoStore`.

The phone never sends a photo through the API. It asks for a presigned upload
(`POST /v1/driver/stops/{id}/photo-upload`), sends the JPEG straight to the store, and then
names the key when it completes the stop. The upload's policy allows one key, `image/jpeg`
only, at most `photo_max_bytes`, for `photo_upload_ttl_s`; on complete the API checks the object
again (`stat`), so a store that doesn't enforce policies still can't take anything else.

Keys are `pod/{org_id}/{stop_id}/{random}.jpg`: IDs only, never personal data, and a key names
the org and stop it belongs to (`photo_key_for`).

Implementations: `S3PhotoStore` (any S3-compatible store: SeaweedFS in docker-compose and CI,
S3 Mumbai in production) and `FakePhotoStore` (tests).
"""

from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol

from app.config import Settings

JPEG = "image/jpeg"
_KEY = re.compile(r"^pod/(?P<org>[0-9a-f-]{36})/(?P<stop>[0-9a-f-]{36})/[0-9a-f]{32}\.jpg$")


def new_photo_key(org_id: uuid.UUID, stop_id: uuid.UUID) -> str:
    return f"pod/{org_id}/{stop_id}/{uuid.uuid4().hex}.jpg"


def photo_key_for(key: str, org_id: uuid.UUID, stop_id: uuid.UUID) -> bool:
    """Whether `key` is a photo key of this org's stop (made by `new_photo_key`)."""
    m = _KEY.match(key)
    return bool(m) and m["org"] == str(org_id) and m["stop"] == str(stop_id)


@dataclass(frozen=True)
class PresignedUpload:
    """A multipart/form-data POST: send `fields` first, then the file as `file`."""

    url: str
    fields: dict[str, str]
    expires_at: datetime


@dataclass(frozen=True)
class StoredObject:
    size: int
    content_type: str | None


class StorageUnavailable(Exception):
    """The store couldn't be reached or refused our credentials (not: the object is missing)."""


class PhotoStore(Protocol):
    def presign_upload(
        self, key: str, *, max_bytes: int, ttl_s: int, now: datetime
    ) -> PresignedUpload: ...

    async def stat(self, key: str) -> StoredObject | None:
        """The object's size and type, or None if there's no such object."""
        ...

    def presign_get(self, key: str, *, ttl_s: int) -> str:
        """A link that shows the photo for `ttl_s` (the console's photo link)."""
        ...

    async def delete(self, keys: list[str]) -> set[str]:
        """Delete these objects (retention, app/driver/retention.py). Returns the keys that are
        gone now (deleted, or already missing); raises StorageUnavailable if the store can't
        be reached."""
        ...

    async def upload(self, key: str, data: bytes) -> None:
        """Store a JPEG from the server itself (the demo simulator's photos, #121; phones
        upload with a presigned POST)."""
        ...

    async def delete_prefix(self, prefix: str) -> int:
        """Delete every object whose key starts with `prefix` (the demo's nightly reset, #122:
        `pod/{org}/`). Returns how many were deleted."""
        ...


class S3PhotoStore:
    def __init__(self, settings: Settings) -> None:
        import boto3
        from botocore.config import Config

        self.bucket = settings.s3_bucket
        cfg = Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},  # SeaweedFS (no per-bucket hostnames)
            connect_timeout=3,
            read_timeout=5,
            retries={"max_attempts": 2},
        )

        def client(endpoint: str | None):
            return boto3.client(
                "s3",
                endpoint_url=endpoint,
                region_name=settings.s3_region,
                aws_access_key_id=settings.s3_access_key_id.get_secret_value(),
                aws_secret_access_key=settings.s3_secret_access_key.get_secret_value(),
                config=cfg,
            )

        self._client = client(settings.s3_endpoint_url)
        # Presigning makes no network call; this one only puts the phone-facing host in URLs.
        self._public = client(settings.s3_public_url) if settings.s3_public_url else self._client

    def presign_upload(
        self, key: str, *, max_bytes: int, ttl_s: int, now: datetime
    ) -> PresignedUpload:
        p = self._public.generate_presigned_post(
            self.bucket,
            key,
            Fields={"Content-Type": JPEG},
            Conditions=[{"Content-Type": JPEG}, ["content-length-range", 1, max_bytes]],
            ExpiresIn=ttl_s,
        )
        return PresignedUpload(p["url"], dict(p["fields"]), now + timedelta(seconds=ttl_s))

    def _head(self, key: str) -> StoredObject | None:
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            h = self._client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return None
            raise StorageUnavailable(str(e)) from e
        except BotoCoreError as e:
            raise StorageUnavailable(str(e)) from e
        return StoredObject(int(h["ContentLength"]), h.get("ContentType"))

    async def stat(self, key: str) -> StoredObject | None:
        return await asyncio.to_thread(self._head, key)

    def presign_get(self, key: str, *, ttl_s: int) -> str:
        return self._public.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": key}, ExpiresIn=ttl_s
        )

    def _delete(self, keys: list[str]) -> set[str]:
        from botocore.exceptions import BotoCoreError, ClientError

        gone: set[str] = set()
        for i in range(0, len(keys), 1000):  # DeleteObjects takes at most 1000 keys
            batch = keys[i : i + 1000]
            try:
                res = self._client.delete_objects(
                    Bucket=self.bucket,
                    Delete={"Objects": [{"Key": k} for k in batch], "Quiet": True},
                )
            except (BotoCoreError, ClientError) as e:
                raise StorageUnavailable(str(e)) from e
            failed = {e["Key"] for e in res.get("Errors", []) if e.get("Code") != "NoSuchKey"}
            gone |= set(batch) - failed
        return gone

    async def delete(self, keys: list[str]) -> set[str]:
        return await asyncio.to_thread(self._delete, keys) if keys else set()

    def _put(self, key: str, data: bytes) -> None:
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            self._client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=JPEG)
        except (BotoCoreError, ClientError) as e:
            raise StorageUnavailable(str(e)) from e

    async def upload(self, key: str, data: bytes) -> None:
        await asyncio.to_thread(self._put, key, data)

    def _keys(self, prefix: str) -> list[str]:
        from botocore.exceptions import BotoCoreError, ClientError

        keys: list[str] = []
        try:
            pages = self._client.get_paginator("list_objects_v2").paginate(
                Bucket=self.bucket, Prefix=prefix
            )
            for page in pages:
                keys += [o["Key"] for o in page.get("Contents", [])]
        except (BotoCoreError, ClientError) as e:
            raise StorageUnavailable(str(e)) from e
        return keys

    async def delete_prefix(self, prefix: str) -> int:
        if not prefix:
            raise ValueError("refusing to delete the whole bucket")
        keys = await asyncio.to_thread(self._keys, prefix)
        return len(await self.delete(keys))

    def ensure_bucket(self) -> bool:
        """Create the bucket if it doesn't exist (dev and CI; `app.cli storage-bootstrap`).
        True if it was created."""
        from botocore.exceptions import ClientError

        try:
            self._client.head_bucket(Bucket=self.bucket)
            return False
        except ClientError:
            self._client.create_bucket(Bucket=self.bucket)
            return True


@dataclass
class FakePhotoStore:
    """In memory, for tests: `put` stands in for the phone's upload."""

    objects: dict[str, StoredObject] = field(default_factory=dict)
    presigned: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    undeletable: set[str] = field(default_factory=set)  # the store refuses to delete these
    down: bool = False

    def presign_upload(
        self, key: str, *, max_bytes: int, ttl_s: int, now: datetime
    ) -> PresignedUpload:
        self.presigned.append(key)
        fields = {"key": key, "Content-Type": JPEG, "policy": f"max={max_bytes}"}
        return PresignedUpload("http://fake-store/pod", fields, now + timedelta(seconds=ttl_s))

    def put(self, key: str, size: int = 200_000, content_type: str | None = JPEG) -> None:
        self.objects[key] = StoredObject(size, content_type)

    def presign_get(self, key: str, *, ttl_s: int) -> str:
        return f"http://fake-store/pod/{key}?ttl={ttl_s}"

    async def upload(self, key: str, data: bytes) -> None:
        if self.down:
            raise StorageUnavailable("fake store is down")
        self.put(key, len(data))

    async def stat(self, key: str) -> StoredObject | None:
        if self.down:
            raise StorageUnavailable("fake store is down")
        return self.objects.get(key)

    async def delete(self, keys: list[str]) -> set[str]:
        if self.down:
            raise StorageUnavailable("fake store is down")
        gone = set(keys) - self.undeletable
        for k in gone:
            self.objects.pop(k, None)
        self.deleted.extend(sorted(gone))
        return gone

    async def delete_prefix(self, prefix: str) -> int:
        if not prefix:
            raise ValueError("refusing to delete the whole bucket")
        return len(await self.delete([k for k in self.objects if k.startswith(prefix)]))


def create_photo_store(settings: Settings) -> PhotoStore:
    return S3PhotoStore(settings)
