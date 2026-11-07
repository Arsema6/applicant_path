"""Evidence object-storage seam with a safe local-disk adapter."""

from __future__ import annotations

import hashlib
import mimetypes
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol
from uuid import uuid4


ALLOWED_CONTENT_TYPES = {
    "audio/mpeg",
    "audio/mp4",
    "audio/wav",
    "audio/x-wav",
    "image/jpeg",
    "image/png",
    "application/pdf",
}


@dataclass(frozen=True)
class EvidenceAsset:
    asset_id: str
    application_id: str
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    path: str


class EvidenceStorage(Protocol):
    def save(
        self,
        application_id: str,
        filename: str,
        content_type: str,
        stream: BinaryIO,
    ) -> EvidenceAsset:
        """Store one validated evidence object and return its metadata."""

    def open(self, asset: EvidenceAsset) -> BinaryIO:
        """Open an asset for an authorized caller."""


class LocalEvidenceStorage:
    """Local adapter for development; replace with object storage in production."""

    def __init__(
        self,
        root: str | Path = "evidence",
        max_bytes: int = 15 * 1024 * 1024,
    ) -> None:
        self.root = Path(root)
        self.max_bytes = max_bytes
        self.root.mkdir(parents=True, exist_ok=True)

    def save(
        self,
        application_id: str,
        filename: str,
        content_type: str,
        stream: BinaryIO,
    ) -> EvidenceAsset:
        if content_type not in ALLOWED_CONTENT_TYPES:
            raise ValueError(f"Unsupported evidence content type: {content_type}")
        safe_name = Path(filename).name
        if not safe_name or safe_name in {".", ".."}:
            raise ValueError("Evidence filename is required")
        asset_id = uuid4().hex
        destination_dir = self.root / application_id
        destination_dir.mkdir(parents=True, exist_ok=True)
        destination = destination_dir / asset_id
        digest = hashlib.sha256()
        size = 0
        try:
            with destination.open("wb") as output:
                while chunk := stream.read(1024 * 1024):
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise ValueError("Evidence file exceeds the maximum size")
                    digest.update(chunk)
                    output.write(chunk)
        except Exception:
            destination.unlink(missing_ok=True)
            raise
        return EvidenceAsset(
            asset_id=asset_id,
            application_id=application_id,
            filename=safe_name,
            content_type=content_type or mimetypes.guess_type(safe_name)[0] or "application/octet-stream",
            size_bytes=size,
            sha256=digest.hexdigest(),
            path=str(destination),
        )

    def open(self, asset: EvidenceAsset) -> BinaryIO:
        destination = Path(asset.path).resolve()
        root = self.root.resolve()
        if root not in destination.parents:
            raise ValueError("Evidence path is outside the configured storage root")
        return destination.open("rb")
