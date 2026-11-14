__version__ = "0.6.8"

# Importing ophis registers the posit resolver. This is a cheap, fork-only,
# idempotent side effect: it points the interpreter's posit entry point at the
# default resolver and builds nothing (the brain loads lazily on first posit).
# The fork's __ophis_posit__ builtin imports ophis on first use, so this is what
# makes a bare `posit` work with no import at all, governed by OPHIS_BRAIN /
# OPHIS_SEALED. A no-op on stock Python.
from ophis.substrate import volition as _volition  # noqa: E402,F401

# OPHIS_WORKBENCH=1: install the workbench's breakpoint hook and failure handler
# at import. Nothing listens and nothing starts: the process connects out to the
# operator's tool only when it parks. Off by default; if the workbench cannot be
# enabled (it was left out of the build, or it is disabled) one line is logged
# and the program runs on.
from ophis import runtime as _runtime  # noqa: E402

import sys as _sys  # noqa: E402

# Under -E and -I the workbench variables are ignored (the other flags are not).
if _runtime.flag("WORKBENCH") and not _sys.flags.ignore_environment:
    try:
        from ophis.workbench import enable as _wb_enable
        _wb_enable()
    except Exception as _e:   # pragma: no cover - depends on the build
        print(f"ophis workbench: not started ({_e})", file=_sys.stderr)
