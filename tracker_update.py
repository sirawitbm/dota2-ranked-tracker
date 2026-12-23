"""Fetch verified Windows releases from the project's public GitHub releases."""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

from PySide6.QtCore import QObject, Signal

REPOSITORY = "sirawitbm/dota2-ranked-tracker"
SETUP = "DotaRankTrackerSetup.exe"
PORTABLE = "DotaRankTracker.exe"


def version_tuple(text):
    if not isinstance(text, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", text):
        raise ValueError("Invalid release version")
    return tuple(map(int, text.split(".")))


def installed(exe):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Dota2RankedTracker") as key:
            directory = Path(winreg.QueryValueEx(key, "InstallDir")[0])
        return (directory / PORTABLE).resolve() == exe.resolve()
    except OSError:
        return False


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "DotaRankTracker"})
    return urllib.request.urlopen(request, timeout=30)


def release_asset(release, name):
    tag = release["tag_name"]
    url = f"https://github.com/{REPOSITORY}/releases/download/{tag}/{name}"
    for asset in release.get("assets", []):
        if asset["name"] == name and asset["browser_download_url"] == url and asset["state"] == "uploaded":
            digest = asset.get("digest") or ""
            if re.fullmatch("sha256:[a-f0-9]{64}", digest) and 0 < asset["size"] <= 512 * 1024**2:
                return url, asset["size"], digest[7:]
    raise ValueError(f"No verified {name} in release {tag}")


class Updates(QObject):
    finished = Signal(object, str)

    def check(self, current, directory):
        def work():
            try:
                with fetch(f"https://api.github.com/repos/{REPOSITORY}/releases/latest") as response:
                    release = json.load(response)
                version = release["tag_name"].removeprefix("v")
                if release["draft"] or release["prerelease"] or version_tuple(version) <= version_tuple(current):
                    self.finished.emit(None, "")
                    return
                name = SETUP if installed(Path(sys.executable)) else PORTABLE
                url, size, expected_digest = release_asset(release, name)
                directory.mkdir(exist_ok=True, parents=True)
                with tempfile.TemporaryDirectory(dir=directory) as tmp:
                    dest = Path(tmp) / name
                    digest = hashlib.sha256()
                    with fetch(url) as response, dest.open("wb") as out:
                        while chunk := response.read(256 * 1024):
                            if out.tell() + len(chunk) > size:
                                raise ValueError("Unexpected update size")
                            digest.update(chunk)
                            out.write(chunk)
                    if dest.stat().st_size != size or digest.hexdigest() != expected_digest:
                        raise ValueError("Update verification failed")
                    final = directory / f"{version}-{name}"
                    os.replace(dest, final)
                self.finished.emit((final, name == SETUP), "")
            except Exception as error:
                self.finished.emit(None, str(error))
        threading.Thread(target=work, daemon=True).start()


def apply_update(package, setup, directory):
    import shutil
    helper = directory / "apply-update.ps1"
    shutil.copyfile(Path(sys._MEIPASS) / "apply-update.ps1", helper)
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    subprocess.Popen([str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                      "-File", str(helper), str(os.getpid()), str(package), sys.executable,
                      "setup" if setup else "portable"], creationflags=subprocess.CREATE_NO_WINDOW,
                     cwd=str(directory), env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})
