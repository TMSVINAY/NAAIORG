"""Structured task-report parsing (agent contract from generate.py REPORT_TEMPLATE)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

START = "=== TASK REPORT ==="
END = "=== END REPORT ==="

STATUS_DONE = "DONE"
STATUS_BLOCKED = "BLOCKED"
STATUS_NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"

SECTION_FIELDS = (
    ("TASK", "task"),
    ("STATUS", "status"),
    ("FILES CHANGED", "files_changed"),
    ("REQUIREMENTS COVERED", "requirements_covered"),
    ("SUMMARY", "summary"),
    ("VERIFICATION", "verification"),
    ("KNOWN LIMITATIONS", "known_limitations"),
    ("OPEN QUESTIONS", "open_questions"),
)


@dataclass
class TaskReport:
    present: bool = False
    task: str = ""
    status: str = STATUS_DONE
    files_changed: list[str] = field(default_factory=list)
    requirements_covered: list[str] = field(default_factory=list)
    summary: str = ""
    verification: str = ""
    known_limitations: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)
    raw: str = ""


def _strip_bullets(text: str) -> list[str]:
    out: list[str] = []
    none_words = ("none", "n/a", "n.a.", "nil", "(none)", "nothing", "no files",
                  "no file changes", "no changes", "-", "*", "none.")
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith(("-", "*", "•")):
            s = s[1:].strip()
        if not s:
            continue
        if s.lower() in none_words:
            continue
        out.append(s)
    return out


def parse_task_report(text: str) -> TaskReport:
    """Parse the final `=== TASK REPORT ===` block. Tolerates prose around it."""
    if not text:
        return TaskReport(present=False)
    start = text.rfind(START)
    if start < 0:
        return TaskReport(present=False, raw=text.strip())
    body = text[start + len(START):]
    end = body.find(END)
    if end >= 0:
        body = body[:end]
    body = body.strip()
    report = TaskReport(present=True, raw=body)

    # split into sections by known field headers
    pattern = re.compile(
        r"^(" + "|".join(re.escape(k) for k, _ in SECTION_FIELDS) + r")\s*:\s*",
        re.MULTILINE | re.IGNORECASE,
    )
    matches = list(pattern.finditer(body))
    for i, m in enumerate(matches):
        key = m.group(1).upper()
        value_start = m.end()
        value_end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        value = body[value_start:value_end].strip()
        field_name = next(f for k, f in SECTION_FIELDS if k == key)
        if field_name == "task":
            report.task = value.splitlines()[0].strip() if value else ""
        elif field_name == "status":
            first = (value.splitlines() or [""])[0].strip().upper()
            status = first.strip("[] ").split()[0] if first else STATUS_DONE
            status = status.rstrip(":.,")
            if status in (STATUS_DONE, STATUS_BLOCKED, STATUS_NEEDS_CLARIFICATION):
                report.status = status
            elif status == "COMPLETED":
                report.status = STATUS_DONE
            else:
                report.status = STATUS_BLOCKED if status == "BLOCKED" else STATUS_DONE
        elif field_name == "summary":
            report.summary = value.strip()
        elif field_name == "verification":
            report.verification = value.strip()
        elif field_name == "files_changed":
            report.files_changed = _strip_bullets(value)
        elif field_name == "requirements_covered":
            report.requirements_covered = _strip_bullets(value)
        elif field_name == "known_limitations":
            report.known_limitations = _strip_bullets(value)
        elif field_name == "open_questions":
            report.open_questions = _strip_bullets(value)
    return report
