"""Ophis runtime activation.

The Ophis fork activates its env-driven capabilities at interpreter startup, so
setting a flag is enough -- no import, no call. Guarded so it does nothing (and
does not import ophis) unless a flag is set, which keeps build/regen tooling and
flag-free runs untouched.

  OPHIS_SMART_ERRORS=1  -> install the smart-errors excepthook (uncaught only)
  OPHIS_LIVE_HEAL=1     -> install a process-wide model-backed resolve handler

posit needs nothing here: the interpreter self-bootstraps its resolver on first
use (see __ophis_posit__ in Python/bltinmodule.c).

Global live healing is safe to run process-wide because its handler heals only a
failure that would otherwise go UNCAUGHT: if the program's own try/except is
about to catch it (EAFP control flow), the handler declines before touching the
model. It does change control flow for genuinely uncaught failures, by design;
see docs/findings/live-healing-global.md.
"""
import os as _os

if _os.environ.get("OPHIS_SMART_ERRORS"):
    try:
        from ophis.harness.apps.smart_errors import enable_from_env
        enable_from_env()        # model loads lazily on the first uncaught error
    except Exception:
        pass

if _os.environ.get("OPHIS_LIVE_HEAL"):
    try:
        from ophis.harness.apps.live_heal import make_handler
        from ophis.resolve import set_handler
        set_handler(make_handler())   # lazy model; declines would-be-caught failures
    except Exception:
        pass
