from io import BytesIO
from pathlib import Path
from uuid import uuid4

from domain.storage import LocalEvidenceStorage


def test_local_evidence_storage_round_trips_and_hashes():
    root = Path.cwd() / f".test-evidence-{uuid4().hex}"
    try:
        storage = LocalEvidenceStorage(root)
        asset = storage.save(
            "app-1",
            "../../licence.png",
            "image/png",
            BytesIO(b"licence-data"),
        )
        assert asset.filename == "licence.png"
        assert asset.size_bytes == len(b"licence-data")
        with storage.open(asset) as stored:
            assert stored.read() == b"licence-data"
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def test_local_evidence_storage_rejects_unsupported_or_large_files():
    root = Path.cwd() / f".test-evidence-{uuid4().hex}"
    try:
        storage = LocalEvidenceStorage(root, max_bytes=3)
        try:
            storage.save("app-1", "note.txt", "text/plain", BytesIO(b"ok"))
        except ValueError as error:
            assert "Unsupported" in str(error)
        else:
            raise AssertionError("Unsupported content type was accepted")
        try:
            storage.save("app-1", "photo.png", "image/png", BytesIO(b"more-than-three"))
        except ValueError as error:
            assert "maximum size" in str(error)
        else:
            raise AssertionError("Oversized evidence was accepted")
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)
