"""Output renderers."""
from .paired import write_paired_debug
from .visual import write_html

__all__ = ["write_html", "write_paired_debug"]
