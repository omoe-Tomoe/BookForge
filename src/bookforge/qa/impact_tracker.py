"""Incremental glossary impact tracker backed by SQLite inverted index."""

from __future__ import annotations

from bookforge.schemas import ImpactReport
from bookforge.storage.database import StateManager


class ImpactTracker:
    """Computes exact blocks impacted by glossary revisions and marks them stale."""

    def analyze_and_mark(
        self,
        state: StateManager,
        changed_terms: list[str],
        mark_stale: bool = True,
    ) -> ImpactReport:
        """Query the term-block inverted index and optionally mark affected blocks stale."""
        state.rebuild_term_index()
        affected_block_ids = state.query_affected_blocks(changed_terms)

        affected_chapters_set: set[str] = set()
        for bid in affected_block_ids:
            blk = state.get_block(bid)
            if blk is not None:
                affected_chapters_set.add(blk.chapter_id)

        marked_count = state.mark_blocks_stale(affected_block_ids) if mark_stale else 0
        return ImpactReport(
            book_slug=state.paths.book_slug,
            changed_terms=list(changed_terms),
            affected_block_ids=affected_block_ids,
            affected_chapters=sorted(affected_chapters_set),
            marked_stale_count=marked_count,
        )
