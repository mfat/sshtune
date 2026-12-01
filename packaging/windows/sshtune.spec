# sshtune.spec: the Windows build (python.org Python + gvsbuild GTK 4).
#
#   powershell -File packaging\windows\build.ps1
#
# One Analysis, two executables in one folder:
#   sshtune.exe      windowed: the app
#   sshtune-cli.exe  console:  sshtune check / sshtune lint (a windowed exe
#                    has no stdout to print to)
# The gtkghostty widget (the Test Terminal) and its ghostty-vt.dll come from
# vendor/gtk (scripts/fetch-gtk.py). Adapted from SSH Pilot's
# sshpilot-windows.spec; see NOTICE.

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules
from PyInstaller.utils.hooks.gi import GiModuleInfo

ROOT = Path(SPECPATH).resolve().parents[1]
# collect_submodules("sshtune") imports the package: without this it finds
# nothing, quietly, and the bundle has no sshtune at all.
sys.path.insert(0, str(ROOT / "src"))
VENDOR = ROOT / "vendor"
icon_file = ROOT / "packaging" / "windows" / "sshtune.ico"


def _require(path: Path, hint: str) -> str:
    if not path.is_file():
        raise SystemExit(f"missing {path}: {hint}")
    return str(path)


datas = collect_data_files("sshtune")            # icons; translations once there are any
# The app's own icon: the Linux packages install it into the system's icon
# theme; here it goes where the app adds its icons to the theme.
datas.append((str(ROOT / "data" / "icons" / "hicolor" / "scalable" / "apps" / "io.github.mfat.sshtune.svg"),
              "sshtune/data/icons/hicolor/scalable/apps"))
for name in ("LICENSE", "NOTICE"):
    datas.append((str(ROOT / name), "share/licenses/sshtune"))

# gtkghostty: no stock PyInstaller hook knows the namespace. Required: every
# package ships the Test Terminal.
ghostty = GiModuleInfo("GtkGhostty", "1")
if not ghostty.available:
    raise SystemExit("missing GtkGhostty-1 typelib: run scripts/fetch-gtk.py")
binaries, ghostty_datas, ghostty_hiddenimports = ghostty.collect_typelib_data()
binaries.append((_require(VENDOR / "gtk" / "bin" / "ghostty-vt.dll", "run scripts/fetch-gtk.py"), "."))
datas += ghostty_datas
for name in ("COPYING", "NOTICE"):
    datas.append((_require(VENDOR / "gtk" / "share" / "licenses" / "gtkghostty" / name,
                           "run scripts/fetch-gtk.py"), "share/licenses/gtkghostty"))

sshtune_modules = collect_submodules("sshtune")
if "sshtune.__main__" not in sshtune_modules:
    raise SystemExit(f"collect_submodules('sshtune') found {len(sshtune_modules)} modules, no __main__")
hiddenimports = sshtune_modules + collect_submodules("gi") + ghostty_hiddenimports
hiddenimports += ["gi._gi_cairo", "gi.repository.cairo", "cairo",
                  "gi.repository.Gtk", "gi.repository.Gdk", "gi.repository.Adw",
                  "gi.repository.GtkSource"]       # GtkGhostty: collected above

a = Analysis(
    [str(ROOT / "packaging" / "macos" / "entry.py")],     # the same entry point
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hooksconfig={"gi": {
        "module-versions": {"Gtk": "4.0", "Gdk": "4.0", "GtkSource": "5", "Adw": "1"},
        "icons": ["Adwaita", "hicolor"],
        "themes": ["Adwaita"],
    }},
    excludes=["tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data)
common = dict(exclude_binaries=True, upx=False,
              icon=str(icon_file) if icon_file.is_file() else None)
gui = EXE(pyz, a.scripts, [], name="sshtune", console=False, **common)
cli = EXE(pyz, a.scripts, [], name="sshtune-cli", console=True, **common)
coll = COLLECT(gui, cli, a.binaries, a.zipfiles, a.datas, strip=False, upx=False, name="sshtune")
