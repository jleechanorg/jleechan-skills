import base64
import hashlib
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
from mairon_upload import (
    MAX_ATTACHMENT_BYTES,
    UploadError,
    decode_attachment,
    private_file,
    supports_attachments,
)


class UploadTests(unittest.TestCase):
    def test_decodes_and_hashes_synthetic_image_without_repr_leak(self):
        raw = b"synthetic-image-bytes"
        upload = decode_attachment(
            {
                "name": "after.png",
                "kind": "image",
                "data": base64.b64encode(raw).decode("ascii"),
            }
        )
        self.assertEqual(upload.data, raw)
        self.assertEqual(upload.sha256, hashlib.sha256(raw).hexdigest())
        self.assertEqual(upload.mime, "image/png")
        self.assertNotIn(raw.decode(), repr(upload))
        self.assertEqual(upload.encoded, base64.b64encode(raw).decode("ascii"))

    def test_validates_filename_kind_base64_and_size(self):
        valid_data = base64.b64encode(b"synthetic").decode("ascii")
        for name in ("../image.png", "folder\\image.png", ".", "bad\nname.png"):
            with self.subTest(name=name), self.assertRaises(UploadError):
                decode_attachment({"name": name, "kind": "image", "data": valid_data})
        for kind in ("audio", [], None):
            with self.subTest(kind=kind), self.assertRaises(UploadError):
                decode_attachment(
                    {"name": "image.png", "kind": kind, "data": valid_data}
                )
        with self.assertRaises(UploadError):
            decode_attachment(
                {"name": "movie.mp4", "kind": "image", "data": valid_data}
            )
        for encoded in (
            "not-base64!",
            "",
            "A" * (4 * ((MAX_ATTACHMENT_BYTES + 2) // 3) + 1),
        ):
            with (
                self.subTest(encoded_length=len(encoded)),
                self.assertRaises(UploadError),
            ):
                decode_attachment(
                    {"name": "document.bin", "kind": "file", "data": encoded}
                )

    def test_private_file_is_scoped_private_and_removed(self):
        raw = b"temporary synthetic attachment"
        upload = decode_attachment(
            {
                "name": "before.jpg",
                "kind": "image",
                "data": base64.b64encode(raw).decode("ascii"),
            }
        )
        with tempfile.TemporaryDirectory() as root:
            with private_file(root, upload) as path:
                self.assertEqual(path.name, "before.jpg")
                self.assertEqual(path.read_bytes(), raw)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
                self.assertEqual(path.parent.parent, Path(root))
                saved_path = path
            self.assertFalse(saved_path.exists())
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_remote_capability_must_be_explicit(self):
        self.assertTrue(supports_attachments({"ok": True, "attachments": True}))
        for response in ({"ok": True}, {"attachments": False}, None, True):
            with self.subTest(response=response):
                self.assertFalse(supports_attachments(response))


if __name__ == "__main__":
    unittest.main()
