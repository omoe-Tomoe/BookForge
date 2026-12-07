"""Visual diff rendering, explicit CJK font registry, and vector chart localization."""

from bookforge.visual.chart_localizer import ChartLocalizer
from bookforge.visual.diff_renderer import VisualDiffRenderer
from bookforge.visual.font_registry import FontMatch, FontRegistry

__all__ = [
    "ChartLocalizer",
    "FontMatch",
    "FontRegistry",
    "VisualDiffRenderer",
]
