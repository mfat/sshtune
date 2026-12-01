# The .app's entry point: the same dispatch as ``python -m sshtune``
# (the window, or the check and lint commands).
import runpy

runpy.run_module("sshtune", run_name="__main__", alter_sys=True)
