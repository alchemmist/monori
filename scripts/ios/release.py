"""Stamp both Tauri steps identically and verify the resulting unsigned archive."""

import argparse
import json
import os
import plistlib
import re
import tomllib
from pathlib import Path

TAURI = Path(__file__).resolve().parents[2] / "mobile/src-tauri"
APPLE = TAURI / "gen/apple"
ARCHIVE = APPLE / "build/app_iOS.xcarchive"


def settings(release, number):
    base = json.loads((TAURI / "tauri.conf.json").read_text())
    ios = json.loads((TAURI / "tauri.ios.conf.json").read_text())
    version = base["version"]
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", version):
        raise ValueError("Expected a stable three-component version")
    if tomllib.loads((TAURI / "Cargo.toml").read_text())["package"]["version"] != version:
        raise ValueError("Cargo and Tauri versions disagree")
    if number is None:
        number = ios["bundle"]["iOS"]["bundleVersion"]
    if not re.fullmatch(r"[1-9][0-9]{0,3}", number):
        raise ValueError("IOS_BUILD_NUMBER must be 1..9999 without leading zeros")
    if base["identifier"] != "io.monori.app" or ios["identifier"] != "io.monori.app.debug":
        raise ValueError("Unexpected mobile identifier")
    return {
        "identifier": base["identifier"] if release else ios["identifier"],
        "version": version,
        "bundle": {"iOS": {"bundleVersion": number}},
    }


def plist(path):
    return plistlib.loads(path.read_bytes())


def verify_info(info, config, release):
    expected = {
        "CFBundleIdentifier": config["identifier"],
        "CFBundleShortVersionString": config["version"],
        "CFBundleVersion": config["bundle"]["iOS"]["bundleVersion"],
        "MinimumOSVersion": "16.0",
        "DTPlatformName": "iphoneos" if release else "iphonesimulator",
        "NSFaceIDUsageDescription": plist(TAURI / "Info.ios.plist")["NSFaceIDUsageDescription"],
    }
    for key, value in expected.items():
        if not value or info.get(key) != value:
            raise ValueError(f"Invalid or missing {key}")
    if "NSAppTransportSecurity" in info:
        raise ValueError("Unexpected transport exceptions")


def entitlements(release, personal=False):
    if personal:
        if not release:
            raise ValueError("Personal builds require an iPhone archive")
        return {}
    return {
        "aps-environment": "production" if release else "development",
        "com.apple.developer.associated-domains": ["webcredentials:monori.alchemmist.xyz"],
    }


def verify(archive, config, release, personal=False):
    app = archive / "Products/Applications/Monori.app"
    verify_info(plist(app / "Info.plist"), config, release)
    if plist(APPLE / "app_iOS/app_iOS.entitlements") != entitlements(release, personal):
        raise ValueError("Unexpected iOS entitlements")
    if plist(app / "PrivacyInfo.xcprivacy") != plist(TAURI / "PrivacyInfo.xcprivacy"):
        raise ValueError("Privacy manifest mismatch")
    properties = plist(archive / "Info.plist")["ApplicationProperties"]
    if properties["Architectures"] != ["arm64"] or properties.get("SigningIdentity"):
        raise ValueError("Expected an unsigned arm64 build")
    if (app / "_CodeSignature").exists() or (app / "embedded.mobileprovision").exists():
        raise ValueError("Unexpected signature or provisioning profile")
    binary = (app / "Monori").read_bytes()
    for pattern in ("mfk_wasm_bg-*.wasm", "demoData-*.js"):
        assets = list((TAURI.parent / "dist-ios/assets").glob(pattern))
        if (
            len(assets) != 1
            or not assets[0].stat().st_size
            or assets[0].name.encode() not in binary
        ):
            raise ValueError(f"Missing bundled {pattern}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", choices=("simulator", "release", "personal"))
    parser.add_argument("--capabilities", action="store_true")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    release = args.variant != "simulator"
    personal = args.variant == "personal"
    config = settings(release, os.getenv("IOS_BUILD_NUMBER"))
    if args.capabilities:
        (APPLE / "app_iOS/app_iOS.entitlements").write_bytes(
            plistlib.dumps(entitlements(release, personal))
        )
    elif args.verify:
        verify(ARCHIVE, config, release, personal)
        print(f"Verified unsigned {args.variant} build: {ARCHIVE}")
    else:
        print(json.dumps(config))
