"""The workbench: an outside operator (an agent, or a person) answering for a
live Ophis process that is parked at a breakpoint or at a failing operation.

`enable()` (or OPHIS_WORKBENCH=1 / -X ophis_workbench at interpreter startup, or
`python -m ophis.workbench run script.py`) installs the breakpoint hook and the failure
handler. Nothing listens in the process: when it parks it connects out to the
tool's Unix socket and answers requests until it is released. See channel.py for
the wire format and the design notes
in the examples repository for the design.
"""
from ophis.workbench.entry import WorkbenchDisabled, breakpointhook, disable, enable, enabled, make_handler
from ophis.workbench.session import current

__all__ = ["WorkbenchDisabled", "breakpointhook", "make_handler", "enable", "disable", "enabled", "current"]
