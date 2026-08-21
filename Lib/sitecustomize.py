"""Ophis runtime activation.

The Ophis fork activates its safe, env-driven capabilities at interpreter
startup, so setting a flag is enough -- no import, no call. Guarded so it does
nothing (and does not import ophis) unless a flag is set, which keeps build/regen
tooling and flag-free runs untouched.

  OPHIS_SMART_ERRORS=1  -> install the smart-errors excepthook (uncaught only)

posit needs nothing here: the interpreter self-bootstraps its resolver on first
use (see __ophis_posit__ in Python/bltinmodule.c).

Live healing is deliberately NOT activated here. A process-wide resolve handler
fires for every failing operation, including the control-flow exceptions the
interpreter and stdlib rely on (dict misses, hasattr, EAFP try/except), so it is
only safe when scoped to code you wrote: use `with ophis...live_healing():`.
"""
import os as _os

if _os.environ.get("OPHIS_SMART_ERRORS"):
    try:
        from ophis.harness.apps.smart_errors import enable_from_env
        enable_from_env()        # model loads lazily on the first uncaught error
    except Exception:
        pass                     # best-effort; a broken import must not break every run
