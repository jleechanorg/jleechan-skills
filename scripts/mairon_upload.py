"""Validate and stage one private Mairon chat attachment."""

from __future__ import annotations

import base64
import binascii
import hashlib
import mimetypes
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

MAX_ATTACHMENT_BYTES = 32 * 1024 * 1024
# Owner request: support up to 20 attachments; this is the per-message ceiling.
MAX_ATTACHMENTS = 20
LEGACY_MULTI_ATTACHMENT_LIMIT = 10
MAX_ENCODED_BYTES = 4 * ((MAX_ATTACHMENT_BYTES + 2) // 3)
_FILENAME = re.compile(r"^[^/\\\x00-\x1f\x7f]{1,255}$")
_KINDS = {"image", "video", "file"}


class UploadError(ValueError):
    """An attachment cannot be safely accepted."""


@dataclass(frozen=True)
class Upload:
    name: str
    kind: str
    data: bytes = field(repr=False)
    sha256: str
    mime: str

    @property
    def encoded(self) -> str:
        return base64.b64encode(self.data).decode("ascii")


def decode_attachment(value: object) -> Upload:
    """Validate an API attachment and keep its bytes out of representations."""
    if not isinstance(value, dict):
        raise UploadError("attachment must be an object")
    name = value.get("name")
    kind = value.get("kind")
    encoded = value.get("data")
    if (
        not isinstance(name, str)
        or not _FILENAME.fullmatch(name)
        or name in (".", "..")
        or name.endswith((" ", "."))
    ):
        raise UploadError("attachment filename is invalid")
    if not isinstance(kind, str) or kind not in _KINDS:
        raise UploadError("attachment kind is invalid")
    if (
        not isinstance(encoded, str)
        or not encoded
        or len(encoded) > MAX_ENCODED_BYTES
        or not encoded.isascii()
    ):
        raise UploadError("attachment data is invalid or too large")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise UploadError("attachment data is invalid") from exc
    if not data or len(data) > MAX_ATTACHMENT_BYTES:
        raise UploadError("attachment data is invalid or too large")
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    if kind == "image" and not mime.startswith("image/"):
        raise UploadError("image attachment needs an image filename")
    if kind == "video" and not mime.startswith("video/"):
        raise UploadError("video attachment needs a video filename")
    return Upload(name, kind, data, hashlib.sha256(data).hexdigest(), mime)


def decode_attachments(values: object) -> list[Upload]:
    """Validate one logical message's ordered attachment list and aggregate size."""
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_ATTACHMENTS:
        raise UploadError(f"attachments must contain between 1 and {MAX_ATTACHMENTS} items")
    uploads = [decode_attachment(value) for value in values]
    if sum(len(upload.data) for upload in uploads) > MAX_ATTACHMENT_BYTES:
        raise UploadError("combined attachment data exceeds 32 MiB")
    return uploads


def upload_signature(uploads: list[Upload]):
    if not uploads:
        return None
    parts = [[upload.name, upload.kind, upload.sha256] for upload in uploads]
    return parts[0] if len(parts) == 1 else parts


@contextmanager
def private_file(state: str | os.PathLike[str], upload: Upload):
    """Yield a mode-0600 file under a unique mode-0700 directory, then remove it."""
    root = Path(state)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix=".mairon-upload-", dir=root))
    os.chmod(directory, 0o700)
    path = directory / upload.name
    descriptor = None
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(path, flags, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = None
            stream.write(upload.data)
            stream.flush()
            os.fsync(stream.fileno())
        yield path
    finally:
        if descriptor is not None:
            os.close(descriptor)
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        try:
            directory.rmdir()
        except OSError:
            pass


def supports_attachments(ping_response: object) -> bool:
    """Accept only an explicit positive capability from a remote lane."""
    return isinstance(ping_response, dict) and ping_response.get("attachments") is True


def supports_multiple_attachments(ping_response: object) -> bool:
    return (
        isinstance(ping_response, dict)
        and ping_response.get("attachments") is True
        and ping_response.get("multiple_attachments") is True
    )


# Owner request: up to 20 attachments on a capable route; decode the
# advertised HTTPS cap and retain legacy limits otherwise.
def attachment_limit(ping_response: object, *, https: bool) -> int:
    if not isinstance(ping_response, dict) or not supports_attachments(ping_response):
        return 0
    if not supports_multiple_attachments(ping_response):
        return 1
    if not https or "max_attachments" not in ping_response:
        return LEGACY_MULTI_ATTACHMENT_LIMIT
    limit = ping_response["max_attachments"]
    if type(limit) is not int or not 1 <= limit <= MAX_ATTACHMENTS:
        return 1
    if limit > LEGACY_MULTI_ATTACHMENT_LIMIT and ping_response.get("attachment_kinds") != ["image"]:
        # Discovery and dispatch both use this limit. Missing, null, or broader kinds are not
        # evidence for the expanded image-only tier; preserve the legacy multi-upload cap.
        return LEGACY_MULTI_ATTACHMENT_LIMIT
    return limit


def supports_attachment_kinds(ping_response: object, uploads: list[Upload]) -> bool:
    if not isinstance(ping_response, dict):
        return False
    supported = ping_response.get("attachment_kinds")
    if supported is None:
        return ping_response.get("attachments") is True
    return (
        isinstance(supported, list)
        and all(isinstance(kind, str) for kind in supported)
        and all(upload.kind in supported for upload in uploads)
    )
