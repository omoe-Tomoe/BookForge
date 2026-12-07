"""Bidirectional sync between SQLite WAL truth source and Git-friendly JSON/MD views."""

from __future__ import annotations

import json
from typing import Any

from bookforge.schemas import Entity, Glossary, HumanReviewItem
from bookforge.storage.database import StateManager


def render_human_review_markdown(book_slug: str, items: list[HumanReviewItem]) -> str:
    """Render the escalated human review queue as an actionable Markdown document."""
    lines = [
        f"# Human Review Queue — `{book_slug}`",
        "",
        f"Total escalated blocks: **{len(items)}**",
        "",
    ]
    if not items:
        lines.append("_No blocks currently require human intervention._")
        lines.append("")
        return "\n".join(lines)

    for idx, item in enumerate(items, start=1):
        score_str = f"{item.mqm_score:.1f}" if item.mqm_score is not None else "N/A"
        lines.extend(
            [
                f"## {idx}. `{item.block_id}` (Chapter: `{item.chapter_id}`)",
                "",
                f"- **Reason**: {item.reason}",
                f"- **MQM Score**: {score_str} | **Retries**: {item.retry_count}",
                f"- **Escalated At**: {item.created_at}",
                "",
                "**Source Text**:",
                f"> {item.source_text}",
                "",
                "**Current Chinese Translation**:",
                f"> {item.current_zh}",
                "",
            ]
        )
        if item.issues:
            lines.append("**Logged Issues**:")
            for issue in item.issues:
                lines.append(f"- {issue}")
            lines.append("")
    return "\n".join(lines)


class BibleStore:
    """Manages human- and Git-friendly file projections synchronized with StateManager."""

    def __init__(self, state: StateManager) -> None:
        self.state = state
        self.paths = state.paths

    def export_views(self, include_chapters: bool = True) -> dict[str, str]:
        """Export SQLite state into human-editable JSON and Markdown views."""
        self.paths.ensure_dirs()
        exported: dict[str, str] = {}

        manifest = self.state.load_manifest()
        if manifest is not None:
            manifest.chapters = self.state.compute_chapter_progress()
            self.paths.manifest_path.write_text(
                json.dumps(manifest.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            exported["manifest"] = str(self.paths.manifest_path)

        glossary = self.state.get_glossary()
        self.paths.glossary_path.write_text(
            json.dumps(glossary.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        exported["glossary"] = str(self.paths.glossary_path)

        entities = self.state.get_entities()
        self.paths.entities_path.write_text(
            json.dumps(
                {"entities": [e.model_dump(mode="json") for e in entities]},
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        exported["entities"] = str(self.paths.entities_path)

        style_guide = self.state.get_style_guide()
        if style_guide or not self.paths.style_guide_path.exists():
            self.paths.style_guide_path.write_text(style_guide, encoding="utf-8")
        exported["style_guide"] = str(self.paths.style_guide_path)

        summaries = self.state.get_summaries()
        self.paths.summaries_path.write_text(
            json.dumps(
                {"summaries": [s.model_dump(mode="json") for s in summaries]},
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        exported["summaries"] = str(self.paths.summaries_path)

        queue = self.state.get_human_review_queue()
        self.paths.human_review_queue_path.write_text(
            render_human_review_markdown(self.paths.book_slug, queue),
            encoding="utf-8",
        )
        exported["human_review_queue"] = str(self.paths.human_review_queue_path)

        latest_qa = self.state.get_latest_qa_run()
        if latest_qa is not None:
            self.paths.latest_qa_report_path.write_text(
                json.dumps(latest_qa.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            exported["latest_qa_report"] = str(self.paths.latest_qa_report_path)

        if include_chapters:
            try:
                book_ir = self.state.load_book_ir()
            except FileNotFoundError:
                book_ir = None
            if book_ir is not None:
                self.paths.book_ir_path.write_text(
                    json.dumps(book_ir.model_dump(mode="json"), ensure_ascii=False, indent=2)
                    + "\n",
                    encoding="utf-8",
                )
                exported["book_ir"] = str(self.paths.book_ir_path)
                for chap in book_ir.chapters:
                    chap_path = self.paths.chapters_dir / f"{chap.chapter_id}.json"
                    chap_path.write_text(
                        json.dumps(chap.model_dump(mode="json"), ensure_ascii=False, indent=2)
                        + "\n",
                        encoding="utf-8",
                    )

        return exported

    def import_views(self) -> dict[str, Any]:
        """Absorb human edits from JSON/MD files back into SQLite WAL."""
        changed_term_ids: list[str] = []
        imported_entities = 0
        style_guide_updated = False

        if self.paths.glossary_path.exists():
            raw = json.loads(self.paths.glossary_path.read_text(encoding="utf-8"))
            glossary = Glossary.model_validate(raw)
            changed_term_ids = self.state.replace_glossary(glossary.terms)

        if self.paths.entities_path.exists():
            raw = json.loads(self.paths.entities_path.read_text(encoding="utf-8"))
            ent_list = raw.get("entities", raw) if isinstance(raw, dict) else raw
            entities = [Entity.model_validate(item) for item in ent_list]
            imported_entities = self.state.upsert_entities(entities)

        if self.paths.style_guide_path.exists():
            disk_style = self.paths.style_guide_path.read_text(encoding="utf-8")
            if disk_style != self.state.get_style_guide():
                self.state.set_style_guide(disk_style)
                style_guide_updated = True

        return {
            "book_slug": self.paths.book_slug,
            "changed_term_ids": changed_term_ids,
            "imported_entities": imported_entities,
            "style_guide_updated": style_guide_updated,
        }
