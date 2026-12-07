"""Base parser interfaces and pluggable PDF parser registry."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from bookforge.schemas import BookIR


class BaseParser(ABC):
    """Abstract base interface for all document parsers."""

    name: str = "base"

    @abstractmethod
    def parse(self, source_path: Path, book_slug: str, images_dir: Path) -> BookIR:
        """Parse a source book file into Unified BookIR and extract deduplicated images."""


class BasePdfParser(BaseParser):
    """Pluggable PDF parser interface supporting lightweight and academic backends."""

    name: str = "pdf_base"

    @classmethod
    def is_available(cls) -> bool:
        """Return True if optional runtime dependencies for this parser are installed."""
        return True


_PDF_PARSER_REGISTRY: dict[str, type[BasePdfParser]] = {}


def register_pdf_parser(name: str, parser_cls: type[BasePdfParser]) -> None:
    """Register a BasePdfParser subclass under a plugin name."""
    _PDF_PARSER_REGISTRY[name.strip().lower()] = parser_cls


def get_pdf_parser(name: str) -> BasePdfParser:
    """Instantiate a registered PDF parser plugin by name."""
    key = name.strip().lower()
    if key not in _PDF_PARSER_REGISTRY:
        available = ", ".join(sorted(_PDF_PARSER_REGISTRY)) or "(none)"
        raise ValueError(f"Unknown PDF parser plugin '{name}'. Available plugins: {available}")
    return _PDF_PARSER_REGISTRY[key]()


def list_pdf_parsers() -> dict[str, bool]:
    """Return all registered PDF parser plugins and their availability status."""
    return {name: cls.is_available() for name, cls in sorted(_PDF_PARSER_REGISTRY.items())}
