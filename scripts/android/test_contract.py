# Copyright (c) 2026
import base64
import json
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import contract as c
import pin
from publish import personal, publish
from version import code


class Tests(unittest.TestCase):
    def test_updater_pin(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            key = folder / "temporary"
            c.run("openssl", "genpkey", "-algorithm", "Ed25519", "-out", key)
            public = c.run("openssl", "pkey", "-in", key, "-pubout")
            expected = pin.pin(public)
            self.assertEqual(len(base64.b64decode(expected)), 32)
            self.assertRaises(ValueError, pin.pin, key.read_text())
            self.assertRaises(ValueError, pin.pin, "")
            apk = folder / "fixture.zip"
            with zipfile.ZipFile(apk, "w") as archive:
                archive.writestr("assets/pin", expected)
            self.assertRaises(ValueError, pin.check, apk, expected)
            with zipfile.ZipFile(apk, "a") as archive:
                archive.writestr("classes2.dex", expected)
            pin.check(apk, expected)
            self.assertRaises(ValueError, pin.check, apk, base64.b64encode(bytes(32)).decode())

    def test_personal_ipa_is_append_only_and_digest_bound(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            name = "Monori-0.0.12-ios-unsigned.ipa"
            (folder / name).write_bytes(b"fixture")
            checksum = c.digest(folder / name)
            sums = "ios-SHA256SUMS"
            (folder / sums).write_text(f"{checksum}  {name}\n")
            uploads = []

            def upload(tag, path):
                uploads.append(path.name)

            def download(url, dest):
                shutil.copyfile(folder / dest.name, dest)

            with patch.dict("os.environ", EXPECTED_DIGEST=checksum):
                personal(folder, "0.0.12", upload, download, {name})
                self.assertEqual(uploads, [sums])
                (folder / name).write_bytes(b"conflict")
                self.assertRaises(ValueError, personal, folder, "0.0.12", upload, download, set())
                self.assertEqual(uploads, [sums])

    def test_codes(self):
        versions = ["0.0.0", "0.3.15", "0.31.5", "0.999.999", "1.0.0", "99.999.999"]
        codes = [code(v) for v in versions]
        self.assertEqual(sorted(set(codes)), codes)
        self.assertTrue(3004 < min(codes) < max(codes))
        self.assertEqual(max(codes), 100_999_999)
        self.assertEqual(code("0.0.11"), 1000011)
        for bad in ["0.0.1-rc.1", "00.1.1", "1.0.1000", "100.0.0", "../", "1.0.1+2"]:
            self.assertRaises(ValueError, code, bad)

    def test_contract(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(c, "inspect"):
            folder = Path(tmp)
            version = "0.0.11"
            public, key = folder / "pub", folder / "key"
            path = folder / c.MANIFEST
            sig = folder / (c.MANIFEST + ".sig")
            apk = folder / c.filename(version)
            apk.write_bytes(b"fixture")
            args = folder, version, "a" * 64, public
            c.run("openssl", "genpkey", "-algorithm", "Ed25519", "-out", key)
            c.run("openssl", "pkey", "-in", key, "-pubout", "-out", public)
            c.generate(*args, key)
            original = path.read_bytes()
            signature = sig.read_bytes()
            self.assertRaises(ValueError, c.verify, *args, 1000012)
            self.assertRaises(ValueError, c.verify, folder, version, "b" * 64, public)
            apk.write_bytes(b"corrupt")
            self.assertRaises(ValueError, c.verify, *args)
            apk.write_bytes(b"fixture")
            sig.write_bytes(bytes(64))
            self.assertRaises(subprocess.CalledProcessError, c.verify, *args)
            sig.write_bytes(signature)
            path.write_bytes(original + b" ")
            self.assertRaises(subprocess.CalledProcessError, c.verify, *args)
            for field, value in [
                ("channel", "beta"),
                ("applicationId", "wrong"),
                ("schemaVersion", 2),
                ("minSdk", None),
                ("url", "http://evil"),
                ("sha256", "0" * 64),
                ("versionCode", 1),
            ]:
                data = json.loads(original)
                target = data["assets"][0] if field in ("url", "sha256") else data
                if value is None:
                    del target[field]
                else:
                    target[field] = value
                path.write_bytes(c.encode(data))
                c.run(
                    "openssl", "pkeyutl", "-sign", "-inkey", key, "-rawin", "-in", path, "-out", sig
                )
                self.assertRaises(ValueError, c.verify, *args)
            path.write_bytes(original)
            sig.write_bytes(signature)
            c.run("openssl", "genpkey", "-algorithm", "Ed25519", "-out", key)
            c.run("openssl", "pkey", "-in", key, "-pubout", "-out", public)
            self.assertRaises(subprocess.CalledProcessError, c.verify, *args)
            sent = []

            def send(tag, file):
                sent.append(file.name)

            def fetch(url, dest):
                shutil.copyfile(folder / url.split("/")[-1], dest)

            publish(folder, version, send, fetch, set())
            self.assertEqual(sent[-1], c.MANIFEST)
            publish(folder, version, send, fetch, set(sent))
            self.assertEqual(len(sent), 4)
            self.assertRaises(
                ValueError,
                publish,
                folder,
                version,
                send,
                lambda url, dest: dest.write_bytes(b"bad"),
                {apk.name},
            )
