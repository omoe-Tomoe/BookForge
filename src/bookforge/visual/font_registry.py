"""Cross-platform CJK font discovery and explicit Matplotlib/Typst/PyMuPDF registration."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_SYSTEM_FONT_DIRS: tuple[Path, ...] = (
    Path("C:/Windows/Fonts"),
    Path("/usr/share/fonts"),
    Path("/usr/local/share/fonts"),
    Path.home() / ".local/share/fonts",
    Path("/System/Library/Fonts"),
    Path("/Library/Fonts"),
    Path.home() / "Library/Fonts",
)

# Priority order: Noto Sans SC/CJK first, then standard cross-platform CJK static fonts
CJK_SANS_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("NotoSansCJKsc-Regular.otf", "Noto Sans CJK SC"),
    ("NotoSansCJK-Regular.ttc", "Noto Sans CJK SC"),
    ("NotoSansSC-Regular.otf", "Noto Sans SC"),
    ("NotoSansSC-Regular.ttf", "Noto Sans SC"),
    ("NotoSansSC-VF.ttf", "Noto Sans SC"),
    ("msyh.ttc", "Microsoft YaHei"),
    ("simhei.ttf", "SimHei"),
    ("Deng.ttf", "DengXian"),
    ("PingFang.ttc", "PingFang SC"),
    ("wqy-microhei.ttc", "WenQuanYi Micro Hei"),
    ("wqy-zenhei.ttc", "WenQuanYi Zen Hei"),
)

CJK_SERIF_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("NotoSerifCJKsc-Regular.otf", "Noto Serif CJK SC"),
    ("NotoSerifCJK-Regular.ttc", "Noto Serif CJK SC"),
    ("NotoSerifSC-Regular.otf", "Noto Serif SC"),
    ("NotoSerifSC-Regular.ttf", "Noto Serif SC"),
    ("NotoSerifSC-VF.ttf", "Noto Serif SC"),
    ("simsun.ttc", "SimSun"),
    ("Songti.ttc", "Songti SC"),
)

# Static TTF/OTF fonts are preferred for Matplotlib/PyMuPDF single-file embedding when VF quirks occur
STATIC_EMBED_SANS_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("NotoSansCJKsc-Regular.otf", "Noto Sans CJK SC"),
    ("NotoSansSC-Regular.ttf", "Noto Sans SC"),
    ("NotoSansSC-Regular.otf", "Noto Sans SC"),
    ("NotoSansCJK-Regular.ttc", "Noto Sans CJK SC"),
    ("msyh.ttc", "Microsoft YaHei"),
    ("simhei.ttf", "SimHei"),
    ("Deng.ttf", "DengXian"),
    ("NotoSansSC-VF.ttf", "Noto Sans SC"),
    ("PingFang.ttc", "PingFang SC"),
    ("wqy-microhei.ttc", "WenQuanYi Micro Hei"),
)


# Fast static single-face TTF/OTF CJK fonts preferred for PyMuPDF HarfBuzz overlay & subsetting
# (Variable fonts like *-VF.ttf are placed last so MuPDF never defaults to Thin weight 100.)
OVERLAY_EMBED_SANS_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("NotoSansCJKsc-Regular.otf", "Noto Sans CJK SC"),
    ("NotoSansSC-Regular.ttf", "Noto Sans SC"),
    ("NotoSansSC-Regular.otf", "Noto Sans SC"),
    ("simhei.ttf", "SimHei"),
    ("Deng.ttf", "DengXian"),
    ("NotoSansCJK-Regular.ttc", "Noto Sans CJK SC"),
    ("msyh.ttc", "Microsoft YaHei"),
    ("PingFang.ttc", "PingFang SC"),
    ("wqy-microhei.ttc", "WenQuanYi Micro Hei"),
    ("NotoSansSC-VF.ttf", "Noto Sans SC"),
)


OVERLAY_EMBED_BOLD_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("NotoSansCJKsc-Bold.otf", "Noto Sans CJK SC"),
    ("NotoSansSC-Bold.ttf", "Noto Sans SC"),
    ("NotoSansSC-Bold.otf", "Noto Sans SC"),
    ("msyhbd.ttc", "Microsoft YaHei"),
    ("Dengb.ttf", "DengXian"),
    ("simhei.ttf", "SimHei"),
)


@dataclass(frozen=True)
class FontMatch:
    """Resolved font file and family name."""

    path: Path
    family: str


class FontRegistry:
    """Discovers and explicitly registers CJK + Latin fallback fonts across rendering engines."""

    def __init__(self, extra_font_dirs: list[Path] | None = None) -> None:
        dirs: list[Path] = []
        env_dir = os.environ.get("BOOKFORGE_FONT_DIR")
        if env_dir:
            p = Path(env_dir)
            if p.exists():
                dirs.append(p)
        if extra_font_dirs:
            for d in extra_font_dirs:
                if d.exists():
                    dirs.append(d)
        for d in DEFAULT_SYSTEM_FONT_DIRS:
            if d.exists() and d not in dirs:
                dirs.append(d)
        self._font_dirs = dirs
        self._index_cache: dict[str, Path] | None = None

    def font_dirs(self) -> list[str]:
        """Return existing font directories for Typst `font_paths`."""
        return [str(d) for d in self._font_dirs]

    def _build_index(self) -> dict[str, Path]:
        if self._index_cache is not None:
            return self._index_cache
        idx: dict[str, Path] = {}
        for root in self._font_dirs:
            try:
                for p in root.rglob("*"):
                    if p.is_file() and p.suffix.lower() in (".ttf", ".otf", ".ttc"):
                        key = p.name.lower()
                        if key not in idx:
                            idx[key] = p
            except PermissionError:
                continue
        self._index_cache = idx
        return idx

    def _find_first(self, candidates: tuple[tuple[str, str], ...]) -> FontMatch | None:
        index = self._build_index()
        for filename, family in candidates:
            found = index.get(filename.lower())
            if found is not None:
                return FontMatch(path=found, family=family)
        return None

    def cjk_sans(self) -> FontMatch | None:
        """Return primary CJK sans-serif font (for Typst & UI labels)."""
        return self._find_first(CJK_SANS_CANDIDATES)

    def cjk_serif(self) -> FontMatch | None:
        """Return primary CJK serif font (for editorial headings)."""
        return self._find_first(CJK_SERIF_CANDIDATES) or self.cjk_sans()

    def cjk_embed_sans(self) -> FontMatch | None:
        """Return best static CJK sans font for Matplotlib embedding."""
        return self._find_first(STATIC_EMBED_SANS_CANDIDATES)

    def cjk_overlay_sans(self) -> FontMatch | None:
        """Return fast single-face CJK sans font for PyMuPDF overlay + subsetting."""
        return self._find_first(OVERLAY_EMBED_SANS_CANDIDATES)

    def cjk_overlay_serif_pair(self) -> tuple[FontMatch | None, FontMatch | None]:
        """Return (regular, medium/bold) CJK Songti/Serif font pair matching Mincho/Songti originals."""
        index = self._build_index()
        paired = (
            (("STSONG.TTF", "STSong"), ("STZHONGS.TTF", "STZhongsong")),
            (("NotoSerifCJKsc-Regular.otf", "Noto Serif CJK SC"), ("NotoSerifCJKsc-Bold.otf", "Noto Serif CJK SC")),
            (("NotoSerifSC-Regular.ttf", "Noto Serif SC"), ("NotoSerifSC-Bold.ttf", "Noto Serif SC")),
            (("simsun.ttc", "SimSun"), ("STZHONGS.TTF", "STZhongsong")),
            (("AdobeSongStd-Light.otf", "Adobe Song Std"), ("STZHONGS.TTF", "STZhongsong")),
        )
        for (reg_f, reg_fam), (bold_f, bold_fam) in paired:
            rp = index.get(reg_f.lower())
            bp = index.get(bold_f.lower())
            if rp is not None and bp is not None:
                return FontMatch(path=rp, family=reg_fam), FontMatch(path=bp, family=bold_fam)
            if rp is not None:
                return FontMatch(path=rp, family=reg_fam), FontMatch(path=rp, family=reg_fam)
        return self.cjk_overlay_pair()

    def cjk_overlay_pair(self) -> tuple[FontMatch | None, FontMatch | None]:
        """Return (regular, bold) CJK font pair for publication-grade typographic hierarchy."""
        # Prefer matched Microsoft YaHei Regular + Bold or Noto Sans CJK Regular + Bold when both exist
        index = self._build_index()
        paired = (
            (("NotoSansCJKsc-Regular.otf", "Noto Sans CJK SC"), ("NotoSansCJKsc-Bold.otf", "Noto Sans CJK SC")),
            (("NotoSansSC-Regular.ttf", "Noto Sans SC"), ("NotoSansSC-Bold.ttf", "Noto Sans SC")),
            (("msyh.ttc", "Microsoft YaHei"), ("msyhbd.ttc", "Microsoft YaHei")),
            (("Deng.ttf", "DengXian"), ("Dengb.ttf", "DengXian")),
        )
        for (reg_f, reg_fam), (bold_f, bold_fam) in paired:
            rp = index.get(reg_f.lower())
            bp = index.get(bold_f.lower())
            if rp is not None and bp is not None:
                return FontMatch(path=rp, family=reg_fam), FontMatch(path=bp, family=bold_fam)
        reg = self.cjk_overlay_sans()
        bold = self._find_first(OVERLAY_EMBED_BOLD_CANDIDATES) or reg
        return reg, bold

    def configure_matplotlib(self) -> list[str]:
        """Explicitly register CJK + DejaVu Sans fallback chain via font_manager.addfont()."""
        import matplotlib
        from matplotlib import font_manager

        registered_families: list[str] = []

        # Explicitly register primary CJK font (Noto Sans CJK / static CJK fallback)
        cjk_match = self.cjk_embed_sans()
        if cjk_match is not None:
            font_manager.fontManager.addfont(str(cjk_match.path))
            prop = font_manager.FontProperties(fname=str(cjk_match.path))
            actual_family = prop.get_name() or cjk_match.family
            registered_families.append(actual_family)

        # Also register Noto Sans SC if distinct from primary static embed font
        noto_match = self.cjk_sans()
        if noto_match is not None and (cjk_match is None or noto_match.path != cjk_match.path):
            try:
                font_manager.fontManager.addfont(str(noto_match.path))
                prop2 = font_manager.FontProperties(fname=str(noto_match.path))
                fam2 = prop2.get_name() or noto_match.family
                if fam2 not in registered_families:
                    registered_families.append(fam2)
            except Exception:
                pass

        # Explicitly include DejaVu Sans for crisp ASCII/math/symbol fallback (prevents tofu boxes)
        dejavu_path = Path(matplotlib.get_data_path()) / "fonts" / "ttf" / "DejaVuSans.ttf"
        if dejavu_path.exists():
            font_manager.fontManager.addfont(str(dejavu_path))
        if "DejaVu Sans" not in registered_families:
            registered_families.append("DejaVu Sans")

        matplotlib.rcParams["font.family"] = "sans-serif"
        matplotlib.rcParams["font.sans-serif"] = registered_families
        matplotlib.rcParams["axes.unicode_minus"] = False
        return registered_families
