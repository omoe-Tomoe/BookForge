"""Document parsers, anchor protection, triage engine, and optional academic plugins."""

from bookforge.parsers.anchors import AnchorProtector
from bookforge.parsers.base import (
    BaseParser,
    BasePdfParser,
    get_pdf_parser,
    list_pdf_parsers,
    register_pdf_parser,
)
from bookforge.parsers.epub_parser import EpubParser
from bookforge.parsers.pdf_spatial import PdfSpatialParser
from bookforge.parsers.plugins import DoclingPdfParser, MinerUPdfParser
from bookforge.parsers.triage import TriageEngine

__all__ = [
    "AnchorProtector",
    "BaseParser",
    "BasePdfParser",
    "DoclingPdfParser",
    "EpubParser",
    "MinerUPdfParser",
    "PdfSpatialParser",
    "TriageEngine",
    "get_pdf_parser",
    "list_pdf_parsers",
    "register_pdf_parser",
]
