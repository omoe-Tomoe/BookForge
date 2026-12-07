"""Pixel-accurate image text localization: RapidOCR detection, color-aware inpainting, and CJK rendering."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, ConfigDict, Field

from bookforge.visual.font_registry import FontRegistry

JA_CHAR_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
CJK_NORM_TABLE = str.maketrans(
    {
        "\u30fb": "·",
        "\uff65": "·",
        "\u2195": "↑↓",
        **{chr(0x24B6 + i): f"({chr(65 + i)})" for i in range(26)},  # Ⓐ..Ⓩ -> (A)..(Z)
        **{chr(0x24D0 + i): f"({chr(97 + i)})" for i in range(26)},  # ⓐ..ⓩ -> (a)..(z)
    }
)


class ImageTextRegion(BaseModel):
    """Single clustered text region inside an image asset."""

    model_config = ConfigDict(extra="forbid")

    region_id: str
    bbox: tuple[int, int, int, int] = Field(description="Pixel bbox [x0, y0, x1, y1].")
    line_bboxes: list[tuple[int, int, int, int]] = Field(default_factory=list)
    orientation: str = Field(default="horizontal", pattern="^(horizontal|vertical)$")
    source_text: str
    translated_zh: str = ""
    keep_original: bool = False
    fg_rgb: tuple[int, int, int] = (20, 20, 20)
    bg_rgb: tuple[int, int, int] = (255, 255, 255)
    bg_is_clean: bool = True
    avg_line_height: float = 24.0
    is_bold: bool = False
    align: str = Field(default="left", pattern="^(left|center)$")
    erase_mode: str = Field(
        default="default", pattern="^(default|solid_bg|inpaint_full_box|pill_bg)$"
    )
    extra_erase_boxes: list[tuple[int, int, int, int]] = Field(default_factory=list)
    confidence: float = 1.0


class ImageLocalizationManifest(BaseModel):
    """Extracted & translated regions for one image asset."""

    model_config = ConfigDict(extra="forbid")

    asset_id: str
    source_image: str
    pages: list[int] = Field(default_factory=list)
    width: int
    height: int
    regions: list[ImageTextRegion] = Field(default_factory=list)


def _sample_colors(
    arr: np.ndarray,
    bbox: tuple[int, int, int, int],
) -> tuple[tuple[int, int, int], tuple[int, int, int], bool]:
    """Sample clean background RGB and true foreground ink RGB for a text box."""
    h, w, _ = arr.shape
    x0, y0, x1, y1 = bbox
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(w, x1), min(h, y1)
    if x1 <= x0 or y1 <= y0:
        return (20, 20, 20), (255, 255, 255), True

    # Sample thin ring outside bbox to estimate local background
    pad = 4
    ox0, oy0 = max(0, x0 - pad), max(0, y0 - pad)
    ox1, oy1 = min(w, x1 + pad), min(h, y1 + pad)
    outer = arr[oy0:oy1, ox0:ox1]
    mask_ring = np.ones((oy1 - oy0, ox1 - ox0), dtype=bool)
    mask_ring[y0 - oy0 : y1 - oy0, x0 - ox0 : x1 - ox0] = False
    ring_pixels = outer[mask_ring]
    if len(ring_pixels) < 10:
        ring_pixels = arr[y0:y1, x0:x1].reshape(-1, 3)

    # Background is the median (or high-brightness 75th percentile if mostly light diagram)
    bg_med = np.median(ring_pixels, axis=0)
    bg_rgb = (int(bg_med[0]), int(bg_med[1]), int(bg_med[2]))
    ring_dist = np.linalg.norm(ring_pixels.astype(np.float32) - bg_med.astype(np.float32), axis=1)
    bg_is_clean = bool(np.mean(ring_dist < 35.0) >= 0.80)

    # Foreground ink pixels: pixels inside bbox clearly distinct from bg_rgb.
    # On light/tinted backgrounds (e.g. white or pale yellow callout boxes), ignore
    # pure white/near-white highlights so colored ink (red/blue/black) is sampled accurately.
    patch = arr[y0:y1, x0:x1].reshape(-1, 3).astype(np.float32)
    dists = np.linalg.norm(patch - bg_med.astype(np.float32), axis=1)
    bg_luma = float(np.mean(bg_med))
    if bg_luma > 180.0:
        px_luma = np.mean(patch, axis=1)
        px_sat = np.max(patch, axis=1) - np.min(patch, axis=1)
        non_white = (px_luma < 238.0) | (px_sat > 35.0)
        fg_candidates = patch[(dists > 45.0) & non_white]
        if len(fg_candidates) < 5:
            fg_candidates = patch[(dists > 25.0) & non_white]
    else:
        fg_candidates = patch[dists > 55.0]
        if len(fg_candidates) < 5:
            fg_candidates = patch[dists > 30.0]
    if len(fg_candidates) == 0:
        return (20, 20, 20), bg_rgb, bg_is_clean

    # Take strongest-contrast 45% of foreground pixels to avoid pale anti-aliasing fringe
    cand_dists = np.linalg.norm(fg_candidates - bg_med.astype(np.float32), axis=1)
    thresh = np.percentile(cand_dists, 55)
    core_fg = fg_candidates[cand_dists >= thresh]
    if len(core_fg) == 0:
        core_fg = fg_candidates

    # If saturated colored ink (red/blue/green) makes up >= 25% of core_fg, prefer its median
    # so nearby black diagram borders don't darken red/blue text annotations.
    sat = np.max(core_fg, axis=1) - np.min(core_fg, axis=1)
    colored = core_fg[sat > 55.0]
    chosen = colored if len(colored) >= max(8, int(len(core_fg) * 0.25)) else core_fg
    fg_med = np.median(chosen, axis=0)
    fg_rgb = (int(fg_med[0]), int(fg_med[1]), int(fg_med[2]))
    return fg_rgb, bg_rgb, bg_is_clean


def _has_separating_rule(
    arr: np.ndarray,
    box_a: tuple[int, int, int, int],
    box_b: tuple[int, int, int, int],
    bg_rgb: tuple[int, int, int],
) -> bool:
    """Return True if a horizontal drawing/table border line lies between box_a and box_b."""
    x0 = max(box_a[0], box_b[0])
    x1 = min(box_a[2], box_b[2])
    y0 = box_a[3]
    y1 = box_b[1]
    if x1 - x0 < 20 or y1 <= y0:
        return False
    strip = arr[y0:y1, x0:x1].astype(np.float32)
    bg = np.array(bg_rgb, dtype=np.float32)
    diff = np.linalg.norm(strip - bg, axis=2) > 45.0
    row_cov = np.mean(diff, axis=1)
    return bool(np.any(row_cov > 0.65))


def _color_dist(c1: tuple[int, int, int], c2: tuple[int, int, int]) -> float:
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(c1, c2, strict=True)))


def _cluster_ocr_lines(
    arr: np.ndarray,
    raw_lines: list[dict[str, Any]],
) -> list[ImageTextRegion]:
    """Group horizontally aligned, same-color, adjacent OCR lines into coherent callout blocks."""
    horizontals = [ln for ln in raw_lines if ln["orientation"] == "horizontal"]
    verticals = [ln for ln in raw_lines if ln["orientation"] == "vertical"]

    # Sort horizontal lines top-to-bottom, left-to-right
    horizontals.sort(key=lambda r: (r["bbox"][1], r["bbox"][0]))

    groups: list[list[dict[str, Any]]] = []
    for ln in horizontals:
        best_grp: list[dict[str, Any]] | None = None
        best_score = 1e9
        lx0, ly0, lx1, ly1 = ln["bbox"]
        lh = max(1, ly1 - ly0)
        lw = max(1, lx1 - lx0)

        for grp in groups:
            prev = grp[-1]
            px0, py0, px1, py1 = prev["bbox"]
            ph = max(1, py1 - py0)
            pw = max(1, px1 - px0)

            v_gap = ly0 - py1
            if v_gap < -min(lh, ph) * 0.35 or v_gap > max(lh, ph) * 1.05:
                continue
            height_ratio = lh / ph
            if height_ratio < 0.62 or height_ratio > 1.60:
                continue
            if _color_dist(ln["fg_rgb"], prev["fg_rgb"]) > 85.0:
                continue
            # Require left-alignment OR significant horizontal overlap
            overlap_x = max(0, min(lx1, px1) - max(lx0, px0))
            left_diff = abs(lx0 - px0)
            is_left_aligned = left_diff <= max(lh * 2.2, 42)
            has_overlap = overlap_x >= min(lw, pw) * 0.35
            if not (is_left_aligned or has_overlap):
                continue
            # Never merge pure symbol/number lines (e.g. 'O', '1', '×') into Japanese text blocks
            if bool(JA_CHAR_RE.search(ln["text"])) != bool(JA_CHAR_RE.search(prev["text"])):
                continue
            # Do not merge across a new explicit bullet marker starting a distinct section/callout
            if re.match(r"^[■◆★●【▲]", ln["text"].strip()):
                continue
            # Do not merge across horizontal gridlines / boxes
            if _has_separating_rule(arr, prev["bbox"], ln["bbox"], prev["bg_rgb"]):
                continue

            score = abs(v_gap) + left_diff * 0.5
            if score < best_score:
                best_score = score
                best_grp = grp

        if best_grp is not None:
            best_grp.append(ln)
        else:
            groups.append([ln])

    regions: list[ImageTextRegion] = []
    idx = 0
    for grp in groups:
        idx += 1
        x0 = min(r["bbox"][0] for r in grp)
        y0 = min(r["bbox"][1] for r in grp)
        x1 = max(r["bbox"][2] for r in grp)
        y1 = max(r["bbox"][3] for r in grp)
        merged_text = "\n".join(r["text"] for r in grp)
        avg_lh = float(np.mean([r["bbox"][3] - r["bbox"][1] for r in grp]))
        fg_rgb = grp[0]["fg_rgb"]
        bg_rgb = grp[0]["bg_rgb"]
        bg_clean = all(r["bg_is_clean"] for r in grp)
        conf = float(np.mean([r["score"] for r in grp]))
        keep = not bool(JA_CHAR_RE.search(merged_text))
        regions.append(
            ImageTextRegion(
                region_id=f"r_{idx:03d}",
                bbox=(x0, y0, x1, y1),
                line_bboxes=[r["bbox"] for r in grp],
                orientation="horizontal",
                source_text=merged_text,
                keep_original=keep,
                fg_rgb=fg_rgb,
                bg_rgb=bg_rgb,
                bg_is_clean=bg_clean,
                avg_line_height=round(avg_lh, 1),
                confidence=round(conf, 3),
            )
        )

    for v in verticals:
        idx += 1
        x0, y0, x1, y1 = v["bbox"]
        keep = not bool(JA_CHAR_RE.search(v["text"]))
        regions.append(
            ImageTextRegion(
                region_id=f"r_{idx:03d}",
                bbox=(x0, y0, x1, y1),
                line_bboxes=[v["bbox"]],
                orientation="vertical",
                source_text=v["text"],
                keep_original=keep,
                fg_rgb=v["fg_rgb"],
                bg_rgb=v["bg_rgb"],
                bg_is_clean=v["bg_is_clean"],
                avg_line_height=round(float(x1 - x0), 1),
                confidence=round(float(v["score"]), 3),
            )
        )

    return regions


class ImageLocalizer:
    """Detects Japanese text in diagrams, erases cleanly, and renders crisp Chinese replacements."""

    def __init__(
        self,
        font_registry: FontRegistry | None = None,
        det_limit_side_len: int = 1600,
    ) -> None:
        self.font_registry = font_registry or FontRegistry()
        self.det_limit_side_len = det_limit_side_len
        self._ocr_engine: Any = None

    def _get_ocr(self) -> Any:
        if self._ocr_engine is None:
            from rapidocr import LangRec, RapidOCR  # type: ignore[import-not-found]

            self._ocr_engine = RapidOCR(
                params={
                    "Rec.lang_type": LangRec.JAPAN,
                    "Det.limit_side_len": self.det_limit_side_len,
                }
            )
        return self._ocr_engine

    def extract_regions(
        self,
        asset_id: str,
        image_path: Path,
        pages: list[int] | None = None,
    ) -> ImageLocalizationManifest:
        """Run Japanese OCR on an image and cluster lines into translatable callout regions."""
        pil_img = Image.open(image_path).convert("RGB")
        w, h = pil_img.size
        arr = np.array(pil_img)

        engine = self._get_ocr()
        res = engine(str(image_path))
        raw_lines: list[dict[str, Any]] = []

        if res is not None and getattr(res, "boxes", None) is not None and res.txts:
            for box, txt, score in zip(res.boxes, res.txts, res.scores, strict=False):
                text_clean = str(txt).strip()
                if not text_clean:
                    continue
                xs = [float(pt[0]) for pt in box]
                ys = [float(pt[1]) for pt in box]
                x0, y0 = max(0, math.floor(min(xs))), max(0, math.floor(min(ys)))
                x1, y1 = min(w, math.ceil(max(xs))), min(h, math.ceil(max(ys)))
                bw, bh = max(1, x1 - x0), max(1, y1 - y0)
                orient = "vertical" if (bh > bw * 1.65 and len(text_clean) >= 2) else "horizontal"
                fg_rgb, bg_rgb, bg_clean = _sample_colors(arr, (x0, y0, x1, y1))
                raw_lines.append(
                    {
                        "bbox": (x0, y0, x1, y1),
                        "text": text_clean,
                        "score": float(score),
                        "orientation": orient,
                        "fg_rgb": fg_rgb,
                        "bg_rgb": bg_rgb,
                        "bg_is_clean": bg_clean,
                    }
                )

        regions = _cluster_ocr_lines(arr, raw_lines)
        return ImageLocalizationManifest(
            asset_id=asset_id,
            source_image=str(image_path),
            pages=list(pages or []),
            width=w,
            height=h,
            regions=regions,
        )

    def render_annotated_preview(
        self,
        manifest: ImageLocalizationManifest,
        output_path: Path,
    ) -> Path:
        """Render numbered bounding boxes over the original image for rapid visual audit."""
        img = Image.open(manifest.source_image).convert("RGB")
        draw = ImageDraw.Draw(img)
        font = self._load_font(max(14, min(28, manifest.width // 55)), bold=True)
        for reg in manifest.regions:
            x0, y0, x1, y1 = reg.bbox
            outline = (140, 140, 140) if reg.keep_original else (220, 38, 38)
            draw.rectangle([(x0, y0), (x1, y1)], outline=outline, width=2)
            tag = f"{reg.region_id}{'*' if reg.keep_original else ''}"
            draw.rectangle([(x0, max(0, y0 - 20)), (x0 + 72, y0)], fill=outline)
            draw.text((x0 + 3, max(0, y0 - 19)), tag, fill=(255, 255, 255), font=font)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(str(output_path), format="PNG")
        return output_path

    def apply_translations(
        self,
        manifest: ImageLocalizationManifest,
        output_path: Path,
    ) -> Path:
        """Erase source text cleanly (preserving arrows/borders) and render Chinese text."""
        cv2: Any
        try:
            import cv2  # type: ignore[import-not-found,no-redef]
        except ImportError:
            cv2 = None

        pil_img = Image.open(manifest.source_image).convert("RGB")
        arr = np.array(pil_img)
        h, w, _ = arr.shape

        # Pass 1: Erase ONLY translated regions using line-level tight boxes + border-protected inpainting
        inpaint_mask = np.zeros((h, w), dtype=np.uint8)
        inpaint_radius = 4
        for reg in manifest.regions:
            if reg.keep_original or not reg.translated_zh.strip():
                continue
            boxes_to_erase = list(reg.line_bboxes if reg.line_bboxes else [reg.bbox]) + list(
                reg.extra_erase_boxes
            )
            for bx0, by0, bx1, by1 in boxes_to_erase:
                bw_box = max(1, bx1 - bx0)
                pad_x = (
                    3
                    if (reg.bg_is_clean and all(c > 230 for c in reg.bg_rgb) and bw_box >= 90)
                    else 2
                )
                ex0 = max(0, bx0 - pad_x)
                ey0 = max(0, by0 - 2)
                ex1 = min(w, bx1 + pad_x)
                ey1 = min(h, by1 + 2)
                if ex1 <= ex0 or ey1 <= ey0:
                    continue

                if reg.erase_mode == "solid_bg":
                    arr[ey0:ey1, ex0:ex1] = reg.bg_rgb
                    continue

                if reg.erase_mode == "inpaint_full_box":
                    if cv2 is not None:
                        inpaint_mask[ey0:ey1, ex0:ex1] = 255
                        inpaint_radius = 6
                    else:
                        arr[ey0:ey1, ex0:ex1] = reg.bg_rgb
                    continue

                if reg.erase_mode == "pill_bg":
                    if cv2 is not None:
                        inpaint_mask[ey0:ey1, ex0:ex1] = 255
                        inpaint_radius = 6
                    else:
                        arr[ey0:ey1, ex0:ex1] = reg.bg_rgb
                    continue

                patch = arr[ey0:ey1, ex0:ex1]
                # Re-validate foreground ink color on light/tinted boxes if stored fg looks near-white
                fg_rgb = reg.fg_rgb
                if float(np.mean(reg.bg_rgb)) > 180.0 and float(np.mean(fg_rgb)) > 235.0:
                    fg_rgb, _, _ = _sample_colors(arr, (bx0, by0, bx1, by1))
                bg = np.array(reg.bg_rgb, dtype=np.float32)
                fg_bg_dist = _color_dist(fg_rgb, reg.bg_rgb)
                max_thresh = 20.0 if (reg.bg_is_clean and bool(np.all(bg > 235))) else 32.0
                ink_thresh = max(14.0, min(max_thresh, fg_bg_dist * 0.42))
                dist_bg = np.linalg.norm(patch.astype(np.float32) - bg, axis=2)
                ink = (dist_bg > ink_thresh).astype(np.uint8) * 255

                if cv2 is not None:
                    ph_box, pw_box = ink.shape
                    protected_lines = np.zeros_like(ink)
                    h_len = max(48, int(pw_box * 0.85))
                    v_len = max(48, int(ph_box * 0.90))
                    if pw_box >= h_len:
                        h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (h_len, 1))
                        protected_lines = cv2.bitwise_or(
                            protected_lines, cv2.morphologyEx(ink, cv2.MORPH_OPEN, h_kernel)
                        )
                    if ph_box >= v_len:
                        v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, v_len))
                        protected_lines = cv2.bitwise_or(
                            protected_lines, cv2.morphologyEx(ink, cv2.MORPH_OPEN, v_kernel)
                        )

                    erase_mask = cv2.bitwise_and(ink, cv2.bitwise_not(protected_lines))

                    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
                    dilated = cv2.dilate(erase_mask, kernel, iterations=1)
                    if np.any(protected_lines > 0):
                        dilated[protected_lines > 0] = 0
                else:
                    dilated = ink

                is_flat_light_box = bool(
                    np.all(bg > 180)
                    and np.any(ink == 0)
                    and float(np.std(patch[ink == 0])) < 24.0
                )
                if cv2 is None or (reg.bg_is_clean and bool(np.all(bg > 230))) or is_flat_light_box:
                    arr[ey0:ey1, ex0:ex1][dilated > 0] = reg.bg_rgb
                else:
                    inpaint_mask[ey0:ey1, ex0:ex1] = np.maximum(
                        inpaint_mask[ey0:ey1, ex0:ex1], dilated
                    )

        if cv2 is not None and np.any(inpaint_mask > 0):
            bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
            inpainted = cv2.inpaint(
                bgr, inpaint_mask, inpaintRadius=inpaint_radius, flags=cv2.INPAINT_TELEA
            )
            arr = cv2.cvtColor(inpainted, cv2.COLOR_BGR2RGB)

        out_img = Image.fromarray(arr)
        draw = ImageDraw.Draw(out_img)

        # Pass 2: Render crisp anti-aliased Chinese text in exact sampled foreground ink color
        orig_arr = np.array(pil_img)
        for reg in manifest.regions:
            if reg.keep_original or not reg.translated_zh.strip():
                continue
            # Ensure light/tinted boxes never accidentally render white-on-light-yellow
            if float(np.mean(reg.bg_rgb)) > 180.0 and float(np.mean(reg.fg_rgb)) > 235.0:
                fixed_fg, _, _ = _sample_colors(orig_arr, reg.bbox)
                reg = reg.model_copy(update={"fg_rgb": fixed_fg})
            zh_text = reg.translated_zh.strip().translate(CJK_NORM_TABLE)
            if reg.orientation == "vertical":
                self._draw_vertical_text(draw, reg, zh_text)
            else:
                self._draw_horizontal_text(draw, arr, reg, zh_text, manifest.regions)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        out_img.save(str(output_path), format="PNG", optimize=True)
        return output_path

    def _load_font(self, size_px: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        size_px = max(10, int(size_px))
        # Prefer Microsoft YaHei (crisp static Regular + Bold) -> Noto Sans CJK -> SimHei
        candidates = (
            [
                Path("C:/Windows/Fonts/msyhbd.ttc"),
                Path("C:/Windows/Fonts/msyh.ttc"),
                Path("C:/Windows/Fonts/simhei.ttf"),
            ]
            if bold
            else [
                Path("C:/Windows/Fonts/msyh.ttc"),
                Path("C:/Windows/Fonts/Deng.ttf"),
                Path("C:/Windows/Fonts/simhei.ttf"),
            ]
        )
        for p in candidates:
            if p.exists():
                try:
                    return ImageFont.truetype(str(p), size=size_px)
                except Exception:
                    continue
        match = self.font_registry.cjk_embed_sans() or self.font_registry.cjk_sans()
        if match is not None:
            try:
                return ImageFont.truetype(str(match.path), size=size_px)
            except Exception:
                pass
        return ImageFont.load_default()

    def _draw_horizontal_text(
        self,
        draw: ImageDraw.ImageDraw,
        arr: np.ndarray,
        reg: ImageTextRegion,
        text: str,
        all_regions: list[ImageTextRegion] | None = None,
    ) -> None:
        h_img, w_img, _ = arr.shape
        x0, y0, x1, y1 = reg.bbox
        box_w = max(20, x1 - x0)
        box_h = max(14, y1 - y0)

        # Compute hard right/bottom neighbor bounds so text never collides with sibling regions
        right_limit = w_img - 4
        bottom_limit = y1
        if all_regions:
            for other in all_regions:
                if other.region_id == reg.region_id:
                    continue
                ox0, oy0, ox1, oy1 = other.bbox
                # Ignore absorbed/disabled regions that lie substantially inside reg.bbox
                ix0, iy0 = max(x0, ox0), max(y0, oy0)
                ix1, iy1 = min(x1, ox1), min(y1, oy1)
                if ix1 > ix0 and iy1 > iy0:
                    inter_area = (ix1 - ix0) * (iy1 - iy0)
                    other_area = max(1, (ox1 - ox0) * (oy1 - oy0))
                    if other.keep_original and not other.translated_zh.strip() and inter_area >= other_area * 0.35:
                        continue
                # Horizontally to the right and overlapping in Y
                if ox0 >= x1 - 4 and not (oy1 <= y0 + 2 or oy0 >= y1 - 2):
                    right_limit = min(right_limit, max(x1, ox0 - 6))
                # Directly below (not side-by-side on the same line) with horizontal overlap
                if (
                    oy0 >= y0 + max(10, int(box_h * 0.45))
                    and oy0 < y1 + 8
                    and not (ox1 <= x0 + 4 or ox0 >= x1 - 4)
                ):
                    bottom_limit = min(bottom_limit, max(y0 + 14, oy0 - 4))
        box_h = max(14, bottom_limit - y0)

        # Allow modest safe rightward expansion into free white background when single-line text is tight
        safe_extra_w = 0
        if reg.bg_is_clean and np.all(np.array(reg.bg_rgb) > 230):
            bg = np.array(reg.bg_rgb, dtype=np.float32)
            max_probe = min(max(0, right_limit - x1), max(24, int(box_w * 0.25)))
            for step in range(8, max_probe + 1, 8):
                strip = arr[max(0, y0 + 2) : min(h_img, y1 - 2), x1 : x1 + step]
                if strip.size == 0:
                    break
                if float(np.mean(np.linalg.norm(strip.astype(np.float32) - bg, axis=2) < 35.0)) > 0.96:
                    safe_extra_w = step
                else:
                    break

        target_w = box_w + safe_extra_w
        base_fs = max(12, min(int(reg.avg_line_height * 0.86), 72))
        min_fs = 10

        chosen_font = self._load_font(base_fs, bold=reg.is_bold)
        chosen_lines = [text]
        chosen_line_h = int(base_fs * 1.20)

        for fs in range(base_fs, min_fs - 1, -1):
            font = self._load_font(fs, bold=reg.is_bold)
            wrapped = _wrap_cjk_text(draw, text, font, target_w)
            line_h = max(fs + 2, int(fs * 1.18))
            total_h = len(wrapped) * line_h
            max_w = max((_measure_width(draw, ln, font) for ln in wrapped), default=0)
            chosen_font = font
            chosen_lines = wrapped
            chosen_line_h = line_h
            if total_h <= box_h and max_w <= target_w + 4:
                break

        # Vertically center within original box (supporting center align, pill_bg, and staggered line_bboxes)
        total_h = len(chosen_lines) * chosen_line_h
        cur_y = y0 + max(0, (box_h - total_h) // 2)
        use_staggered_x0 = (
            reg.align != "center"
            and len(reg.line_bboxes) == len(chosen_lines)
            and len(chosen_lines) >= 2
            and (max(lb[0] for lb in reg.line_bboxes) - min(lb[0] for lb in reg.line_bboxes)) > 25
        )
        for idx_ln, ln in enumerate(chosen_lines):
            lw_px = _measure_width(draw, ln, chosen_font)
            if reg.align == "center":
                draw_x = x0 + max(0, (box_w - lw_px) // 2)
            elif use_staggered_x0:
                # Respect per-line original x0 offset so arrow-dodging indents stay clear of arrows
                cand_x = reg.line_bboxes[idx_ln][0]
                draw_x = cand_x if (cand_x + lw_px <= x1 + safe_extra_w + 8) else x0
            else:
                draw_x = x0
            if reg.erase_mode == "pill_bg":
                pad = max(3, chosen_font.size // 6 if hasattr(chosen_font, "size") else 4)
                draw.rounded_rectangle(
                    [
                        (max(0, draw_x - pad), max(0, cur_y - 1)),
                        (min(w_img - 1, draw_x + lw_px + pad), min(h_img - 1, cur_y + chosen_line_h)),
                    ],
                    radius=max(3, pad),
                    fill=reg.bg_rgb,
                )
            draw.text((draw_x, cur_y), ln, fill=reg.fg_rgb, font=chosen_font)
            cur_y += chosen_line_h

    def _draw_vertical_text(
        self,
        draw: ImageDraw.ImageDraw,
        reg: ImageTextRegion,
        text: str,
    ) -> None:
        x0, y0, x1, y1 = reg.bbox
        box_w = max(12, x1 - x0)
        box_h = max(20, y1 - y0)
        chars = [c for c in text.replace("\n", "") if c.strip()]
        if not chars:
            return
        max_fs_by_w = max(10, int(box_w * 0.88))
        max_fs_by_h = max(10, int((box_h / len(chars)) * 0.90))
        fs = min(max_fs_by_w, max_fs_by_h, 48)
        font = self._load_font(fs, bold=reg.is_bold)
        step_y = max(fs + 1, int(box_h / max(1, len(chars))))
        total_h = step_y * len(chars)
        cur_y = y0 + max(0, (box_h - total_h) // 2)
        for ch in chars:
            cw = _measure_width(draw, ch, font)
            cx = x0 + max(0, (box_w - cw) // 2)
            draw.text((cx, cur_y), ch, fill=reg.fg_rgb, font=font)
            cur_y += step_y


def _measure_width(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
) -> int:
    if not text:
        return 0
    bbox = draw.textbbox((0, 0), text, font=font)
    return int(bbox[2] - bbox[0])


NO_LINE_START_CHARS = set("。，、；：！？）》】」』”’·.…,;:!?)")


def _wrap_cjk_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> list[str]:
    """Wrap CJK + Latin text cleanly with CJK kinsoku (no orphan closing punctuation)."""
    out_lines: list[str] = []
    for raw_para in text.split("\n"):
        para = raw_para.strip()
        if not para:
            continue
        raw_tokens = re.findall(r"[A-Za-z0-9_./:+%-]+|\s+|.", para)
        # Attach closing punctuation to the previous token so it never starts a new line alone
        tokens: list[str] = []
        for tok in raw_tokens:
            if tokens and len(tok) == 1 and tok in NO_LINE_START_CHARS:
                tokens[-1] += tok
            else:
                tokens.append(tok)
        cur = ""
        for tok in tokens:
            candidate = (cur + tok).lstrip()
            if not cur or _measure_width(draw, candidate, font) <= max_width:
                cur = candidate
            else:
                out_lines.append(cur.rstrip())
                cur = tok.lstrip()
        if cur.strip():
            out_lines.append(cur.rstrip())
    return out_lines or [text]


def save_manifests(manifests: list[ImageLocalizationManifest], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps([m.model_dump(mode="json") for m in manifests], ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )


def load_manifests(path: Path) -> list[ImageLocalizationManifest]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [ImageLocalizationManifest.model_validate(item) for item in raw]


def _box_overlap_area(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> int:
    ix0 = max(a[0], b[0])
    iy0 = max(a[1], b[1])
    ix1 = min(a[2], b[2])
    iy1 = min(a[3], b[3])
    return max(0, ix1 - ix0) * max(0, iy1 - iy0)


def scan_manifest_defects(
    manifest: ImageLocalizationManifest,
    *,
    localized_image_path: Path | None = None,
    localizer: ImageLocalizer | None = None,
) -> dict[str, Any]:
    """Detect geometric, background, overlap, and optional OCR residual defects for one asset."""
    issues: list[dict[str, Any]] = []
    active = [r for r in manifest.regions if not r.keep_original and r.translated_zh.strip()]

    for reg in active:
        if not reg.bg_is_clean and reg.erase_mode == "default":
            issues.append(
                {
                    "type": "complex_bg",
                    "region_id": reg.region_id,
                    "bbox": list(reg.bbox),
                }
            )
        if len(reg.line_bboxes) >= 2:
            x0s = [lb[0] for lb in reg.line_bboxes]
            if max(x0s) - min(x0s) > max(18.0, reg.avg_line_height * 1.15):
                issues.append(
                    {
                        "type": "staggered_x0",
                        "region_id": reg.region_id,
                        "bbox": list(reg.bbox),
                        "x0_spread": max(x0s) - min(x0s),
                    }
                )
            sorted_lbs = sorted(reg.line_bboxes, key=lambda b: b[1])
            gaps = [sorted_lbs[i][1] - sorted_lbs[i - 1][3] for i in range(1, len(sorted_lbs))]
            if gaps and max(gaps) > max(24.0, reg.avg_line_height * 1.8):
                issues.append(
                    {
                        "type": "wide_line_gap",
                        "region_id": reg.region_id,
                        "bbox": list(reg.bbox),
                        "max_gap": max(gaps),
                    }
                )

    for i in range(len(active)):
        for j in range(i + 1, len(active)):
            ra, rb = active[i], active[j]
            ov = _box_overlap_area(ra.bbox, rb.bbox)
            min_area = min(
                max(1, (ra.bbox[2] - ra.bbox[0]) * (ra.bbox[3] - ra.bbox[1])),
                max(1, (rb.bbox[2] - rb.bbox[0]) * (rb.bbox[3] - rb.bbox[1])),
            )
            if ov > 0 and (ov / min_area) >= 0.08:
                issues.append(
                    {
                        "type": "region_overlap",
                        "region_id": ra.region_id,
                        "other_region_id": rb.region_id,
                        "overlap_ratio": round(ov / min_area, 3),
                    }
                )

    if localized_image_path is not None and localized_image_path.exists() and localizer is not None:
        kana_re = re.compile(r"[\u3041-\u3096\u30a1-\u30fa]")
        try:
            rescan = localizer.extract_regions(
                asset_id=manifest.asset_id,
                image_path=localized_image_path,
                pages=manifest.pages,
            )
            for det in rescan.regions:
                if kana_re.search(det.source_text):
                    issues.append(
                        {
                            "type": "residual_kana",
                            "region_id": det.region_id,
                            "bbox": list(det.bbox),
                            "text": det.source_text,
                        }
                    )
        except Exception as exc:
            issues.append({"type": "ocr_rescan_error", "detail": str(exc)})

    return {
        "asset_id": manifest.asset_id,
        "pages": manifest.pages,
        "active_regions": len(active),
        "issue_count": len(issues),
        "issues": issues,
    }


def apply_region_patches(
    manifests: list[ImageLocalizationManifest],
    patches: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """Apply atomic region patches (update_region, split_region, keep_original, add_region)."""
    by_id = {m.asset_id: m for m in manifests}
    patched_assets: list[str] = []
    applied_actions = 0

    for asset_id, actions in patches.items():
        manifest = by_id.get(asset_id)
        if manifest is None:
            raise KeyError(f"Asset '{asset_id}' not found in image localization manifest.")
        reg_map = {r.region_id: r for r in manifest.regions}
        asset_modified = False

        for act in actions:
            op = str(act.get("op", act.get("action", ""))).strip()
            if op == "keep_original":
                rid = str(act["region_id"])
                if rid not in reg_map:
                    raise KeyError(f"Region '{rid}' not found in asset '{asset_id}'.")
                reg_map[rid].keep_original = True
                applied_actions += 1
                asset_modified = True
            elif op == "update_region":
                rid = str(act["region_id"])
                if rid not in reg_map:
                    raise KeyError(f"Region '{rid}' not found in asset '{asset_id}'.")
                base = reg_map[rid].model_dump()
                updates = {k: v for k, v in act.items() if k not in ("op", "action", "region_id")}
                if "updates" in updates and isinstance(updates["updates"], dict):
                    updates = dict(updates["updates"])
                base.update(updates)
                validated = ImageTextRegion.model_validate(base)
                idx = manifest.regions.index(reg_map[rid])
                manifest.regions[idx] = validated
                reg_map[rid] = validated
                applied_actions += 1
                asset_modified = True
            elif op == "add_region":
                region_data = act.get("region", {k: v for k, v in act.items() if k not in ("op", "action")})
                new_reg = ImageTextRegion.model_validate(region_data)
                manifest.regions.append(new_reg)
                reg_map[new_reg.region_id] = new_reg
                applied_actions += 1
                asset_modified = True
            elif op == "split_region":
                rid = str(act["region_id"])
                if rid not in reg_map:
                    raise KeyError(f"Region '{rid}' not found in asset '{asset_id}'.")
                parent = reg_map[rid]
                parent.keep_original = True
                sub_items = act.get("sub_regions", act.get("regions", []))
                for idx_sub, sub in enumerate(sub_items):
                    merged = parent.model_dump()
                    merged["keep_original"] = False
                    merged["line_bboxes"] = []
                    merged["region_id"] = sub.get("region_id", f"{rid}_{chr(97 + idx_sub)}")
                    merged.update(sub)
                    new_sub = ImageTextRegion.model_validate(merged)
                    manifest.regions.append(new_sub)
                    reg_map[new_sub.region_id] = new_sub
                applied_actions += 1
                asset_modified = True
            else:
                raise ValueError(
                    f"Unsupported image patch op '{op}'. Expected update_region|split_region|keep_original|add_region."
                )

        if asset_modified:
            patched_assets.append(asset_id)

    return {
        "patched_assets": patched_assets,
        "patched_asset_count": len(patched_assets),
        "applied_actions": applied_actions,
    }
