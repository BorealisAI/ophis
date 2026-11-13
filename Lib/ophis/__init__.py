__version__ = "0.6.8"

# Importing ophis registers the posit resolver. This is a cheap, fork-only,
# idempotent side effect: it points the interpreter's posit entry point at the
# default resolver and builds nothing (the brain loads lazily on first posit).
# The fork's __ophis_posit__ builtin imports ophis on first use, so this is what
# makes a bare `posit` work with no import at all, governed by OPHIS_BRAIN /
# OPHIS_SEALED. A no-op on stock Python.
from ophis.substrate import volition as _volition  # noqa: E402,F401

# OPHIS_WORKBENCH=1: start the workbench server at import (localhost, token,
# discovery file). Off by default; a missing `mcp` extra logs one line and does
# nothing, so the program runs normally.
from ophis import runtime as _runtime  # noqa: E402

if _runtime.flag("WORKBENCH"):
    try:
        from ophis.workbench import serve as _wb_serve
        _wb_serve()
    except Exception as _e:   # pragma: no cover - depends on the optional extra
        import sys as _sys
        print(f"ophis workbench: not started ({_e})", file=_sys.stderr)
