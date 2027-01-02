# Copyright (c) 2026
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from contract import APP, require
from version import code


def adb(*args):
    return subprocess.check_output(["adb", *args], text=True, timeout=60)


def shell(*args):
    return adb("shell", *args)


def hierarchy() -> ET.Element:
    # Bound the device process as well as adb. Never reuse a previous dump or replay a tap.
    for attempt in range(3):
        xml = shell(
            "rm -f /data/local/tmp/view.xml && "
            "timeout -k 2 40 uiautomator dump --compressed /data/local/tmp/view.xml >/dev/null && "
            "cat /data/local/tmp/view.xml || true"
        )
        if "</hierarchy>" in xml:
            return ET.fromstring(xml.split("</hierarchy>")[0] + "</hierarchy>")
        print(f"Incomplete accessibility dump ({attempt + 1}/3)", flush=True)
        time.sleep(1)
    print(shell("dumpsys window | grep mCurrentFocus"))
    print(shell("dumpsys activity lastanr | head -8"))
    raise RuntimeError("Android accessibility hierarchy unavailable after three reads")


def ui(label, tap=False):
    print("Looking for", label, flush=True)
    for _ in range(20):
        time.sleep(1)
        require("Process: " + APP + "," not in adb("logcat", "-b", "crash", "-d"), "App crashed")
        for node in hierarchy().iter("node"):
            if any(re.search(label, node.get(k, ""), re.I) for k in ("text", "content-desc")):
                if tap:
                    x, y, right, bottom = map(int, re.findall(r"\d+", node.get("bounds")))
                    shell("input", "tap", str((x + right) // 2), str((y + bottom) // 2))
                return
    print(shell("dumpsys window | grep mCurrentFocus"))
    raise RuntimeError("Missing UI: " + label)


def launch():
    shell("am", "start", "-W", "-n", APP + "/.MainActivity")
    ui("Open demo")
    shell("pidof", APP)


def reject(path, reason):
    result = subprocess.run(["adb", "install", "-r", path], capture_output=True, text=True)
    require(result.returncode and reason in result.stdout + result.stderr, reason)


def smoke(folder, version):
    require(
        os.environ["ANDROID_SERIAL"] == "emulator-5578"
        and adb("emu", "avd", "name").splitlines()[0] == os.environ["CHECK_AVD"],
        "Not a test AVD",
    )
    require(not shell("pm", "list", "packages", APP).strip(), "Not a clean device")
    adb("install", folder / "older.apk")
    launch()
    shell("am", "force-stop", APP)
    # Seed only the non-secret address preference on this disposable AOSP image.
    base = "/data/data/" + APP
    address = "https://upgrade.invalid"
    shell(
        f"cd {base} && mkdir -p shared_prefs && "
        f"echo '<map><string name=\"server\">{address}</string></map>' > shared_prefs/address.xml && "
        "chown -R $(stat -c %u .) shared_prefs && restorecon -R shared_prefs"
    )
    reject(folder / "other.apk", "INSTALL_FAILED_UPDATE_INCOMPATIBLE")
    (apk,) = folder.glob("Monori-*.apk")
    adb("install", "-r", apk)
    reject(folder / "older.apk", "INSTALL_FAILED_VERSION_DOWNGRADE")
    require(f"versionCode={code(version)} " in shell("dumpsys", "package", APP), "Not upgraded")
    launch()
    require(address in shell("cat", base + "/shared_prefs/address.xml"), "Lost address")
    ui("Open demo", True)
    ui("^Dashboard$")
    ui("Everyday card")
    ui("Menu · DEMO", True)
    ui("^Accounts$", True)
    ui("^Manage$")
    ui("Everyday card")
    ui("Add transaction", True)
    ui("New transaction")
    if "mInputShown=true" in shell("dumpsys", "input_method"):
        shell("input", "keyevent", "BACK")
        time.sleep(2)
    shell("input", "keyevent", "BACK")
    ui("^Manage$")
    print("Offline upgrade and navigation passed")


if __name__ == "__main__":
    smoke(Path(sys.argv[1]), sys.argv[2])
