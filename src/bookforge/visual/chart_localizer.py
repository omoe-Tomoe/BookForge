"""Vector chart localization redraw workflow with explicit Noto CJK + DejaVu Sans registration."""

from __future__ import annotations

import warnings
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from bookforge.schemas import ChartSpec
from bookforge.visual.font_registry import FontRegistry

DEFAULT_PALETTE: tuple[str, ...] = (
    "#1f4068",
    "#3b82f6",
    "#0d9488",
    "#d97706",
    "#dc2626",
    "#6366f1",
)


class ChartLocalizer:
    """Redraws localized Chinese charts as crisp PNG + SVG with zero missing-glyph warnings."""

    def __init__(self, font_registry: FontRegistry | None = None) -> None:
        self.font_registry = font_registry or FontRegistry()

    def redraw(
        self,
        spec: ChartSpec,
        output_png: Path,
        output_svg: Path | None = None,
    ) -> dict[str, Any]:
        output_png.parent.mkdir(parents=True, exist_ok=True)
        if output_svg is not None:
            output_svg.parent.mkdir(parents=True, exist_ok=True)

        registered_fonts = self.font_registry.configure_matplotlib()
        glyph_warnings: list[str] = []

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")

            fig, ax = plt.subplots(figsize=(spec.width_inches, spec.height_inches), dpi=spec.dpi)
            fig.patch.set_facecolor("#ffffff")
            ax.set_facecolor("#fafbfc")

            categories = spec.categories
            n_cat = len(categories)
            x = np.arange(n_cat)

            if spec.chart_type in ("bar", "grouped_bar"):
                n_series = max(1, len(spec.series))
                width = min(0.72 / n_series, 0.36) if n_series > 1 else 0.52
                for idx, ser in enumerate(spec.series):
                    offset = (idx - (n_series - 1) / 2.0) * width
                    color = ser.color or DEFAULT_PALETTE[idx % len(DEFAULT_PALETTE)]
                    bars = ax.bar(
                        x + offset,
                        ser.values,
                        width=width * 0.92,
                        label=ser.label,
                        color=color,
                        edgecolor="#ffffff",
                        linewidth=0.8,
                        zorder=3,
                    )
                    for bar in bars:
                        h = bar.get_height()
                        ax.annotate(
                            f"{h:g}",
                            xy=(bar.get_x() + bar.get_width() / 2.0, h),
                            xytext=(0, 3),
                            textcoords="offset points",
                            ha="center",
                            va="bottom",
                            fontsize=8.5,
                            color="#334155",
                        )
            elif spec.chart_type == "line":
                for idx, ser in enumerate(spec.series):
                    color = ser.color or DEFAULT_PALETTE[idx % len(DEFAULT_PALETTE)]
                    ax.plot(
                        x,
                        ser.values,
                        marker="o",
                        linewidth=2.2,
                        markersize=6,
                        label=ser.label,
                        color=color,
                        zorder=3,
                    )
                    for xi, yi in zip(x, ser.values, strict=False):
                        ax.annotate(
                            f"{yi:g}",
                            xy=(xi, yi),
                            xytext=(0, 6),
                            textcoords="offset points",
                            ha="center",
                            fontsize=8.5,
                            color="#334155",
                        )

            ax.set_title(spec.title, fontsize=13, fontweight="bold", color="#162447", pad=12)
            if spec.x_label:
                ax.set_xlabel(spec.x_label, fontsize=10, color="#334155", labelpad=6)
            if spec.y_label:
                ax.set_ylabel(spec.y_label, fontsize=10, color="#334155", labelpad=6)

            if categories:
                ax.set_xticks(x)
                ax.set_xticklabels(categories, fontsize=9.5, color="#1e293b")

            ax.grid(axis="y", linestyle="--", alpha=0.45, color="#94a3b8", zorder=0)
            ax.spines["top"].set_visible(False)
            ax.spines["right"].set_visible(False)
            ax.spines["left"].set_color("#cbd5e1")
            ax.spines["bottom"].set_color("#cbd5e1")

            if len(spec.series) > 1 or (spec.series and spec.series[0].label):
                ax.legend(frameon=True, facecolor="#ffffff", edgecolor="#e2e8f0", fontsize=9)

            for ann in spec.annotations:
                ax.annotate(
                    str(ann.get("text", "")),
                    xy=(ann.get("x", 0), ann.get("y", 0)),
                    xytext=(ann.get("dx", 0), ann.get("dy", 14)),
                    textcoords="offset points",
                    fontsize=8.5,
                    color="#0f172a",
                )

            fig.tight_layout()
            fig.savefig(str(output_png), dpi=spec.dpi)
            if output_svg is not None:
                fig.savefig(str(output_svg), format="svg")
            plt.close(fig)

            for w in caught:
                msg = str(w.message)
                if "missing from font" in msg.lower() or "glyph" in msg.lower():
                    glyph_warnings.append(msg)

        return {
            "registered_fonts": registered_fonts,
            "glyph_missing_warnings": glyph_warnings,
            "passed": len(glyph_warnings) == 0,
        }
