"""Ophis runtime activation.

The Ophis fork activates its env-driven capabilities at interpreter startup, so
setting a flag is enough -- no import, no call. Guarded so it does nothing (and
does not import ophis) unless a flag is truthy, which keeps build/regen tooling
and flag-free (or explicitly-off) runs untouched.

  OPHIS_SMART_ERRORS=1  -> install the smart-errors excepthook (uncaught only)
  OPHIS_LIVE_HEAL=1     -> install a process-wide model-backed resolve handler

A flag is ON only for 1/true/yes/on (matching ophis.runtime.flag); OPHIS_LIVE_HEAL=0
or =false is OFF. posit needs nothing here: the interpreter self-bootstraps its
resolver on first use (see __ophis_posit__ in Python/bltinmodule.c).

Global live healing heals only a failure that would otherwise go UNCAUGHT (it
declines the program's own try/except control flow); see
docs/findings/live-healing-global.md.
"""
import os as _os


def _on(name):
    return _os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


if _on("OPHIS_SMART_ERRORS"):
    try:
        from ophis.harness.apps.smart_errors import install_excepthook
        install_excepthook()          # model loads lazily on the first uncaught error
    except Exception:
        pass

if _on("OPHIS_LIVE_HEAL"):
    try:
        from ophis.harness.apps.live_heal import make_handler
        from ophis.resolve import set_handler
        set_handler(make_handler())   # lazy model; declines would-be-caught failures
    except Exception:
        pass
