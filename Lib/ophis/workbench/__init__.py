"""The workbench: an external agent (Claude Code over MCP) or a human operating
a live Ophis process from inside. Activation: OPHIS_WORKBENCH=1 + import ophis,
`python -m ophis.workbench run script.py`, serve()/serving(), or a breakpoint()
that starts the server on demand. See
the design notes."""
from ophis.workbench.entry import breakpointhook, make_handler
from ophis.workbench.server import ensure_serving, serve, serving, stop
from ophis.workbench.session import current

__all__ = ["breakpointhook", "make_handler", "ensure_serving", "serve", "serving", "stop", "current"]
