"""Review the bundled pull requests as real git revisions."""

from __future__ import annotations

import json
import subprocess
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from .cases import CASES
from .review import review


def make_repo(folder: Path, before: str, after: str) -> None:
    def git(*args):
        identity = ["-c", "user.name=bench", "-c", "user.email=bench@example.invalid"]
        subprocess.run(
            ["git", "-C", str(folder), *identity, *args], check=True, capture_output=True
        )

    git("init", "-q", "-b", "main")
    (folder / "shop.py").write_text(before, "utf-8")
    git("add", ".")
    git("commit", "-qm", "base")
    git("checkout", "-qb", "change")
    (folder / "shop.py").write_text(after, "utf-8")
    git("commit", "-qam", "change")


def review_case(case) -> dict:
    name, label, description, before, after = case
    with TemporaryDirectory(prefix="redfirst-case-", ignore_cleanup_errors=True) as folder:
        make_repo(Path(folder), before, after)
        result = review(Path(folder), "main", "change", description, timeout=5)
    return {
        "case": name,
        "label": label,
        "flagged": bool(result.blocking),
        "evidence": [f.summary for f in result.blocking],
        "unproven": [f.summary for f in result.unproven],
        "skipped": result.skipped,
    }


def ask_reviewer(case, model: str, host: str = "http://127.0.0.1:11434") -> bool:
    """The baseline: a local model reads the change and gives an opinion."""
    _, _, description, before, after = case
    prompt = (
        "Review this pull request. Does the new code introduce a bug, meaning behavior that "
        "changes without being described? Explain briefly, then answer.\n"
        f"PR: {description}\n\nOLD:\n{before}\nNEW:\n{after}"
    )
    schema = {
        "type": "object",
        "properties": {"reason": {"type": "string"}, "bug": {"type": "boolean"}},
        "required": ["reason", "bug"],
    }
    body = {
        "model": model,
        "stream": False,
        "format": schema,
        "options": {"temperature": 0, "seed": 7, "num_ctx": 2048, "num_predict": 300},
        "messages": [{"role": "user", "content": prompt}],
    }
    request = urllib.request.Request(f"{host}/api/chat", json.dumps(body).encode())
    with urllib.request.urlopen(request, timeout=180) as response:
        content = json.loads(response.read())["message"]["content"]
    try:
        return bool(json.loads(content)["bug"])
    except (ValueError, KeyError):
        return False


def score(rows: list[dict], key: str) -> dict:
    bugs = [r for r in rows if r["label"] == "bug"]
    fine = [r for r in rows if r["label"] != "bug"]
    return {
        "bugs": len(bugs),
        "caught": sum(r[key] for r in bugs),
        "safe_changes": len(fine),
        "false_alarms": sum(r[key] for r in fine),
    }


def run(model: str | None = None, progress=lambda text: None) -> dict:
    with ThreadPoolExecutor(3) as workers:
        rows = list(workers.map(review_case, CASES))
    summary = {"redfirst": score(rows, "flagged")}
    if model:
        for row, case in zip(rows, CASES, strict=True):
            row["model_flagged"] = ask_reviewer(case, model)
        summary[f"{model} reading the diff"] = score(rows, "model_flagged")
    for row in rows:
        shown = row["evidence"][0] if row["evidence"] else next(iter(row["skipped"].values()), "-")
        progress(f"{row['case']:16} {row['label']:9} flagged={row['flagged']!s:6} {shown}")
    return {"model": model, "summary": summary, "cases": rows}
