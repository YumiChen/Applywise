import boto3
import pytest
from moto import mock_aws

from app.config import Settings
from app.utils.storage import LocalStorage, S3Storage, StorageError


async def test_local_storage_roundtrip_and_traversal(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = LocalStorage(str(tmp_path))
    await store.put("users/u/resumes/a.pdf", b"data", "application/pdf")
    assert await store.get("users/u/resumes/a.pdf") == b"data"
    await store.delete("users/u/resumes/a.pdf")
    with pytest.raises(StorageError):
        await store.get("users/u/resumes/a.pdf")
    with pytest.raises(StorageError):
        await store.put("../../escape.txt", b"x", "text/plain")


async def test_s3_storage_roundtrip() -> None:
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="resumes")
        settings = Settings(
            app_secret="x",
            storage_backend="s3",
            s3_bucket="resumes",
            s3_region="us-east-1",
            s3_access_key_id="test",
            s3_secret_access_key="test",
        )
        store = S3Storage(settings)
        await store.put("users/u/a.pdf", b"pdf-bytes", "application/pdf")
        assert await store.get("users/u/a.pdf") == b"pdf-bytes"
        head = store.client.head_object(Bucket="resumes", Key="applywise/users/u/a.pdf")
        assert head["ServerSideEncryption"] == "AES256"
        await store.delete("users/u/a.pdf")
        with pytest.raises(StorageError):
            await store.get("users/u/a.pdf")
