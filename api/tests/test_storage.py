"""Object storage for delivery photos (#16): keys, presigned uploads, and (integration) a real
S3-compatible store (SeaweedFS from docker-compose; a container in CI)."""

import base64
import json
import os
import uuid
from datetime import UTC, datetime

import httpx
import pytest

from app.config import load_settings
from app.storage import JPEG, S3PhotoStore, new_photo_key, photo_key_for
from tests.conftest import _reachable

ORG, STOP = uuid.uuid4(), uuid.uuid4()
NOW = datetime(2026, 11, 23, 12, tzinfo=UTC)


def test_keys_name_their_org_and_stop_and_nothing_else() -> None:
    key = new_photo_key(ORG, STOP)
    assert key.startswith(f"pod/{ORG}/{STOP}/") and key.endswith(".jpg")
    assert photo_key_for(key, ORG, STOP)
    assert not photo_key_for(key, uuid.uuid4(), STOP)
    assert not photo_key_for(key, ORG, uuid.uuid4())
    for bad in (key + "x", key.replace(".jpg", ".png"), f"pod/{ORG}/{STOP}/../x.jpg", ""):
        assert not photo_key_for(bad, ORG, STOP)


def test_a_presigned_upload_allows_one_small_jpeg() -> None:
    settings = load_settings(app_env="test", s3_public_url="http://10.0.0.5:8333")
    up = S3PhotoStore(settings).presign_upload(
        "pod/a.jpg", max_bytes=1024 * 1024, ttl_s=600, now=NOW
    )
    assert up.url == "http://10.0.0.5:8333/routewise-pod"  # the phone-facing host
    policy = json.loads(base64.b64decode(up.fields["policy"]))
    conditions = policy["conditions"]
    assert {"key": "pod/a.jpg"} in conditions
    assert {"Content-Type": JPEG} in conditions
    assert ["content-length-range", 1, 1024 * 1024] in conditions
    assert up.fields["Content-Type"] == JPEG
    assert up.expires_at == datetime(2026, 11, 23, 12, 10, tzinfo=UTC)


# ------------------------------------------------------------------ a real store


@pytest.fixture(scope="module")
def store() -> S3PhotoStore:
    settings = load_settings(app_env="test")
    if not _reachable(settings.s3_endpoint_url or "", 8333):
        message = f"object storage not reachable at {settings.s3_endpoint_url}"
        if os.environ.get("REQUIRE_INTEGRATION") == "1":
            pytest.fail(message)
        pytest.skip(message)
    s = S3PhotoStore(settings)
    s.ensure_bucket()
    return s


def _upload(store: S3PhotoStore, key: str, body: bytes, content_type: str = JPEG, *,
            policy_key: str | None = None) -> int:  # fmt: skip
    up = store.presign_upload(policy_key or key, max_bytes=1024 * 1024, ttl_s=600, now=NOW)
    fields = {**up.fields, "Content-Type": content_type, "key": key}
    res = httpx.post(up.url, data=fields, files={"file": ("p.jpg", body, content_type)})
    return res.status_code


@pytest.mark.integration
def test_the_store_takes_the_photo_and_reports_it(store) -> None:
    key = new_photo_key(ORG, STOP)
    assert store_stat(store, key) is None
    assert _upload(store, key, b"\xff\xd8" + b"x" * 5000) in (200, 201, 204)
    found = store_stat(store, key)
    assert found is not None and found.size == 5002 and found.content_type == JPEG


@pytest.mark.integration
@pytest.mark.parametrize(
    ("body", "content_type", "other_key"),
    [
        (b"x" * (1024 * 1024 + 1), JPEG, False),  # too big
        (b"x" * 100, "image/png", False),  # not a JPEG
        (b"x" * 100, JPEG, True),  # a key the policy wasn't signed for
    ],
)
def test_the_store_refuses_anything_else(store, body, content_type, other_key) -> None:
    key = new_photo_key(ORG, STOP)
    signed_for = new_photo_key(ORG, STOP) if other_key else None
    assert _upload(store, key, body, content_type, policy_key=signed_for) >= 300
    assert store_stat(store, key) is None


def store_stat(store: S3PhotoStore, key: str):
    import asyncio

    return asyncio.run(store.stat(key))


# ------------------------------------------------------------------ who can read a photo


def _stored(store: S3PhotoStore) -> str:
    key = new_photo_key(ORG, STOP)
    assert _upload(store, key, b"\xff\xd8" + b"x" * 1000) in (200, 201, 204)
    return key


@pytest.mark.integration
def test_a_photo_is_readable_only_through_a_signed_link_until_it_expires(store) -> None:
    import time

    key = _stored(store)
    base = store._client.meta.endpoint_url.rstrip("/")
    signed = store._client.generate_presigned_url(
        "get_object", Params={"Bucket": store.bucket, "Key": key}, ExpiresIn=2
    )
    assert httpx.get(signed).status_code == 200
    # Without a signature, the object and the bucket listing are refused: nothing is public.
    assert httpx.get(f"{base}/{store.bucket}/{key}").status_code == 403
    assert httpx.get(f"{base}/{store.bucket}?list-type=2").status_code == 403
    # A signature is for its own key only.
    other = signed.replace(key, new_photo_key(ORG, STOP))
    assert httpx.get(other).status_code == 403
    time.sleep(3)
    expired = httpx.get(signed)
    assert expired.status_code == 403 and "expired" in expired.text.lower()


@pytest.mark.integration
def test_retention_deletes_from_the_store(store) -> None:
    import asyncio

    key = _stored(store)
    missing = new_photo_key(ORG, STOP)  # already gone counts as deleted
    assert asyncio.run(store.delete([key, missing])) == {key, missing}
    assert store_stat(store, key) is None
    assert asyncio.run(store.delete([])) == set()


@pytest.mark.integration
def test_delete_prefix_clears_one_org_and_leaves_the_rest(store) -> None:
    """#122: the demo's nightly reset deletes its org's photos, never another org's."""
    import asyncio
    import uuid

    org = uuid.uuid4()
    mine = [new_photo_key(org, uuid.uuid4()) for _ in range(3)]
    for key in mine:
        assert _upload(store, key, b"\xff\xd8" + b"x" * 100) in (200, 201, 204)
    theirs = _stored(store)
    assert asyncio.run(store.delete_prefix(f"pod/{org}/")) == 3
    assert [store_stat(store, k) for k in mine] == [None, None, None]
    assert store_stat(store, theirs) is not None
    assert asyncio.run(store.delete_prefix(f"pod/{org}/")) == 0
    with pytest.raises(ValueError):
        asyncio.run(store.delete_prefix(""))
