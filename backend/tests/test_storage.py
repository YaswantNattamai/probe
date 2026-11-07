"""Storage backends: local disk and S3 (mocked with moto)."""

import uuid
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from app.services.storage import LocalStorage, S3Storage


async def test_local_storage_round_trip_and_traversal_guard(tmp_path: Path) -> None:
    store = LocalStorage(tmp_path)
    user = uuid.uuid4()
    key = await store.put(user, b"%PDF-1", ".pdf")
    assert key.startswith(f"{user}/") and await store.get(key) == b"%PDF-1"
    with pytest.raises(ValueError):
        await store.get("../../etc/passwd")
    await store.delete_user(user)
    assert not (tmp_path / str(user)).exists()


async def test_s3_storage_is_private_encrypted_and_per_user() -> None:
    with mock_aws():
        client = boto3.client("s3", region_name="ap-south-1")
        client.create_bucket(
            Bucket="probe-test", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"}
        )
        store = S3Storage("probe-test", "ap-south-1", client=client)
        alice, bob = uuid.uuid4(), uuid.uuid4()
        a1 = await store.put(alice, b"%PDF-alice", ".pdf")
        await store.put(alice, b"%PDF-alice-2", ".pdf")
        b1 = await store.put(bob, b"%PDF-bob", ".pdf")
        assert await store.get(a1) == b"%PDF-alice"
        head = client.head_object(Bucket="probe-test", Key=a1)
        assert head["ServerSideEncryption"] == "AES256"

        await store.delete_user(alice)
        remaining = [o["Key"] for o in client.list_objects_v2(Bucket="probe-test")["Contents"]]
        assert remaining == [b1]  # only Alice's files went
