"""
File storage for uploaded documents.

STORAGE_TYPE=s3     — AWS S3 (production).
STORAGE_TYPE=local  — a directory on disk (STORAGE_PATH, default ./storage).
                      For docker-compose, mount the same volume into the api
                      and worker containers.

Keys look like "uploads/<job_id>.pdf" in both modes.
"""

import os
import shutil

import boto3

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger("storage")

_s3_client = None


def _use_local() -> bool:
    return (settings.STORAGE_TYPE or "").lower() == "local"


def _local_path(key: str) -> str:
    root = os.path.abspath(settings.STORAGE_PATH or "./storage")
    path = os.path.abspath(os.path.join(root, key))
    if not path.startswith(root + os.sep):
        raise ValueError(f"Storage key escapes storage root: {key!r}")
    return path


def _get_s3():
    """Return the S3 client, initialised lazily so local-storage mode doesn't require AWS creds."""
    global _s3_client
    if _s3_client is None:
        _s3_client = boto3.client("s3", region_name=settings.S3_REGION)
    return _s3_client


def upload_file(local_path: str, s3_key: str) -> str:
    if _use_local():
        dest = _local_path(s3_key)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copyfile(local_path, dest)
        logger.info("stored %s at %s", local_path, dest)
        return s3_key
    _get_s3().upload_file(local_path, settings.S3_BUCKET, s3_key)
    logger.info("uploaded %s to s3://%s/%s", local_path, settings.S3_BUCKET, s3_key)
    return s3_key


def download_file(s3_key: str, local_path: str) -> str:
    if _use_local():
        src = _local_path(s3_key)
        if not os.path.exists(src):
            raise FileNotFoundError(f"Stored file missing: {s3_key}")
        shutil.copyfile(src, local_path)
        return local_path
    _get_s3().download_file(settings.S3_BUCKET, s3_key, local_path)
    logger.info("downloaded s3://%s/%s to %s", settings.S3_BUCKET, s3_key, local_path)
    return local_path


def delete_file(s3_key: str):
    if _use_local():
        path = _local_path(s3_key)
        if os.path.exists(path):
            os.remove(path)
        logger.info("deleted %s", path)
        return
    _get_s3().delete_object(Bucket=settings.S3_BUCKET, Key=s3_key)
    logger.info("deleted s3://%s/%s", settings.S3_BUCKET, s3_key)
