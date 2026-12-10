# -*- coding: utf-8 -*-
"""Artifact sink: push generated artifacts to user-owned object storage.

Route 1 of the hosted-deployment design: the container stays stateless —
task artifacts (presentation.html, bundle zip, story mp4s) are uploaded to
an S3-compatible bucket right after generation, and presigned download URLs
are stored in the task meta so the user can fetch them without the hosting
container keeping any durable copy.

Enable by setting all of:
  PPTVS_S3_ENDPOINT   e.g. https://<account>.r2.cloudflarestorage.com
  PPTVS_S3_BUCKET     bucket name
  PPTVS_S3_ACCESS_KEY / PPTVS_S3_SECRET_KEY
Optional:
  PPTVS_S3_REGION     (default "auto"; R2 uses "auto")
  PPTVS_S3_PREFIX     key prefix (default "pptquiz")
  PPTVS_S3_PRESIGN_EXPIRES  presigned URL lifetime in seconds (max 604800)

boto3 is an optional dependency; when it is missing the sink quietly
degrades to the previous local-only behavior.
"""
import os
from pathlib import Path

try:
    import boto3
    from botocore.client import Config as _BotoConfig
except ImportError:  # optional dependency
    boto3 = None
    _BotoConfig = None

_MIME = {
    ".html": "text/html; charset=utf-8",
    ".zip": "application/zip",
    ".mp4": "video/mp4",
    ".txt": "text/plain; charset=utf-8",
    ".json": "application/json",
}

_MAX_PRESIGN = 7 * 24 * 3600  # S3 presign cap (also the R2 cap)


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def s3_endpoint() -> str:
    return _env("PPTVS_S3_ENDPOINT").rstrip("/")


def s3_bucket() -> str:
    return _env("PPTVS_S3_BUCKET")


def s3_access_key() -> str:
    return _env("PPTVS_S3_ACCESS_KEY")


def s3_secret_key() -> str:
    return _env("PPTVS_S3_SECRET_KEY")


def s3_region() -> str:
    return _env("PPTVS_S3_REGION", "auto")


def s3_prefix() -> str:
    return _env("PPTVS_S3_PREFIX", "pptquiz").strip("/")


def presign_expires() -> int:
    try:
        value = int(_env("PPTVS_S3_PRESIGN_EXPIRES", "604800"))
    except ValueError:
        value = 604800
    return max(60, min(_MAX_PRESIGN, value))


def enabled() -> bool:
    """True when endpoint/bucket/credentials are all configured."""
    return bool(s3_endpoint() and s3_bucket() and s3_access_key()
                and s3_secret_key())


def _client():
    return boto3.client(
        "s3",
        endpoint_url=s3_endpoint(),
        aws_access_key_id=s3_access_key(),
        aws_secret_access_key=s3_secret_key(),
        region_name=s3_region(),
        config=_BotoConfig(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def _mime(name: str) -> str:
    return _MIME.get(Path(name).suffix.lower(), "application/octet-stream")


def _collect_files(task_dir: Path, stories) -> list:
    """Artifacts worth pushing: html, bundle zip, story mp4s, guide text."""
    wanted = []
    presentation = task_dir / "presentation.html"
    if presentation.exists():
        wanted.append(presentation)
    bundle = task_dir / "presentation_bundle.zip"
    if bundle.exists():
        wanted.append(bundle)
    for story in stories or []:
        name = story.get("video_file", "")
        path = task_dir / name if name else None
        if path and path.exists():
            wanted.append(path)
    guide = task_dir / "使用说明.txt"
    if guide.exists():
        wanted.append(guide)
    return wanted


def upload_task(task_dir, task_id: str, scope: str = "", stories=None) -> dict:
    """Upload this task's artifacts and return presigned URLs.

    Returns None when the sink is disabled or boto3 is unavailable; raises
    nothing — callers treat a None/short result as "keep local behavior".
    Per-file failures are recorded in the result under "errors".
    """
    if not enabled():
        return None
    if boto3 is None:
        return {"error": "boto3 未安装，产物仅保留在本地"}
    files = _collect_files(Path(task_dir), stories)
    if not files:
        return None

    prefix = "/".join(p for p in (s3_prefix(), scope.strip("/"), task_id) if p)
    client = _client()
    bucket = s3_bucket()
    result = {
        "provider": "s3",
        "endpoint": s3_endpoint(),
        "bucket": bucket,
        "expires_in": presign_expires(),
        "files": {},
        "errors": {},
    }
    for path in files:
        key = "%s/%s" % (prefix, path.name)
        try:
            with path.open("rb") as handle:
                client.put_object(
                    Bucket=bucket, Key=key, Body=handle,
                    ContentType=_mime(path.name),
                )
            url = client.generate_presigned_url(
                "get_object",
                Params={"Bucket": bucket, "Key": key},
                ExpiresIn=presign_expires(),
            )
            result["files"][path.name] = {"key": key, "url": url,
                                          "size": path.stat().st_size}
        except Exception as exc:  # noqa: BLE001 - report per-file
            result["errors"][path.name] = "%s: %s" % (type(exc).__name__, exc)
    return result


def status() -> dict:
    """Diagnostic info for /health-style output."""
    return {
        "enabled": enabled(),
        "boto3": boto3 is not None,
        "endpoint": s3_endpoint(),
        "bucket": s3_bucket() if enabled() else "",
        "prefix": s3_prefix(),
        "presign_expires": presign_expires(),
    }
