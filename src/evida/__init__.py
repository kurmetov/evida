"""evida: file-based research & experiment tracking with a local offline browser."""

from .tracking import FORMAT_VERSION, VERDICTS, Run, find_repo, record_run, wrap_command

__version__ = "0.2.0"
__all__ = ["FORMAT_VERSION", "VERDICTS", "Run", "__version__", "find_repo", "record_run", "wrap_command"]
