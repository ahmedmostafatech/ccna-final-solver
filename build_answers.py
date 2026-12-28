"""Fetch, parse and audit the published SRWE v7.0 Final Exam question bank."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup, Tag

from matching_keys import reviewed_keys
from solver import (DEFAULT_BANK, EXAM, LABEL, MATCHING, MULTI, SINGLE, SOURCE_URL,
                    bank_stats, choice_sets, clean_text, format_flags, normalise,
                    review_reasons, validation_errors)

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "sources" / "srwe_final.html"
REPORT = ROOT / "audits" / "answer_bank.json"
QUESTION = re.compile(r"^(\d+)[.)]\s*(?!\d+\.\d+)([^\d].*)$")
CASE = re.compile(r"\bCase\s+(\d+)(?:\s*\(NEW\))?\s*:\s*$", re.I)
TOPIC = re.compile(r"\bTopic\s+(\d+(?:\.\d+)+)\b", re.I)
# These source numbers were present in the first checked release. Reject truncated
# pages, but accept additions, including any future entries in the current gaps.
BASELINE = set(range(1, 175)) - {22, 137}


def text(tag: Tag) -> str:
    return clean_text(tag.get_text(" ", strip=True))


def content(html: str) -> Tag:
    soup = BeautifulSoup(html, "lxml")
    body = soup.select_one(".thecontent") or soup.select_one(".entry-content")
    if not body:
        raise ValueError("No article content found in the source page")
    return body


def read_choices(node: Tag, number: int) -> dict:
    items = node.find_all("li", recursive=False)
    choices = [text(item) for item in items]
    flags = ["correct_answer" in item.get("class", []) or
             item.select_one(".correct_answer") is not None for item in items]
    return {"case": number, "choices": choices,
            "answers": [s for s, ok in zip(choices, flags) if ok],
            "choice_is_correct": flags}


def matching_notes(nodes: list[Tag], images: list[str]) -> list[str]:
    """Preserve published rows and steps as notes, never as a guessed click map."""
    notes = []
    for node in nodes:
        for row in node.select("tr"):
            notes.append(" | ".join(text(cell) for cell in row.select("th,td")))
        if "message_box" in node.get("class", []):
            notes.extend(text(item) for item in node.select("li"))
            for line in node.stripped_strings:
                if re.match(r"^(?:Step\s+)?\d+[.)]\s+", line, re.I):
                    notes.append(clean_text(line))
    if not notes and images:
        notes.append("See the linked source image for the matching diagram.")
    return list(dict.fromkeys(notes)) or ["Manual matching or ordering required."]


def parse_question(number: int, nodes: list[Tag]) -> dict:
    prompt, images, cases, explanations = [], [], [], []
    next_case = None
    activity_link = False
    for index, node in enumerate(nodes):
        classes = node.get("class", [])
        if "topad" in classes or "shareit" in classes:
            continue
        if "message_box" in classes:
            explanations.append(text(node))
            continue
        for img in node.select("img"):
            src = img.get("data-src") or img.get("data-lazy-src") or img.get("src")
            if not src or src.startswith("data:"):
                raise ValueError(f"Q{number} has an unresolved source image")
            images.append(urljoin(SOURCE_URL, src))
        activity_link |= any(re.search(r"\.(?:pka|pkt)(?:[?#]|$)", a["href"], re.I)
                             for a in node.select("a[href]"))
        if node.name == "p":
            part = text(node)
            if index == 0:
                part = QUESTION.fullmatch(part)[2].strip()
            label = CASE.search(part)
            if label:
                next_case = int(label[1])
                part = part[:label.start()].strip()
            if part and not cases:
                prompt.append(part)
        elif node.name == "ul":
            cases.append(read_choices(node, next_case or len(cases) + 1))
            next_case = None
        elif node.name == "pre" or "cbc-code-wrapper" in classes:
            prompt.append(text(node.find("pre") or node))
        elif node.name == "table" and "matching" not in format_flags(" ".join(prompt)):
            prompt.extend(text(row) for row in node.select("tr"))

    question = clean_text(" ".join(prompt))
    flags = format_flags(question)
    primary = cases[0] if cases else {"case": 1, "choices": [], "answers": [],
                                     "choice_is_correct": []}
    answer_count = len(primary["answers"])
    kind = MATCHING if "matching" in flags else MULTI if answer_count > 1 else SINGLE
    explanation = clean_text(" ".join(explanations))
    topic = TOPIC.search(explanation)
    explanation = re.sub(r"^Explanation:\s*(?:Topic\s+[\d.]+\s*)?", "", explanation, flags=re.I)
    q = {
        "id": f"{EXAM}-{number}", "number": number, "prompt": question, "type": kind,
        **primary, "alternatives": cases[1:], "number_of_answers": answer_count,
        "topic": topic[1] if topic else None, "explanation": explanation,
        "matching_notes": matching_notes(nodes, images) if kind == MATCHING else [],
        "has_image": bool(images), "images": list(dict.fromkeys(images)),
        "has_exhibit": "exhibit" in flags, "is_pt_activity": activity_link or "pt_activity" in flags,
    }
    if kind == MATCHING:
        q["matching_map"], q["matching_variants"] = reviewed_keys(question, q["images"])
    q["manual_reasons"] = review_reasons(q)
    q["auto_gradable"] = not q["manual_reasons"]
    return q


def parse_exam_html(html: str) -> dict:
    body = content(html)
    title = text(body.find(["h2", "h3"])) if body.find(["h2", "h3"]) else ""
    if "srwe" not in title.lower() or "final exam" not in title.lower():
        raise ValueError("Unexpected article heading. Expected the SRWE Final Exam.")
    questions = []
    group = []
    number = None
    for node in body.find_all(recursive=False):
        heading = QUESTION.fullmatch(text(node)) if node.name == "p" else None
        if heading:
            if number is not None:
                questions.append(parse_question(number, group))
            group = []
            number = int(heading[1])
        if number is not None:
            group.append(node)
    if number is not None:
        questions.append(parse_question(number, group))
    return {
        "schema_version": 2, "exam": EXAM, "label": LABEL, "source_url": SOURCE_URL,
        "source_title": title, "stats": bank_stats(questions), "questions": questions,
    }


def audit(data: dict, html: str | None = None) -> dict:
    errors = validation_errors(data)
    if errors:
        raise ValueError("Bank validation failed:\n" + "\n".join(errors[:20]))
    questions = data["questions"]
    ids = {q["id"] for q in questions}
    numbers = {q["number"] for q in questions}
    missing = sorted(BASELINE - numbers)
    if missing:
        raise ValueError(f"Refusing to lose previously published items: {missing}")
    groups = defaultdict(list)
    for q in questions:
        groups[normalise(q["prompt"])].append(q["number"])
    cases = [case for q in questions for case in choice_sets(q)]
    counts = {
        "question_headings": len(questions),
        "choice_lists": len(cases),
        "choices": sum(len(c["choices"]) for c in cases),
        "marked_answers": sum(len(c["answers"]) for c in cases),
        "images": sum(len(q["images"]) for q in questions),
    }
    if html is not None:
        body = content(html)
        # Independent counts from the article. Ignore explanation bullets.
        heads = [int(m[1]) for p in body.select("p") if not p.find_parent(class_="message_box")
                 if (m := re.match(r"^(\d+)[.)]\s+(?=\S)", text(p)))]
        lists = [u for u in body.select("ul") if not u.find_parent(class_="message_box")]
        raw = {"question_headings": len(heads), "choice_lists": len(lists),
               "choices": sum(len(u.select("li")) for u in lists),
               "marked_answers": sum(len(u.select(".correct_answer")) for u in lists),
               "images": sum(not img.find_parent(class_="message_box") for img in body.select("img"))}
        if raw != counts or heads != [q["number"] for q in questions]:
            raise ValueError(f"Source coverage mismatch: raw={raw}, parsed={counts}")
    return {
        "exam": LABEL, "source_url": SOURCE_URL,
        "compared_to_html": html is not None,
        "source_sha256": hashlib.sha256(html.encode("utf-8")).hexdigest() if html else None,
        "schema_errors": 0, "unique_ids": len(ids), "source_counts": counts,
        "source_number_gaps": sorted(set(range(1, max(numbers) + 1)) - numbers),
        "repeated_normalised_prompts": [v for v in groups.values() if len(v) > 1],
        "multiple_cases": {str(q["number"]): [c["case"] for c in choice_sets(q)]
                           for q in questions if q["alternatives"]},
        "stats": data["stats"],
        "matching_keys": {q["id"]: {"pairs": len(q["matching_map"]),
                                   "variants": len(q["matching_variants"])}
                          for q in questions if q["type"] == MATCHING},
        "source_caveats": {
            "srwe_final-93": "The source includes two positive lease descriptions and no rejection. "
                             "Use only a complete unambiguous four-role DHCP layout. "
                             "Do not assign DHCPNAK to a successful lease."
        },
        "auto_image_or_exhibit_ids": [q["id"] for q in questions if q["auto_gradable"]
                                     and (q["has_image"] or q["has_exhibit"])],
        "manual_review": {q["id"]: q["manual_reasons"] for q in questions if not q["auto_gradable"]},
    }


def write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(value, encoding="utf-8", newline="\n")
    temporary.replace(path)


def fetch() -> str:
    response = requests.get(SOURCE_URL, timeout=(10, 45))
    response.raise_for_status()
    return response.content.decode("utf-8-sig")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="read the cached article without downloading")
    parser.add_argument("--audit", action="store_true", help="validate the existing bank without changing it")
    parser.add_argument("--source", type=Path, default=CACHE, help="HTML cache file")
    parser.add_argument("--out", type=Path, default=DEFAULT_BANK, help="bank file")
    parser.add_argument("--report", type=Path, default=REPORT, help="audit report file")
    args = parser.parse_args(argv)
    try:
        if args.offline or (args.audit and args.source.exists()):
            html = args.source.read_bytes().decode("utf-8-sig")
        elif args.audit:
            html = None
        else:
            print(f"Fetching {SOURCE_URL}")
            html = fetch()
        if args.audit:
            data = json.loads(args.out.read_text(encoding="utf-8"))
            if html and data != parse_exam_html(html):
                raise ValueError("Saved bank differs from the cached source. Check the HTML before rebuilding.")
        else:
            data = parse_exam_html(html)
        report = audit(data, html)
        if not args.audit:
            if not args.offline:
                write_text(args.source, html)
            write_text(args.out, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        write_text(args.report, json.dumps(report, indent=2, ensure_ascii=False) + "\n")
        print(json.dumps({k: v for k, v in report.items() if k != "manual_review"}, indent=2))
        print(f"PASS - {report['unique_ids']} unique IDs, 0 schema errors. Report: {args.report}")
        return 0
    except (OSError, ValueError, requests.RequestException) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
