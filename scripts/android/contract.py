# Copyright (c) 2026
"""Android stable channel. Only the detached signature authenticates the report."""

import hashlib
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

from version import code

ROOT = "https://github.com/alchemmist/monori/releases"
APP = "io.monori.app"
ABI = "arm64-v8a"
MANIFEST = "android-latest.json"
NOTES = "Android (ARM64, API 26+): install the APK over a previous production build without uninstalling. Development signatures are incompatible. See the release for changes."


def require(ok, message):
    if not ok:
        raise ValueError(message)


def run(*args):
    return subprocess.check_output(args, text=True)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def filename(version):
    code(version)
    return f"Monori-{version}-{ABI}.apk"


def inspect(apk, version, cert):
    result = run("apksigner", "verify", "--print-certs", apk)
    fingerprints = re.findall(r"^Signer #\d+ certificate SHA-256 digest: (\w+)$", result, re.M)
    require(
        fingerprints == [cert]
        and re.fullmatch("[a-f0-9]{64}", cert)
        and "android debug" not in result.lower(),
        "Unexpected APK signer",
    )
    badging = run("aapt", "dump", "badging", apk)
    for value in [
        f"package: name='{APP}' versionCode='{code(version)}' versionName='{version}'",
        "sdkVersion:'26'",
        "targetSdkVersion:'36'",
        "application-label:'Monori'",
        "application-icon-",
        "launchable-activity: name='io.monori.app.MainActivity'",
    ]:
        require(value in badging, value)
    tree = run("aapt", "dump", "xmltree", apk, "AndroidManifest.xml")
    require(
        "application-debuggable" not in badging
        and "networkSecurityConfig" not in tree
        and re.search(r"usesCleartextTraffic.*=\(type 0x12\)0x0\s", tree),
        "Unsafe manifest",
    )
    with zipfile.ZipFile(apk) as archive:
        config = json.loads(archive.read("assets/tauri.conf.json"))
        (window,) = config["app"]["windows"]
        require(
            config["identifier"] == APP
            and config["version"] == version
            and config["bundle"]["android"]["versionCode"] == code(version)
            and not config["build"].get("devUrl")
            and window["url"] == "index.html"
            and window["useHttpsScheme"],
            "Unexpected packaged configuration",
        )
        libs = [n for n in archive.namelist() if n.startswith("lib/") and n.endswith(".so")]
        require({n.split("/")[1] for n in libs} == {ABI}, "Wrong ABIs")
        native = archive.read(f"lib/{ABI}/libapp_lib.so")
        require(
            all(asset in native for asset in (b"index.html", b"demoData-", b"mfk_wasm_bg-"))
            and b"http://127.0.0.1:18419" not in native
            and b"http://localhost:" not in native,
            "Unexpected bundled resources",
        )
        require(native[:5] == b"\x7fELF\x02" and native[18:20] == b"\xb7\x00", "Wrong ELF")
    require(0 < apk.stat().st_size < 100 * 1024**2, "Unexpected APK size")


def report(folder, version, cert):
    name = filename(version)
    apk = folder / name
    inspect(apk, version, cert)
    return dict(
        schemaVersion=1,
        applicationId=APP,
        version=version,
        versionCode=code(version),
        channel="stable",
        minSdk=26,
        targetSdk=36,
        certificateSha256=cert,
        releaseUrl=f"{ROOT}/tag/v{version}",
        releaseNotes=NOTES,
        assets=[
            dict(
                abi=ABI,
                filename=name,
                url=f"{ROOT}/download/v{version}/{name}",
                size=apk.stat().st_size,
                sha256=digest(apk),
            )
        ],
    )


def encode(data):
    return (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode()


def verify(folder, version, cert, public, installed=0):
    path = folder / MANIFEST
    sig = folder / (MANIFEST + ".sig")
    require(sig.stat().st_size == 64 and path.stat().st_size <= 16384, "Invalid length")
    run(
        "openssl",
        "pkeyutl",
        "-verify",
        "-pubin",
        "-inkey",
        public,
        "-rawin",
        "-in",
        path,
        "-sigfile",
        sig,
    )
    require(code(version) > installed, "Downgrade or replay")
    require(path.read_bytes() == encode(report(folder, version, cert)), "Invalid Android report")


def generate(folder, version, cert, public, private):
    path = folder / MANIFEST
    path.write_bytes(encode(report(folder, version, cert)))
    run(
        "openssl",
        "pkeyutl",
        "-sign",
        "-inkey",
        private,
        "-rawin",
        "-in",
        path,
        "-out",
        folder / (MANIFEST + ".sig"),
    )
    verify(folder, version, cert, public)
    apk = folder / filename(version)
    (folder / "android-SHA256SUMS").write_text(f"{digest(apk)}  {apk.name}\n")
    print(path.read_text())


if __name__ == "__main__":
    operation, directory, version, cert, public, extra = sys.argv[1:]
    if operation == "generate":
        generate(Path(directory), version, cert, public, extra)
    elif operation == "verify":
        verify(Path(directory), version, cert, public, int(extra))
    else:
        raise SystemExit("Expected generate or verify")
