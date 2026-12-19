"""Pure-text GitHub-issue draft formatter (never posts or opens network connections)."""

from __future__ import annotations

from mesh.contracts import ClaimsFile, VerdictsFile
from mesh.reporter.engine import MeshReporter, inject_source_header


def format_github_issue_draft(
    claims_file: ClaimsFile,
    verdicts_file: VerdictsFile,
    *,
    source_line: str | None = None,
) -> str:
    """Render a constructive draft GitHub issue body as plain Markdown text.

    This function is strictly offline and never posts to GitHub or makes network calls.
    """
    rendered = MeshReporter().render(claims_file, verdicts_file)
    if source_line is not None:
        rendered = inject_source_header(rendered, source_line)

    title = (
        f"Reproducibility check notes for arXiv:{claims_file.paper.arxiv_id} "
        f"(draft - not auto-posted)"
    )
    preamble = "\n".join(
        [
            "<!-- DRAFT ONLY: review before sharing; mesh never auto-posts issues. -->",
            f"Title: {title}",
            "",
            "Thank you for sharing this paper and repository publicly. Below are automated "
            "reproducibility diff notes generated from a sandboxed run. Any listed causes are "
            "hypotheses only and may reflect environment or command differences.",
            "",
            "---",
            "",
        ]
    )
    return preamble + rendered["report.md"]
