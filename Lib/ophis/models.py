"""Where the model weights are, and what to do when they are not there."""
from __future__ import annotations

from pathlib import Path


class ModelNotInstalled(FileNotFoundError):
    """The model weights file does not exist.  Nothing downloads implicitly;
    the one-time setup command fetches the weights."""


def require_installed(path) -> Path:
    """`path` as a Path, or ModelNotInstalled naming the setup command."""
    path = Path(path)
    if not path.is_file():
        raise ModelNotInstalled(
            f"The model file {path} is not installed. Run `python -m ophis.setup` "
            "once to download it, or `python -m ophis.setup --from FILE` to use a "
            "file you already have.")
    return path
