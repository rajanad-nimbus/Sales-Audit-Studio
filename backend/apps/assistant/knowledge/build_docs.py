"""Chunk the product documentation (documents/*.md, CONTEXT.md) for the Nexus assistant.

Run from the repo root:  backend/.venv/bin/python backend/apps/assistant/knowledge/build_docs.py
Test runs, execution logs and parity studies are left out: Nexus answers from the product docs.
"""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
DOCS = [
    "CONTEXT.md",
    "documents/NIMBUS_OVERVIEW.md",
    "documents/AUDIT_PROCESS.md",
    "documents/NIMBUS_SCENARIOS.md",
    "documents/NIMBUS_AGENTS.md",
    "documents/NIMBUS_DATA_MODEL.md",
    "documents/NIMBUS_INTEGRATIONS.md",
    "documents/NIMBUS_ARCHITECTURE.md",
    "documents/FINANCE_POSTING_BOUNDARY.md",
    "documents/DATA_PIPELINE_AND_CONFIGURATION.md",
    "documents/USER_GUIDE_SCENARIOS.md",
]
MAX_CHARS = 1800


def split_sections(text: str) -> list[tuple[str, str]]:
    sections, title, buf = [], "", []
    for line in text.splitlines():
        if re.match(r"#{1,3} ", line):
            if "".join(buf).strip():
                sections.append((title, "\n".join(buf).strip()))
            title, buf = line.lstrip("#").strip(), []
        else:
            buf.append(line)
    if "".join(buf).strip():
        sections.append((title, "\n".join(buf).strip()))
    return sections


def pieces(body: str) -> list[str]:
    """Break an over-long section on paragraph boundaries."""
    out, cur = [], ""
    for para in re.split(r"\n\s*\n", body):
        if cur and len(cur) + len(para) > MAX_CHARS:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n\n{para}".strip()
    if cur:
        out.append(cur)
    return out


def build() -> list[dict]:
    chunks = []
    for rel in DOCS:
        path = ROOT / rel
        doc = path.stem.replace("_", " ").title()
        for title, body in split_sections(path.read_text()):
            for piece in pieces(body):
                chunks.append(
                    {
                        "id": f"doc:{path.stem}:{len(chunks)}",
                        "kind": "Documentation",
                        "title": f"{doc}: {title}" if title else doc,
                        "url": None,
                        "text": piece[: MAX_CHARS * 2],
                    }
                )
    return chunks


if __name__ == "__main__":
    chunks = build()
    out = Path(__file__).with_name("docs.json")
    out.write_text(json.dumps(chunks, indent=1) + "\n")
    print(f"{len(chunks)} documentation chunks ({sum(len(c['text']) for c in chunks) // 1000} KB)")
