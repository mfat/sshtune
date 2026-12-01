# Without this, PyInstaller treats gi.repository.GtkGhostty as missing and
# never runs ../hook-gi.repository.GtkGhostty.py: the bundle then shipped
# the raw typelib, which names the library without a path (stock pattern,
# as PyInstaller's own pre-safe-import hooks for gi.repository modules).
def pre_safe_import_module(api):
    api.add_runtime_module(api.module_name)
