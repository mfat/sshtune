# GtkGhostty (the Test Terminal widget) has no stock PyInstaller hook. This
# is the stock pattern (hook-gi.repository.Adw.py): it collects the library
# and, on macOS, rewrites the typelib's library path to @loader_path, so GI
# loads the bundled copy rather than the build machine's Homebrew one.
from PyInstaller.utils.hooks.gi import GiModuleInfo


def hook(hook_api):
    module_info = GiModuleInfo("GtkGhostty", "1", hook_api=hook_api)
    if not module_info.available:
        raise SystemExit("GtkGhostty-1 typelib not found: the .app would have no Test Terminal")
    binaries, datas, hiddenimports = module_info.collect_typelib_data()
    hook_api.add_datas(datas)
    hook_api.add_binaries(binaries)
    hook_api.add_imports(*hiddenimports)
