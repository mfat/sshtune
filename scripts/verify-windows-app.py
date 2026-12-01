#!/usr/bin/env python3
"""Smoke test of the built Windows app folder, as a user gets it.

    python scripts/verify-windows-app.py build/windows/dist/sshtune --artifacts smoke

1. sshtune-cli.exe ``check`` and ``lint`` run (the headless core, with the
   system's ssh) on a scratch configuration.
   The Test Terminal's log relay runs from it too.
2. The app opens a window on it, and its log says the Test Terminal widget
   (gtkghostty) loaded from the bundle. The console exe runs the app here,
   for its log; sshtune.exe is the same program without a console.
3. Closing the window (WM_CLOSE, as the title bar's X) ends it with exit 0.

Everything runs with scratch APPDATA/LOCALAPPDATA/HOME. The app's log goes to
``--artifacts``.
"""
from __future__ import annotations

import argparse
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

WM_CLOSE = 0x0010


def log(message: str) -> None:
    print(f"[verify-windows-app] {message}", flush=True)


def windows_of(pid: int) -> list:
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            title = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title, length + 1)
            if title.value:
                found.append((hwnd, title.value))
        return True

    user32.EnumWindows(callback, 0)
    return found


def run(app: Path, artifacts: Path) -> None:
    cli = app / "sshtune-cli.exe"
    if not cli.is_file() or not (app / "sshtune.exe").is_file():
        raise SystemExit(f"no sshtune.exe / sshtune-cli.exe in {app}")
    scratch = Path(tempfile.mkdtemp(prefix="sshtune-smoke-"))
    env = dict(os.environ, APPDATA=str(scratch / "Roaming"), LOCALAPPDATA=str(scratch / "Local"),
               SSHTUNE_APP_ID="io.github.mfat.sshtune.Smoke")
    config = scratch / "config"
    config.write_text("Host web\n  HostName 10.0.0.5\n  User deploy\n")

    out = subprocess.run([str(cli), "check", "-F", str(config), "web"], env=env,
                         capture_output=True, text=True, timeout=120)
    log(f"check: exit {out.returncode}\n{out.stdout}{out.stderr}")
    if out.returncode != 0 or "10.0.0.5" not in out.stdout:
        raise SystemExit("check did not resolve web to 10.0.0.5")
    # The bundled translations (sshtune/locale), here German.
    out = subprocess.run([str(cli), "check", "--help"], env=dict(env, LANGUAGE="de"),
                         capture_output=True, text=True, timeout=60)
    if "Zeigt, was OpenSSH" not in out.stdout:
        raise SystemExit("check --help is not in German with LANGUAGE=de:\n" + out.stdout)
    log("translations: German check --help")
    out = subprocess.run([str(cli), "lint", "-F", str(config)], env=env,
                         capture_output=True, text=True, timeout=120)
    log(f"lint: exit {out.returncode}\n{out.stdout}{out.stderr}")
    if out.returncode not in (0, 1):     # 1: findings (ACLs on a scratch file); 2+: broken
        raise SystemExit("lint failed to run")

    # The Test Terminal's relay: ssh's stderr to a log that can be read while
    # it runs (platform/ssh_log_relay.py), from the console exe.
    relay_log = scratch / "relay.log"
    out = subprocess.run([str(cli), "_ssh-log", str(relay_log), "--",
                          "cmd", "/c", "echo shown & echo logged 1>&2 & exit 5"],
                         env=env, capture_output=True, text=True, timeout=60)
    logged = relay_log.read_text(errors="replace") if relay_log.exists() else ""
    log(f"relay: exit {out.returncode}, stdout {out.stdout.strip()!r}, log {logged.strip()!r}")
    if out.returncode != 5 or "shown" not in out.stdout or logged.strip() != "logged":
        raise SystemExit("the ssh log relay does not work in the bundle")

    artifacts.mkdir(parents=True, exist_ok=True)
    app_log = artifacts / "app.log"
    with app_log.open("w") as handle:
        proc = subprocess.Popen([str(cli), "--verbose", str(config)], env=env,
                                stdout=handle, stderr=subprocess.STDOUT)
    try:
        end = time.monotonic() + 90
        while not windows_of(proc.pid):
            if proc.poll() is not None:
                raise SystemExit(f"the app exited ({proc.returncode}) before showing a window")
            if time.monotonic() > end:
                raise SystemExit("no window within 90 s")
            time.sleep(1)
        time.sleep(3)
        windows = windows_of(proc.pid)
        log(f"window: {[title for _hwnd, title in windows]}")
        text = app_log.read_text(errors="replace")
        if "gtkghostty loaded" not in text:
            raise SystemExit("the Test Terminal widget did not load (see app.log)")
        for hwnd, _title in windows:
            ctypes.windll.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        try:
            code = proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            raise SystemExit("closing the window did not end the app within 30 s")
        if code != 0:
            raise SystemExit(f"the app exited with {code}")
        log("closed with exit 0")
    finally:
        if proc.poll() is None:
            proc.kill()
        shutil.rmtree(scratch, ignore_errors=True)


def main() -> int:
    if sys.platform != "win32":
        raise SystemExit("Windows only")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("app", type=Path)
    parser.add_argument("--artifacts", type=Path, default=Path("smoke"))
    args = parser.parse_args()
    run(args.app.resolve(), args.artifacts.resolve())
    log("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
