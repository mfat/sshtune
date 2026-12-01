"""Check a bundled sshtune under AppRun's environment.

Run by build-appimage.sh against the AppDir and by test-appimage.sh against a
finished AppImage (mounted and extracted): the bundled interpreter reads this
from stdin with the AppDir as argv[1], after sourcing AppRun minus its exec
line, with SSHTUNE_APPIMAGE_LIBC naming the C library AppRun was told to use.
Exits non-zero with an assertion on the first thing that is wrong.
(Adapted from SSH Pilot's smoke-test.py.)
"""
import os
import subprocess
import sys
import tempfile
import time

appdir = sys.argv[1]
assert sys.executable.startswith(appdir), sys.executable

# Which libc.so.6 is really mapped, not which one AppRun meant to pick.
with open("/proc/self/maps", encoding="utf-8") as maps:
    libc_paths = {line.split()[-1] for line in maps if line.rstrip().endswith("/libc.so.6")}
bundled_libc = os.path.join(appdir, "usr", "lib", "libc", "libc.so.6")
libc_mode = os.environ.get("SSHTUNE_APPIMAGE_LIBC", "auto")
if libc_mode not in ("host", "bundled"):
    libc_mode = "bundled" if sys.executable.endswith("/python3-bundled-libc") else "host"
print("smoke test: %s C library" % libc_mode)
if libc_mode == "bundled":
    assert libc_paths == {bundled_libc}, libc_paths
    assert sys.executable.endswith("/python3-bundled-libc"), sys.executable
else:
    assert bundled_libc not in libc_paths, libc_paths

for variable, expected in (
    ("GI_TYPELIB_PATH", "GtkGhostty-1.typelib"),
    ("GSETTINGS_SCHEMA_DIR", "gschemas.compiled"),
    ("GIO_MODULE_DIR", None),
):
    value = os.environ.get(variable)
    assert value and value.startswith(appdir), "%s=%r" % (variable, value)
    assert os.path.isdir(value), "%s=%r is not a directory" % (variable, value)
    if expected:
        assert os.path.exists(os.path.join(value, expected)), "%s has no %s" % (variable, expected)

import gi

for namespace, version in (("Gtk", "4.0"), ("Gdk", "4.0"), ("Adw", "1"),
                           ("GtkSource", "5"), ("GtkGhostty", "1"), ("GdkPixbuf", "2.0")):
    gi.require_version(namespace, version)
from gi.repository import GdkPixbuf, GLib, GtkGhostty  # noqa: F401

formats = {fmt.get_name() for fmt in GdkPixbuf.Pixbuf.get_formats()}
assert "svg" in formats, sorted(formats)        # the app icon is an SVG
# A loader being listed is not one that works: load the app's own icon, as
# GTK will (it needs the host's shared-mime-info to recognise the format).
GdkPixbuf.Pixbuf.new_from_file(os.path.join(appdir, "io.github.mfat.sshtune.svg"))

import sshtune
from sshtune import build_config
from sshtune.gtk.terminal_support import terminal_module

assert sshtune.__file__.startswith(appdir), sshtune.__file__
assert build_config.LOCALEDIR.startswith(appdir), build_config.LOCALEDIR
assert terminal_module() is not None, "the Test Terminal widget does not load"

# ssh gets the host's environment, not AppRun's paths.
from sshtune.core import connection_test as ct

env = ct.ssh_environment()
for variable in ("GI_TYPELIB_PATH", "GIO_MODULE_DIR", "GSETTINGS_SCHEMA_DIR",
                 "GDK_PIXBUF_MODULE_FILE", "APPDIR", "SSHTUNE_APPIMAGE_VARS"):
    assert variable not in env, "%s would leak into ssh" % variable

# The host's ssh answers through the bundled core (ssh -G), on a scratch
# configuration: nothing of the user's is read.
from sshtune.core.ssh_config_draft import DraftContext, evaluate_draft
from sshtune.models import EvaluateSshConfigDraftRequest

work = tempfile.mkdtemp(prefix="sshtune-smoke-")
config = os.path.join(work, "config")
with open(config, "w") as handle:
    handle.write("Host web\n    HostName 10.0.0.5\n    User deploy\n")
evaluation = evaluate_draft(
    EvaluateSshConfigDraftRequest(text=open(config).read(), host="web"), DraftContext(config))
assert evaluation.evaluated, evaluation.errors
values = {v.key: v.value for v in evaluation.values}
assert values["hostname"] == "10.0.0.5" and values["user"] == "deploy", values

# What the Test Terminal starts gets the same host environment: a program
# spawned on the bundled widget's PTY records it.
out = os.path.join(work, "env")
term_env = ["%s=%s" % item for item in env.items()]
pty = GtkGhostty.Pty.spawn(["/bin/sh", "-c", "env > '%s'" % out], term_env, None, 80, 24)
loop, done = GLib.MainLoop(), []
pty.connect("exited", lambda *_a: (done.append(1), loop.quit()))
GLib.timeout_add_seconds(20, loop.quit)
loop.run()
assert done, "the PTY program did not exit"
spawned = open(out).read()
for variable in ("GI_TYPELIB_PATH", "APPDIR", "SSHTUNE_APPIMAGE_VARS"):
    assert "\n%s=" % variable not in "\n" + spawned, "%s leaked into the terminal" % variable

if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
    gi.require_version("Gtk", "4.0")
    from sshtune.app import SshtuneApplication

    os.environ["XDG_CONFIG_HOME"] = os.path.join(work, "xdg")
    app = SshtuneApplication([config])
    result = {}

    def run(_app):
        window = app.window_for(config)
        context = GLib.MainContext.default()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not (
                window._loaded and window._evaluation is not None):
            context.iteration(False)
            time.sleep(0.02)
        result["loaded"] = window._loaded
        result["evaluated"] = bool(window._evaluation and window._evaluation.evaluated)
        app.quit()

    app.connect("activate", lambda a: GLib.idle_add(lambda: (run(a), False)[1]))
    app.run([sys.argv[0]])
    assert result == {"loaded": True, "evaluated": True}, result
    print("smoke test ok: the window opened and OpenSSH answered")
else:
    print("smoke test: no display, the window not opened")

print("smoke test ok: sshtune %s" % sshtune.__version__)
