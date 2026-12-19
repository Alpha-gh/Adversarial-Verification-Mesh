"""Placeholder Stage 3 reporter until the real mesh.reporter lands."""

from __future__ import annotations

import html

from mesh.contracts import ClaimsFile, VerdictsFile


class PlaceholderReporter:
    """Writes minimal one-line Markdown and HTML placeholder reports."""

    def render(self, claims_file: ClaimsFile, verdicts_file: VerdictsFile) -> dict[str, str]:
        count = len(verdicts_file.verdicts)
        summary = (
            f"Mesh Report (placeholder) - {claims_file.paper.arxiv_id}: "
            f"{count} verdict(s) for job {verdicts_file.job_id}"
        )
        escaped = html.escape(summary)
        return {
            "report.md": f"# {summary}\n",
            "report.html": f"<!doctype html><html><body><p>{escaped}</p></body></html>\n",
        }
