# sshtune.spec: the macOS .app, from the Homebrew GTK stack.
# Built by packaging/macos/build-app.sh, which also closes the dylib graph,
# signs (ad hoc) and makes the DMG. Adapted from SSH Pilot's spec.
import glob
import os
import platform
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, os.pardir, os.pardir))
sys.path.insert(0, os.path.join(ROOT, "src"))
from sshtune import __version__  # noqa: E402

homebrew = "/opt/homebrew" if platform.machine() == "arm64" else "/usr/local"
hb_lib = f"{homebrew}/lib"
hb_share = f"{homebrew}/share"
icon_file = os.path.join(ROOT, "build", "macos", "sshtune.icns")

# GI typelibs dlopen bare sonames from Contents/Frameworks/ (dest "."):
# a nested Frameworks/Frameworks/ is invisible to them. dylib_closure.py
# copies in whatever these pull in and the list misses.
patterns = [
    "libadwaita-1.*.dylib",
    "libappstream.*.dylib",
    "libgtk-4.*.dylib",
    "libgdk_pixbuf-2.0.*.dylib",
    "libgtksourceview-5.*.dylib",
    # The Test Terminal widget; libghostty-vt is linked into it statically.
    "libgtkghostty-1.*.dylib",
    "libgraphene-1.0.*.dylib",
    "libpango-1.*.dylib",
    "libpangocairo-1.*.dylib",
    "libharfbuzz.*.dylib",
    "libfribidi.*.dylib",
    "libcairo.*.dylib",
    "libcairo-gobject.*.dylib",
    "libgobject-2.0.*.dylib",
    "libglib-2.0.*.dylib",
    "libgio-2.0.*.dylib",
    "libgmodule-2.0.*.dylib",
    "libintl.*.dylib",
    "libffi.*.dylib",
]
binaries = [(path, ".") for pattern in patterns for path in glob.glob(os.path.join(hb_lib, pattern))]
if not any("libgtkghostty-1" in path for path, _dest in binaries):
    raise SystemExit("libgtkghostty-1 is not in the Homebrew prefix: build it first "
                     "(scripts/build-gtkghostty.sh $(brew --prefix))")

datas = [(path, "girepository-1.0") for path in glob.glob(f"{hb_lib}/girepository-1.0/*.typelib")]
datas += [
    (f"{hb_share}/glib-2.0/schemas", "Resources/share/glib-2.0/schemas"),
    (f"{hb_share}/icons/Adwaita", "Resources/share/icons/Adwaita"),
    (f"{hb_share}/icons/hicolor/index.theme", "Resources/share/icons/hicolor"),
    (f"{hb_share}/gtk-4.0", "Resources/share/gtk-4.0"),
]
for name in ("gtksourceview-5", "libadwaita-1"):
    if os.path.isdir(f"{hb_share}/{name}"):
        datas.append((f"{hb_share}/{name}", f"Resources/share/{name}"))
if os.path.isdir(f"{hb_lib}/gdk-pixbuf-2.0/2.10.0"):
    datas.append((f"{hb_lib}/gdk-pixbuf-2.0/2.10.0", "Resources/lib/gdk-pixbuf-2.0/2.10.0"))
# sshtune's own icons (src/sshtune/data) and, once there are any, its
# translations (src/sshtune/locale).
datas += collect_data_files("sshtune")
# The app's own icon: the Linux packages install it into the system's icon
# theme; here it goes where the app adds its icons to the theme.
datas.append((os.path.join(ROOT, "data", "icons", "hicolor", "scalable", "apps", "io.github.mfat.sshtune.svg"),
              "sshtune/data/icons/hicolor/scalable/apps"))
# Licences of the bundled terminal widget and of libghostty-vt.
for licence in ("COPYING", "NOTICE"):
    datas.append((os.path.join(ROOT, "subprojects", "gtkghostty", licence),
                  "Resources/share/licenses/gtkghostty"))
for licence in ("LICENSE", "third-party.json"):
    path = f"{hb_share}/licenses/libghostty-vt/{licence}"
    if os.path.exists(path):
        datas.append((path, "Resources/share/licenses/libghostty-vt"))
for licence in ("LICENSE", "NOTICE"):
    datas.append((os.path.join(ROOT, licence), "Resources/share/licenses/sshtune"))

# The CLI (check, lint) and the GUI modules are imported lazily.
sshtune_modules = collect_submodules("sshtune")
if "sshtune.__main__" not in sshtune_modules:
    raise SystemExit(f"collect_submodules('sshtune') found {len(sshtune_modules)} modules, no __main__")
hiddenimports = sshtune_modules + collect_submodules("gi")
hiddenimports += ["gi.repository.Gtk", "gi.repository.Gdk", "gi.repository.Adw",
                  "gi.repository.GtkSource", "gi.repository.GtkGhostty"]

a = Analysis(
    [os.path.join(SPECPATH, "entry.py")],
    pathex=[os.path.join(ROOT, "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[os.path.join(SPECPATH, "hooks")],
    hooksconfig={"gi": {
        "module-versions": {"Gtk": "4.0", "Gdk": "4.0", "GtkSource": "5"},
        "icons": ["Adwaita"],
        "themes": ["Adwaita"],
    }},
    runtime_hooks=[os.path.join(SPECPATH, "runtime_hook.py")],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="sshtune",
          icon=icon_file if os.path.exists(icon_file) else None, console=False)
coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, strip=False, upx=False, name="sshtune")
app = BUNDLE(
    coll,
    name="sshtune.app",
    icon=icon_file if os.path.exists(icon_file) else None,
    bundle_identifier="io.github.mfat.sshtune",
    version=__version__,
    info_plist={
        "CFBundleName": "sshtune",
        "CFBundleDisplayName": "sshtune",
        "CFBundleShortVersionString": __version__,
        "NSHighResolutionCapable": True,
        # The Homebrew dylibs carry the runner's macOS as their minimum
        # (LC_BUILD_VERSION minos 14.0 on macos-15): an older system gets
        # the Finder's "requires a newer version" instead of a dyld crash.
        "LSMinimumSystemVersion": "14.0",
    },
)
# No codesign here: build-app.sh signs once, after the last change to the bundle.
