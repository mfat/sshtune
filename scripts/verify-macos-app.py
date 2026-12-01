#!/usr/bin/env python3
"""Smoke test of the built macOS app, as a user gets it.

    scripts/verify-macos-app.py dist/sshtune.app --artifacts out/

1. The bundle's ``check`` and ``lint`` commands run (the headless core, with
   the system's ssh) on a scratch configuration.
2. The app opens a window on it, and its log says the Test Terminal widget
   (gtkghostty) loaded from the bundle.
3. Cmd+Q, posted as a real key event, quits it with exit status 0.

Everything runs in a scratch home. A screenshot and the app's log are
written to ``--artifacts``. Needs pyobjc-framework-Quartz and -Cocoa.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

KEY_Q = 0x0C                    # kVK_ANSI_Q


def log(message: str) -> None:
    print(f"[verify-macos-app] {message}", flush=True)


def windows_of(pid: int) -> list:
    import Quartz

    listing = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []
    return [w for w in listing if w.get("kCGWindowOwnerPID") == pid
            and w.get("kCGWindowLayer", 1) == 0]


def command_q(pid: int) -> None:
    import AppKit
    import Quartz

    # The key goes to the frontmost app: wait until that is this one (the
    # Intel runner is slow to switch).
    app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    end = time.monotonic() + 15
    while app is not None and time.monotonic() < end:
        app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
        time.sleep(1)
        if app.isActive():
            break
    log(f"frontmost: {bool(app is not None and app.isActive())}")
    for down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(None, KEY_Q, down)
        Quartz.CGEventSetFlags(event, Quartz.kCGEventFlagMaskCommand)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
        time.sleep(0.05)


def run(app: Path, artifacts: Path) -> None:
    exe = app / "Contents" / "MacOS" / "sshtune"
    if not os.access(exe, os.X_OK):
        raise SystemExit(f"no executable at {exe}")
    scratch = Path(tempfile.mkdtemp(prefix="sshtune-smoke-"))
    env = dict(os.environ, HOME=str(scratch),
               XDG_CONFIG_HOME=str(scratch / "config"), XDG_DATA_HOME=str(scratch / "data"),
               XDG_STATE_HOME=str(scratch / "state"), SSHTUNE_APP_ID="io.github.mfat.sshtune.Smoke")
    (scratch / ".ssh").mkdir(mode=0o700)
    config = scratch / ".ssh" / "config"
    config.write_text("Host web\n  HostName 10.0.0.5\n  User deploy\n")
    config.chmod(0o600)

    # 1. The headless commands.
    out = subprocess.run([exe, "check", "-F", str(config), "web"], env=env,
                         capture_output=True, text=True, timeout=120)
    log(f"check: exit {out.returncode}\n{out.stdout}{out.stderr}")
    if out.returncode != 0 or "10.0.0.5" not in out.stdout:
        raise SystemExit("check did not resolve web to 10.0.0.5")
    # The bundled translations (sshtune/locale), here German.
    out = subprocess.run([str(exe), "check", "--help"], env=dict(env, LANGUAGE="de"),
                         capture_output=True, text=True, timeout=60)
    if "Zeigt, was OpenSSH" not in out.stdout:
        raise SystemExit("check --help is not in German with LANGUAGE=de:\n" + out.stdout)
    log("translations: German check --help")
    out = subprocess.run([exe, "lint", "-F", str(config)], env=env,
                         capture_output=True, text=True, timeout=120)
    log(f"lint: exit {out.returncode}\n{out.stdout}{out.stderr}")
    if out.returncode != 0:
        raise SystemExit("lint found problems in a clean configuration")

    # 2. The window.
    artifacts.mkdir(parents=True, exist_ok=True)
    app_log = artifacts / "app.log"
    with app_log.open("w") as handle:
        proc = subprocess.Popen([exe, "--verbose", str(config)], env=env,
                                stdout=handle, stderr=subprocess.STDOUT)
    try:
        end = time.monotonic() + 90             # the first launch is slow
        while not windows_of(proc.pid):
            if proc.poll() is not None:
                raise SystemExit(f"the app exited ({proc.returncode}) before showing a window")
            if time.monotonic() > end:
                raise SystemExit("no window within 90 s")
            time.sleep(1)
        time.sleep(3)                           # let it draw
        log(f"window: {[w.get('kCGWindowName') for w in windows_of(proc.pid)]}")
        subprocess.run(["screencapture", "-x", str(artifacts / "window.png")], check=False, timeout=30)
        text = app_log.read_text(errors="replace")
        if "gtkghostty loaded" not in text:
            raise SystemExit("the Test Terminal widget did not load (see app.log)")

        # 3. Quit.
        for attempt in range(3):
            command_q(proc.pid)
            try:
                code = proc.wait(timeout=20)
                break
            except subprocess.TimeoutExpired:
                log(f"still running after Cmd+Q #{attempt + 1}")
        else:
            subprocess.run(["screencapture", "-x", str(artifacts / "after-quit.png")],
                           check=False, timeout=30)
            raise SystemExit("Cmd+Q did not quit (three tries)")
        if code != 0:
            raise SystemExit(f"the app exited with {code}")
        log("quit with exit 0")
    finally:
        if proc.poll() is None:
            proc.kill()
        shutil.rmtree(scratch, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("app", type=Path)
    parser.add_argument("--artifacts", type=Path, default=Path("smoke-artifacts"))
    args = parser.parse_args()
    run(args.app.resolve(), args.artifacts.resolve())
    log("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
