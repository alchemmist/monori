import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import package


class PersonalArchive(unittest.TestCase):
    def test_requires_matching_version_before_packaging(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with self.assertRaisesRegex(ValueError, "version mismatch"):
                package.package(folder, folder, "not-a-version", "23")
            self.assertEqual(list(folder.iterdir()), [])

    def test_archive_layout_and_rejections(self):
        version = package.settings(True, "23")["version"]
        with tempfile.TemporaryDirectory() as tmp, patch.object(package, "verify") as verify:
            folder = Path(tmp)
            app = folder / "Products/Applications/Monori.app"
            app.mkdir(parents=True)
            binary = app / "Monori"
            binary.write_bytes(b"executable fixture")
            binary.chmod(0o755)
            ipa = package.package(folder, folder / "out", version, "23")
            self.assertTrue(verify.call_args.kwargs["personal"])
            with zipfile.ZipFile(ipa) as result:
                self.assertEqual(result.namelist(), ["Payload/Monori.app/Monori"])
            with self.assertRaises(FileExistsError):
                package.package(folder, folder / "out", version, "23")
            (app / "link").symlink_to(binary)
            with self.assertRaisesRegex(ValueError, "symbolic link"):
                package.package(folder, folder / "bad", version, "23")
