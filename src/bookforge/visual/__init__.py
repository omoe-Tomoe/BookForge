"""Visual diff rendering, explicit CJK font registry, vector chart & OCR image localization."""

from bookforge.visual.chart_localizer import ChartLocalizer
from bookforge.visual.diff_renderer import VisualDiffRenderer
from bookforge.visual.font_registry import FontMatch, FontRegistry
from bookforge.visual.image_localizer import (
    ImageLocalizationManifest,
    ImageLocalizer,
    ImageTextRegion,
    apply_region_patches,
    load_manifests,
    save_manifests,
    scan_manifest_defects,
)

__all__ = [
    "ChartLocalizer",
    "FontMatch",
    "FontRegistry",
    "ImageLocalizationManifest",
    "ImageLocalizer",
    "ImageTextRegion",
    "VisualDiffRenderer",
    "apply_region_patches",
    "load_manifests",
    "save_manifests",
    "scan_manifest_defects",
]
