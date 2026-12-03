"""Build the HR portion of the NovaTech knowledge base from a public HF dataset.

Source: ``strova-ai/hr-policies-qa-dataset`` (a public HR policy Q&A dataset on the Hugging
Face Hub). We fetch rows through the Hugging Face datasets-server HTTP API (no extra
dependency), extract the
user/assistant turns as question/answer pairs, lightly reshape the generic wording to
NovaTech Solutions, bucket them into topics, and write JSON Q&A files under ``kb/hr/``.

Re-runnable and deterministic (rows are selected by topic keyword + order, capped per
topic). Run from the repo root:

    python scripts/build_hr_kb.py

Provenance is recorded in ``kb/hr/SOURCES.md``.
"""

from __future__ import annotations

import json
import re
import urllib.request
from pathlib import Path
from typing import NamedTuple

DATASET = "strova-ai/hr-policies-qa-dataset"
ROWS_URL = (
    "https://datasets-server.huggingface.co/rows"
    f"?dataset={DATASET}&config=default&split=train&offset={{offset}}&length=100"
)
ROWS_TO_SCAN = 400
KB_HR = Path("kb/hr")

class Topic(NamedTuple):
    """One output FAQ file: its identity plus the keywords that route pairs into it."""

    doc_id: str
    title: str
    keywords: list[str]
    cap: int


# A pair lands in the first topic whose keywords match its question; order matters.
TOPICS = [
    Topic(
        doc_id="hr-leave-and-benefits-faq",
        title="NovaTech HR FAQ — Leave & Benefits",
        keywords=[
            "leave", "vacation", "holiday", "pto", "maternity", "paternity",
            "benefit", "insurance", "pension", "retirement", "reimburse", "medical",
        ],
        cap=10,
    ),
    Topic(
        doc_id="hr-conduct-and-workplace-faq",
        title="NovaTech HR FAQ — Conduct & Workplace",
        keywords=[
            "conduct", "harass", "discrimin", "grievance", "complaint", "confidential",
            "disciplin", "ethic", "safety", "attendance", "dress", "workplace", "policy",
        ],
        cap=10,
    ),
]


def fetch_pairs() -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for offset in range(0, ROWS_TO_SCAN, 100):
        with urllib.request.urlopen(ROWS_URL.format(offset=offset), timeout=30) as resp:
            payload = json.load(resp)
        for row in payload.get("rows", []):
            messages = row.get("row", {}).get("messages", [])
            question = _role(messages, "user")
            answer = _role(messages, "assistant")
            if question and answer:
                pairs.append((question.strip(), answer.strip()))
    return pairs


def _role(messages: list[dict[str, str]], role: str) -> str | None:
    return next((m.get("content") for m in messages if m.get("role") == role), None)


def _novatech(text: str) -> str:
    """Reshape the dataset's wording to NovaTech Solutions.

    The source embeds a fictional employer, "Kreeda Labs", and generic "the company"
    phrasing; both are rewritten so the knowledge base reads as one coherent NovaTech.
    """
    text = re.sub(r"\bKreeda Labs\b", "NovaTech", text)
    text = re.sub(r"\bKreeda\b", "NovaTech", text)
    text = re.sub(r"\b[Tt]he [Cc]ompany\b", "NovaTech", text)
    text = re.sub(r"\bour company\b", "NovaTech", text, flags=re.IGNORECASE)
    # Repair plural-possessive apostrophes orphaned by the above ("Kreeda Labs'" would
    # otherwise leave "NovaTech'"); make them singular possessive "NovaTech's".
    text = re.sub(r"\bNovaTech['’](?!s)", "NovaTech's", text)
    return text


def bucket(pairs: list[tuple[str, str]]) -> dict[str, list[dict[str, str]]]:
    out: dict[str, list[dict[str, str]]] = {t.doc_id: [] for t in TOPICS}
    seen: set[str] = set()
    for question, answer in pairs:
        key = question.lower()
        if key in seen or len(answer) < 20:
            continue
        for topic in TOPICS:
            if len(out[topic.doc_id]) >= topic.cap:
                continue
            if any(kw in key for kw in topic.keywords):
                out[topic.doc_id].append(
                    {"question": _novatech(question), "answer": _novatech(answer)}
                )
                seen.add(key)
                break
    return out


def main() -> None:
    KB_HR.mkdir(parents=True, exist_ok=True)
    buckets = bucket(fetch_pairs())
    total = 0
    for topic in TOPICS:
        qa = buckets[topic.doc_id]
        total += len(qa)
        doc = {
            "doc_id": topic.doc_id,
            "title": topic.title,
            "domain": "HR",
            "doc_type": "faq",
            "qa": qa,
        }
        path = KB_HR / f"{topic.doc_id}.json"
        path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote {path} ({len(qa)} pairs)")
    print(f"total HR Q&A pairs: {total}")


if __name__ == "__main__":
    main()
