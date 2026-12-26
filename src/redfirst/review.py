"""The whole review: diff, execute, prove, report."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .judge import Finding, examine
from .prove import HEADER, prove
from .source import changed_functions, checkouts


@dataclass
class Review:
    checked: list[str] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)

    @property
    def blocking(self) -> list[Finding]:
        return [f for f in self.findings if f.proven and not f.declared]

    @property
    def unproven(self) -> list[Finding]:
        return [f for f in self.findings if not f.proven]

    @property
    def verdict(self) -> str:
        if self.blocking:
            return "changes behavior"
        if self.unproven:
            return "difference seen but not proven"
        return "no difference found" if self.checked else "not checked"

    def tests(self) -> str:
        return HEADER + "".join(f"\n\n{f.test}" for f in self.blocking)

    def markdown(self) -> str:
        lines = [f"## redfirst: {self.verdict}", ""]
        for finding in self.blocking:
            lines += [
                f"**{finding.kind}** `{finding.summary}`",
                "",
                "```python",
                finding.test,
                "```",
                "",
            ]
        for finding in self.findings:
            if not finding.proven:
                lines.append(f"- Seen but not reproduced by a test: `{finding.summary}`")
            elif finding.declared:
                lines.append(f"- Declared change: `{finding.summary}`")
        if self.checked:
            lines.append(f"- Ran old and new code for: {', '.join(f'`{n}`' for n in self.checked)}")
        lines += [f"- Not checked: `{name}` ({why})" for name, why in self.skipped.items()]
        lines += [
            "",
            "No difference found is not proof of correctness. It covers only the inputs tried.",
        ]
        return "\n".join(lines) + "\n"


def declared_changes(description: str) -> set[str]:
    """Read 'Behavior-change: name' lines from the pull request description."""
    found = re.findall(r"^\s*behaviou?r-change:\s*(.+)$", description, re.I | re.M)
    return {name.strip(" `") for line in found for name in line.split(",")}


def review(repo: Path, base: str, head: str, description: str = "", **options) -> Review:
    result = Review()
    declared = declared_changes(description)
    with checkouts(repo, base, head) as (old, new):
        for change in changed_functions(old, new):
            findings, reason = examine(
                change, old, new, declared, description=description, **options
            )
            if reason:
                result.skipped[change.label] = reason
                continue
            result.checked.append(change.label)
            result.findings += findings
        prove(result.findings, old, new)
    return result
