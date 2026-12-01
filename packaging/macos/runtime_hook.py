# Runs before sshtune in the frozen .app: point GTK, GI and GLib at the
# bundle's own copies. Adapted from SSH Pilot's hook-gtk_runtime.py.
import os
import sys
from pathlib import Path

if sys.platform == "darwin":
    contents = Path(sys.executable).resolve().parent.parent      # .app/Contents
    resources = contents / "Resources"
    frameworks = contents / "Frameworks"

    # PyInstaller's GI hooks rewrite library paths in their own copies
    # (gi_typelibs); the raw Homebrew ones (girepository-1.0) come after.
    typelibs = [resources / "gi_typelibs", frameworks / "gi_typelibs",
                resources / "girepository-1.0", frameworks / "girepository-1.0"]
    os.environ["GI_TYPELIB_PATH"] = os.pathsep.join(str(p) for p in typelibs if p.is_dir())

    schemas = resources / "share" / "glib-2.0" / "schemas"
    if schemas.is_dir():
        os.environ["GSETTINGS_SCHEMA_DIR"] = str(schemas)
    share = resources / "share"
    if share.is_dir():
        os.environ["XDG_DATA_DIRS"] = str(share)

    loaders = resources / "lib" / "gdk-pixbuf-2.0" / "2.10.0"
    if (loaders / "loaders.cache").is_file():
        os.environ["GDK_PIXBUF_MODULE_FILE"] = str(loaders / "loaders.cache")
        os.environ["GDK_PIXBUF_MODULEDIR"] = str(loaders / "loaders")

    os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = str(frameworks)
    os.environ.pop("LD_LIBRARY_PATH", None)

    # A Finder launch gets launchd's PATH; ssh is /usr/bin/ssh either way,
    # but a ProxyCommand may name Homebrew tools.
    path = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    for extra in ("/usr/bin", "/bin", "/usr/sbin", "/sbin", "/opt/homebrew/bin", "/usr/local/bin"):
        if extra not in path:
            path.append(extra)
    os.environ["PATH"] = os.pathsep.join(path)
