"""Optional heavy academic PDF parser plugins (MinerU, Docling)."""

from bookforge.parsers.plugins.docling import DoclingPdfParser
from bookforge.parsers.plugins.mineru import MinerUPdfParser

__all__ = ["DoclingPdfParser", "MinerUPdfParser"]
