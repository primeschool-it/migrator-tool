"""Logging configuration - simplified version."""

import logging
from rich.console import Console
from rich.logging import RichHandler

console = Console()


def configure_logging() -> None:
    """Configure logging with Rich."""
    logging.basicConfig(
        format="%(message)s",
        handlers=[RichHandler(console=console, rich_tracebacks=True)],
        level=logging.INFO,
    )


def get_logger(name: str):
    """Get a logger."""
    return logging.getLogger(name)
