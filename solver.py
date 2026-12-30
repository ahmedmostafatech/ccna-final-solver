"""CCNA 2 SRWE Final Exam bank, matching policy and offline verification.

All browser operations live in solve_now.py. Both CLI entry points use it.
"""
from __future__ import annotations

import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz

SOURCE_URL = ("https://itexamanswers.net/ccna-2-v7-0-final-exam-answers-full-"
              "switching-routing-and-wireless-essentials.html")
EXAM = "srwe_final"
LABEL = "CCNA 2 SRWE v7.0 Final Exam"
SINGLE = "multiple_choice_single"
MULTI = "multiple_choice_multi"
MATCHING = "matching"
DATA_DIR = (Path(sys.executable).resolve().parent.parent / "_internal" / "data"
            if getattr(sys, "frozen", False) else Path(__file__).resolve().parent / "data")
DEFAULT_BANK = DATA_DIR / "answers.json"
SCHEMA = DATA_DIR / "answers.schema.json"
Question = dict[str, Any]

# Strip the UI counter and its own brackets, preserving TACACS+, PVST+,
# CLI punctuation and other meaningful characters at the end of a choice.
_COUNTER = re.compile(r"\s*[\[(]?\s*\d+\s+of\s+\d+\s*[\]).]?$", re.I)
_CHOOSE = re.compile(r"\b(?:choose|select)\s+(?:exactly\s+)?(one|two|three|four|[1-4])\b", re.I)
_MATCH = re.compile(
    r"^(?:match\b|order the\b|arrange\b|place the\b|put the\b)|"
    r"\b(?:drag (?:the|each|and drop)|not all options are used|matching pairs)\b")
_PT = re.compile(r"\b(?:pt (?:activity|lab)|packet tracer|pka|pka file)\b")
_EXHIBIT = re.compile(r"\b(?:exhibits?|refer to the (?:diagram|figure|graphic|image|topology))\b")


def clean_text(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", value or "")
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    return " ".join(text.split())


def without_counter(value: str) -> str:
    return _COUNTER.sub("", clean_text(value)).strip()


def normalise(value: str) -> str:
    text = re.sub(r"[^\w\s]", " ", without_counter(value).casefold())
    return " ".join(text.split())


def option_key(value: str) -> str:
    """Keep CLI punctuation, IPv6 colons, signs and mask lengths significant."""
    text = without_counter(value).casefold().translate(str.maketrans("“”‘’–—", "\"\"''--"))
    return text.rstrip(".").strip()


def needed_answer_count(prompt: str) -> int | None:
    found = _CHOOSE.search(clean_text(prompt))
    if not found:
        return None
    raw = found[1].lower()
    return int(raw) if raw.isdigit() else {"one": 1, "two": 2, "three": 3, "four": 4}[raw]


def format_flags(prompt: str) -> list[str]:
    text = normalise(prompt)
    flags = []
    if _EXHIBIT.search(text):
        flags.append("exhibit")
    if _MATCH.search(text):
        flags.append("matching")
    if _PT.search(text):
        flags.append("pt_activity")
    return flags


def review_reasons(q: Question) -> list[str]:
    """Images describe a question, they say nothing about answer availability."""
    if q["type"] == MATCHING:
        return [] if q.get("matching_map") else ["missing_matching_key"]
    if not q["answers"]:
        return ["pt_activity" if q["is_pt_activity"] else "missing_key"]
    return []


def choice_sets(question: Question):
    """Primary options keep the original bank interface. Alternate cases are separate."""
    if question["choices"]:
        yield question
    yield from question["alternatives"]


def bank_stats(questions: list[Question]) -> dict:
    by_type = Counter(q["type"] for q in questions)
    manual = sum(not q["auto_gradable"] for q in questions)
    return {
        "total_questions": len(questions),
        "unique_prompts": len({normalise(q["prompt"]) for q in questions}),
        "by_type": dict(sorted(by_type.items())),
        "by_answer_count": dict(sorted(Counter(str(len(q["answers"])) for q in questions).items())),
        "choice_sets": sum(1 for q in questions for _ in choice_sets(q)),
        "questions_with_images": sum(q["has_image"] for q in questions),
        "exhibit_questions": sum(q["has_exhibit"] for q in questions),
        "image_or_exhibit": sum(q["has_image"] or q["has_exhibit"] for q in questions),
        "pt_activities": sum(q["is_pt_activity"] for q in questions),
        "not_auto_gradable_questions": manual,
        "auto_gradable_questions": len(questions) - manual,
        "auto_choice_questions": sum(q["auto_gradable"] and q["type"] != MATCHING for q in questions),
        "auto_matching_questions": sum(q["auto_gradable"] and q["type"] == MATCHING for q in questions),
        "auto_image_or_exhibit": sum(q["auto_gradable"] and (q["has_image"] or q["has_exhibit"])
                                     for q in questions),
        "matching_pairs": sum(len(q.get("matching_map", {})) for q in questions),
    }


def validation_errors(data: dict, schema_path: Path = SCHEMA) -> list[str]:
    """Validate the public schema, then constraints spanning fields and records."""
    from jsonschema import Draft202012Validator

    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    errors = [f"{err.json_path}: {err.message}"
              for err in Draft202012Validator(schema).iter_errors(data)]
    if errors:
        return errors
    questions = data["questions"]
    if len({q["id"] for q in questions}) != len(questions):
        errors.append("Duplicate question ID")
    numbers = [q["number"] for q in questions]
    if numbers != sorted(set(numbers)):
        errors.append("Question numbers must be unique and in source order")
    if bank_stats(questions) != data["stats"]:
        errors.append("Stored statistics differ from the questions")
    for q in questions:
        prefix = q["id"] + ": "
        prompt = q["prompt"]
        if q["id"] != f"{EXAM}-{q['number']}":
            errors.append(prefix + "ID does not correspond to source number")
        if not normalise(prompt) or clean_text(prompt) != prompt or re.search(r"\bCase \d+.*:$", prompt):
            errors.append(prefix + "empty or unclean prompt")
        if q["has_image"] != bool(q["images"]):
            errors.append(prefix + "image flag mismatch")
        flags = format_flags(prompt)
        if ("exhibit" in flags and not q["has_exhibit"]) or ("pt_activity" in flags and not q["is_pt_activity"]):
            errors.append(prefix + "missing exhibit or PT activity flag")
        if ("matching" in flags) != (q["type"] == MATCHING):
            errors.append(prefix + "matching format mismatch")
        if q["manual_reasons"] != review_reasons(q) or q["auto_gradable"] != (not q["manual_reasons"]):
            errors.append(prefix + "manual review policy mismatch")
        if len(q["answers"]) != q["number_of_answers"]:
            errors.append(prefix + "incorrect answer count")
        if q["type"] == MATCHING:
            if not q["matching_notes"] or q["answers"] or q["choices"]:
                errors.append(prefix + "matching notes and choice fields disagree")
            if not q["matching_map"] and q["matching_variants"]:
                errors.append(prefix + "matching variants without a primary map")
            for key in [q["matching_map"], *q["matching_variants"]]:
                if not key and not q["auto_gradable"]:
                    continue
                if (len(key) < 2 or len({normalise(k) for k in key}) != len(key)
                        or any(not normalise(s) or s != clean_text(s) for s in [*key, *key.values()])):
                    errors.append(prefix + "incomplete, invalid or duplicate matching labels")
        elif not q["choices"] and not q["is_pt_activity"]:
            errors.append(prefix + "missing choice list")
        if not q["choices"] and (q["answers"] or q["choice_is_correct"] or q["alternatives"]):
            errors.append(prefix + "answer data without a primary choice list")
        seen = set()
        for case in choice_sets(q):
            choices, answers = case["choices"], case["answers"]
            if case["case"] in seen:
                errors.append(prefix + "duplicate case number")
            seen.add(case["case"])
            if len(choices) < 2 or len(choices) != len(case["choice_is_correct"]):
                errors.append(prefix + "incomplete choice flags")
            if len({option_key(c) for c in choices}) != len(choices) or any(
                    clean_text(c) != c or not option_key(c) for c in choices):
                errors.append(prefix + "empty, duplicate or unclean choice")
            if answers != [c for c, flag in zip(choices, case["choice_is_correct"]) if flag]:
                errors.append(prefix + "answers disagree with source markers")
            if q["type"] != MATCHING:
                expected = needed_answer_count(prompt) or q["number_of_answers"]
                if not answers or len(answers) != expected or len(answers) != q["number_of_answers"]:
                    errors.append(prefix + "incorrect number of marked answers")
                if (q["type"] == MULTI) != (len(answers) > 1):
                    errors.append(prefix + "incorrect single/multiple choice classification")
    return errors


def compatible_terms(left: str, right: str) -> bool:
    """Reject high-scoring pairs that differ on a number or a crucial qualifier."""
    critical = r"\d+|\b(?:no|not|without|except|enable\w*|disable\w*|allow\w*|deny\w*|" \
               r"source|destination|multicast|unicast|broadcast|stateful|stateless)\b"
    return re.findall(critical, left) == re.findall(critical, right)


def similarity(a: str, b: str) -> float:
    return .8 * fuzz.ratio(a, b) + .2 * fuzz.token_sort_ratio(a, b)


def _best_label(key: str, choices: list[str]) -> tuple[int, float] | None:
    """Return a unique index. Near-identical addresses and short labels stay exact."""
    if not key:
        return None
    exact = [i for i, value in enumerate(choices) if value == key]
    if exact:
        return (exact[0], 100.0) if len(exact) == 1 else None
    if len(key) < 14 or re.search(r"[:/#]|\d+\.\d+", key):
        return None
    ranked = sorted(((similarity(key, value), i) for i, value in enumerate(choices)
                     if compatible_terms(key, value)), reverse=True)
    if not ranked or ranked[0][0] < 94 or (
            len(ranked) > 1 and ranked[0][0] - ranked[1][0] < 4):
        return None
    return ranked[0][1], ranked[0][0]


def _align(keys: list[str], choices: list[str]) -> dict[str, tuple[int, float]]:
    """One visible item can supply evidence for only one stored choice."""
    matches = {key: hit for key in keys if (hit := _best_label(key, choices))}
    usage = Counter(index for index, _ in matches.values())
    return {k: hit for k, hit in matches.items() if usage[hit[0]] == 1}


def option_indices(options: list[str], answers: list[str]) -> tuple[int, ...]:
    visible = [option_key(text) for text in options]
    wanted = [option_key(text) for text in answers]
    if not all(visible) or len(set(visible)) != len(visible):
        return ()
    hits = _align(wanted, visible)
    return tuple(sorted(i for i, _ in hits.values())) if len(hits) == len(answers) else ()


def _prompt_stem(text: str) -> str:
    """Remove optional UI instructions, leaving numeric and negative qualifiers."""
    stem = re.sub(r"^refer to the (?:exhibits?|graphic|figure|diagram)\b\s*", "", text)
    stem = re.sub(r"\bnot all options are used$", "", stem)
    return re.sub(r"\b(?:choose|select) (?:exactly )?(?:one|two|three|four|[1-4])$", "", stem).strip()


def _prompt_score(key: str, known: str, exhibit: bool) -> float:
    if key == known:
        return 100.0
    a, b = _prompt_stem(key), _prompt_stem(known)
    if not a or not b:
        # A generic exhibit caption is useful only with a whole, unique choice set.
        return 72.0 if exhibit and key.startswith("refer to the ") and not a else 0.0
    if a == b:
        return 99.0
    if exhibit and min(len(a), len(b)) >= 36 and (b.endswith(a) or a.endswith(b)):
        # Some versions render topology alt text or a CLI example separately.
        return 91.0
    if not compatible_terms(a, b):
        return 0.0
    return similarity(a, b)


@dataclass(frozen=True)
class Decision:
    ids: tuple[str, ...]
    score: float
    review: tuple[str, ...]
    indices: tuple[int, ...] = ()
    pairs: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class _ChoiceHit:
    id: str
    score: float
    indices: tuple[int, ...]


def _rank_choices(candidates: list[tuple[Question, float]], prompt: str,
                  options: list[str]) -> Decision:
    """Score each published case before deciding between close prompt matches."""
    ids = tuple(q["id"] for q, _ in candidates)
    best_prompt = max((score for _, score in candidates), default=0.0)
    if not options:
        return Decision(ids, best_prompt, ("no_mcq_options",))
    if not candidates:
        return Decision((), best_prompt, ("uncertain_prompt",))
    visible = [option_key(value) for value in options]
    if not all(visible) or len(set(visible)) != len(visible):
        return Decision(ids, best_prompt, ("ambiguous_or_missing_options",))
    hits = []
    required = needed_answer_count(prompt)
    reason = "ambiguous_or_missing_options"
    for q, prompt_score in candidates:
        cases = list(choice_sets(q))
        distinct_keys = {tuple(sorted(option_key(a) for a in c["answers"])) for c in cases}
        if len(distinct_keys) > 1 and required and normalise(prompt) == normalise(q["prompt"]):
            # A new arrangement of known alternatives is usable only when every
            # visible label has the same correctness flag in all published cases.
            flags = defaultdict(set)
            for case in cases:
                for label, correct in zip(case["choices"], case["choice_is_correct"]):
                    flags[option_key(label)].add(correct)
            if all(len(flags[label]) == 1 for label in visible):
                indices = tuple(i for i, label in enumerate(visible) if flags[label] == {True})
                if len(indices) == required:
                    hits.append(_ChoiceHit(q["id"], 100.0, indices))
        for case in cases:
            wanted = [option_key(v) for v in case["answers"]]
            if not wanted or (required and required != len(wanted)):
                reason = "answer_count_mismatch"
                continue
            stored = [option_key(v) for v in case["choices"]]
            aligned = _align(stored, visible)
            overlap = sum(score for _, score in aligned.values()) / max(len(stored), len(visible))
            if len(distinct_keys) > 1 and overlap < 94:
                # A single alternate distractor can change which three answers are valid.
                reason = "unresolved_choice_set"
                continue
            if any(answer not in aligned for answer in wanted):
                continue
            answer_fit = sum(aligned[v][1] for v in wanted) / len(wanted)
            indices = tuple(sorted(aligned[v][0] for v in wanted))
            if prompt_score < 86:
                if overlap < 99.99 or answer_fit < 99.99:
                    continue
            elif overlap < (60 if prompt_score >= 98 else 75):
                continue
            score = .52 * prompt_score + .35 * overlap + .13 * answer_fit
            if score >= 84:
                hits.append(_ChoiceHit(q["id"], score, indices))
    if not hits:
        return Decision(ids, best_prompt, (reason,))
    best = max(hits, key=lambda hit: hit.score)
    tied = [h for h in hits if best.score - h.score < 2.5]
    if any(h.indices != best.indices for h in tied):
        return Decision(tuple(dict.fromkeys(h.id for h in tied)), best.score, ("ambiguous_choice_set",))
    # Equal evidence is harmless only if all those records recommend identical clicks.
    winners = tuple(dict.fromkeys(h.id for h in tied if h.score == best.score))
    return Decision(winners, best.score, (), best.indices)


def row_key(text: str) -> str:
    """Ignore Adapt's letter markers, counters and unused target placeholders."""
    text = without_counter(text)
    text = re.sub(r"^(?:[B-Z][.):]?|A[.):])\s+", "", text)
    text = re.sub(r"^A (?=[A-Z]|a |the |an |step |layer |[A-Za-z]+ VLAN)", "", text)
    text = re.sub(r"\s+(?:[A-Z]|Target)$", "", text)
    key = normalise(text)
    key = re.sub(r"^step\s*(\d+)$", r"step \1", key)
    key = re.sub(r"\bboot up\b", "bootup", key)
    return {"data vlans": "data vlan"}.get(key, key)


def _pair_plan(mapping: dict[str, str], rows: list[str], pools: list[list[str]],
               *, shared: bool, reverse: bool, reusable: bool) -> tuple[tuple[int, int], ...]:
    """Plan every connection without changing the page. Reject incomplete layouts."""
    required = [(row_key(k), row_key(v)) for k, v in mapping.items()]
    if reverse:
        required = [(v, k) for k, v in required]
    if len(rows) < len(required) or (not shared and len(rows) != len(required)):
        return ()
    if shared and len(pools[0]) < len(required) and not reusable:
        return ()
    # Object matching may include distractors, but a complete mapping must
    # exhaust at least one side. In particular, never guess a fifth DHCP pair.
    if shared and len(rows) > len(required) and len(pools[0]) > len(required):
        return ()
    placed, used, pairs = set(), set(), []
    for left, right in required:
        hit = _best_label(left, rows)
        if hit is None or hit[0] in placed:
            return ()
        i = hit[0]
        pool = pools[0] if shared else pools[i]
        matches = [j for j, value in enumerate(pool) if value == right]
        if shared and len(matches) > 1 and sum(v == right for _, v in required) == len(matches):
            # Equivalent drag slots under one shared category can be filled in any order.
            j = next((idx for idx in matches if idx not in used), None)
        else:
            target = _best_label(right, pool)
            j = target[0] if target else None
        if j is None or (shared and j in used and not reusable):
            return ()
        placed.add(i)
        used.add(j)
        pairs.append((i, j))
    return tuple(sorted(pairs))


class AnswerBank:
    def __init__(self, path: Path = DEFAULT_BANK):
        self.path = Path(path)
        self.data = json.loads(self.path.read_text(encoding="utf-8"))
        errors = validation_errors(self.data)
        if errors:
            raise ValueError("Invalid Final Exam bank: " + " / ".join(errors[:5]))
        self.questions = self.data["questions"]
        self.groups: dict[str, list[Question]] = defaultdict(list)
        for question in self.questions:
            self.groups[normalise(question["prompt"])].append(question)

    def stats(self) -> dict:
        return self.data["stats"]

    def _similar(self, prompt: str, *, matching: bool) -> list[tuple[Question, float]]:
        key = normalise(prompt)
        if not key:
            return []
        hits = []
        for known, group in self.groups.items():
            for q in group:
                if (q["type"] == MATCHING) != matching or not q["auto_gradable"]:
                    continue
                exhibit = q["has_image"] or q["has_exhibit"]
                score = _prompt_score(key, known, exhibit)
                if score >= 86 or (not matching and exhibit and score >= 72):
                    hits.append((q, score))
        return hits

    def candidates(self, prompt: str) -> tuple[tuple[Question, ...], float]:
        key = normalise(prompt)
        if key in self.groups:
            return tuple(self.groups[key]), 100.0
        ranked = self._similar(prompt, matching="matching" in format_flags(prompt))
        best = max((score for _, score in ranked), default=0.0)
        return tuple(q for q, score in ranked if best - score < 3), best

    def match(self, prompt: str) -> tuple[Question, float] | None:
        """Prompt-only lookup. A live selection always requires visible evidence."""
        matches, score = self.candidates(prompt)
        if matches and score >= 90 and len({normalise(q["prompt"]) for q in matches}) == 1:
            return matches[0], score
        return None

    def decide(self, prompt: str, options: list[str], live_flags=()) -> Decision:
        flags = set(live_flags).union(format_flags(prompt))
        if "matching" in flags:
            return Decision((), 0, ("missing_matching_controls",))
        candidates = self._similar(prompt, matching=False)
        if "pt_activity" in flags:
            candidates = [(q, s) for q, s in candidates if q["is_pt_activity"]]
            if not candidates:
                return Decision((), 0, ("pt_activity",))
        return _rank_choices(candidates, prompt, options)

    def recognises_rows(self, prompt: str, rows: list[str]) -> bool:
        """Check the complete row side before opening dynamically created menus."""
        labels = [row_key(row) for row in rows]
        for q, _ in self._similar(prompt, matching=True):
            for mapping in [q["matching_map"], *q["matching_variants"]]:
                if len(rows) != len(mapping):
                    continue
                for side in (mapping.keys(), mapping.values()):
                    if len(_align([row_key(v) for v in side], labels)) == len(rows):
                        return True
        return False

    def decide_matching(self, prompt: str, rows: list[str], pools: list[list[str]],
                        *, shared: bool = False, reusable: bool = False) -> Decision:
        """Match either orientation of dropdowns, pair buttons or drag targets."""
        candidates = self._similar(prompt, matching=True)
        if not rows or not pools or len(pools) != (1 if shared else len(rows)) or not all(pools):
            return Decision((), 0, ("missing_matching_controls",))
        left = [row_key(row) for row in rows]
        choices = [[row_key(value) for value in pool] for pool in pools]
        plans = []
        for question, score in candidates:
            for mapping in [question["matching_map"], *question["matching_variants"]]:
                for reverse in (False, True):
                    plan = _pair_plan(mapping, left, choices, shared=shared,
                                      reverse=reverse, reusable=reusable)
                    if plan:
                        plans.append((score, question["id"], plan))
        if not plans:
            return Decision(tuple(q["id"] for q, _ in candidates), 0, ("unresolved_matching_rows",))
        best, _, plan = max(plans)
        tied = [(key, pairs) for score, key, pairs in plans if best - score < 3]
        ids = tuple(dict.fromkeys(key for key, _ in tied))
        if any(pairs != plan for _, pairs in tied):
            return Decision(ids, best, ("ambiguous_matching_rows",))
        return Decision(ids, best, (), pairs=plan)


def verify_offline(bank: AnswerBank) -> int:
    """Exercise production decisions, including every case and row orientation."""
    hits = noisy_hits = sets = verified_sets = matched = image_hits = 0
    duplicates = resolved_duplicates = exhibits = resolved_exhibits = 0
    maps = map_hits = 0
    failures = []
    for q in bank.questions:
        prompt = q["prompt"]
        noisy = "\ufeff" + prompt[:5] + "\u200b" + prompt[5:] + "  1 of 42"
        for value in (prompt, noisy):
            group, score = bank.candidates(value)
            if score != 100 or q["id"] not in {item["id"] for item in group}:
                failures.append(f"{q['id']} prompt lookup")
            elif value == prompt:
                hits += 1
            else:
                noisy_hits += 1
        if not q["auto_gradable"]:
            if bank.decide(noisy, q["choices"]).indices:
                failures.append(f"{q['id']} missing key was selected")
            continue
        before = len(failures)
        if q["type"] == MATCHING:
            for key in [q["matching_map"], *q["matching_variants"]]:
                maps += 1
                rows = list(reversed(key))
                values = list(dict.fromkeys(key.values()))
                pools = [values[i % len(values):] + values[:i % len(values)] for i in range(len(rows))]
                result = bank.decide_matching(noisy, rows, pools)
                expected = tuple((i, pools[i].index(key[row])) for i, row in enumerate(rows))
                if (not bank.recognises_rows(noisy, rows) or result.review or
                        result.pairs != expected or q["id"] not in result.ids):
                    failures.append(f"{q['id']} dropdown map")
                    continue
                targets = list(key.values())
                result = bank.decide_matching(noisy, rows, [targets], shared=True)
                if (result.review or len(result.pairs) != len(rows)
                        or any(key[rows[i]] != targets[j] for i, j in result.pairs)):
                    failures.append(f"{q['id']} matching targets")
                    continue
                if len(set(targets)) == len(targets):
                    result = bank.decide_matching(noisy, targets, [rows], shared=True)
                    if result.review or any(key[rows[j]] != targets[i] for i, j in result.pairs):
                        failures.append(f"{q['id']} reversed matching targets")
                        continue
                map_hits += 1
        for case in choice_sets(q):
            sets += 1
            options = list(reversed(case["choices"]))
            rendered = [f"{value}\u200b {i + 1} of {len(options)}" for i, value in enumerate(options)]
            flags = ("image",) if q["has_image"] else ()
            decision = bank.decide(noisy, rendered, flags)
            answers = sorted(case["answers"])
            if (decision.review or q["id"] not in decision.ids or
                    sorted(options[i] for i in decision.indices) != answers):
                failures.append(f"{q['id']} case {case['case']} incorrect choice ranking")
            else:
                verified_sets += 1
            if len(group) > 1:
                duplicates += 1
                exact = {e["id"] for e in group if sorted(e["choices"]) == sorted(case["choices"])}
                if set(decision.ids) == exact:
                    resolved_duplicates += 1
                else:
                    failures.append(f"{q['id']} duplicate prompt")
            if q["has_image"] or q["has_exhibit"]:
                exhibits += 1
                generic = bank.decide("Refer to the exhibit.", rendered, ("image",))
                if (set(generic.ids) == {q["id"]} and not generic.review
                        and sorted(options[i] for i in generic.indices) == answers):
                    resolved_exhibits += 1
                else:
                    failures.append(f"{q['id']} exhibit tie-break")
        if len(failures) == before:
            matched += 1
            image_hits += int(q["has_image"] or q["has_exhibit"])
    total = len(bank.questions)
    stats = bank.stats()
    print(f"{LABEL} | {total} unique IDs | 0 schema errors")
    print(f"Matcher self-check: {hits}/{total} prompts re-matched ({hits/total:.1%})")
    print(f"Unique normalized prompts: {len(bank.groups)} | zero-width/counter variants: {noisy_hits}/{total}")
    print(f"Reordered choice sets: {verified_sets}/{sets} | duplicate prompt cases: "
          f"{resolved_duplicates}/{duplicates}")
    print(f"Exhibit tie-breaks with identical caption: {resolved_exhibits}/{exhibits}")
    print(f"Matching keys including variants: {map_hits}/{maps} | image/exhibit records: "
          f"{image_hits}/{stats['image_or_exhibit']}")
    print(f"Auto-solvable: {matched}/{total} | missing keys: {stats['not_auto_gradable_questions']}")
    for failure in failures[:10]:
        print("FAIL:", failure)
    if failures or not total or hits != total or matched != stats["auto_gradable_questions"]:
        print("RESULT: FAIL")
        return 1
    print("RESULT: PASS - offline bank, option ranking and matching rows.")
    return 0


if __name__ == "__main__":
    from solve_now import cli
    raise SystemExit(cli())
