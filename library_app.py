"""Run the local PhotoKit command through a named macOS app with its own permission prompt."""

import shutil
import subprocess
import tempfile
from pathlib import Path

from motion import ROOT, build


def build_app():
    lib = build("Library")
    app = ROOT / ".build/Mi2Apple.app"
    exe = app / "Contents/MacOS/library"
    icon = ROOT / "assets/AppIcon.icns"
    resource = app / "Contents/Resources/AppIcon.icns"
    if (
        not exe.is_file()
        or exe.stat().st_mtime < lib.stat().st_mtime
        or not resource.exists()
        or resource.read_bytes() != icon.read_bytes()
        or not (app / "Contents/Info.plist").exists()
        or (app / "Contents/Info.plist").read_bytes()
        != (ROOT / "Info.plist").read_bytes()
    ):
        exe.parent.mkdir(parents=True, exist_ok=True)
        resource.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(icon, resource)
        shutil.copy2(lib, exe)
        shutil.copy2(ROOT / "Info.plist", app / "Contents/Info.plist")
        subprocess.run(["codesign", "--force", "--sign", "-", app], check=True)
    subprocess.run(["codesign", "--verify", "--strict", app], check=True)
    return app


def launch(*args):
    app = build_app()
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "output"
        err = Path(d) / "error"
        subprocess.run(
            [
                "open",
                "-W",
                "-n",
                "--stdout",
                out,
                "--stderr",
                err,
                app,
                "--args",
                *args,
            ],
            check=True,
        )
        text = out.read_text().strip() if out.exists() else ""
        if not text:
            raise RuntimeError(
                err.read_text()[-1200:] if err.exists() else "PhotoKit 无响应"
            )
        return text
