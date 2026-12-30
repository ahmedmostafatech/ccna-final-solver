"""Guarded, iframe-only runner for the CCNA 2 SRWE Final Exam Edition."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import random
import re
import sys
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl, unquote, urlsplit

from playwright.sync_api import Error as PlaywrightError, sync_playwright

from adapt_matching import CONTROLS, MatchingSession, UnsafeMatch
from solver import DEFAULT_BANK, AnswerBank, clean_text, format_flags, normalise as norm, verify_offline

FROZEN = bool(getattr(sys, "frozen", False))
ROOT = Path(sys.executable).resolve().parent.parent if FROZEN else Path(__file__).resolve().parent
BANK = DEFAULT_BANK
RUNTIME = Path(os.environ.get("CCNA_SOLVER_RUNTIME", ROOT / "runtime"))
STOP_FILE = os.environ.get("CCNA_SOLVER_STOP_FILE")
CDP_PORT = 9222
BLOCK = ".component.is-question"
OPTION = ".mcq__item.js-mcq-item"
ACTIVE = "button.block-button.active-block"


class SolverStopped(KeyboardInterrupt):
    """Cooperative cancellation requested by the desktop launcher."""


class Paused(RuntimeError):
    """An exam guard or a transition could not be verified."""


def check_stop():
    if STOP_FILE and Path(STOP_FILE).exists():
        raise SolverStopped


def pause(seconds):
    deadline = time.monotonic() + seconds
    while True:
        check_stop()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(0.1, remaining))


def view_id(url: str) -> str | None:
    parts = urlsplit(url)
    query = parts.query + "&" + parts.fragment.partition("?")[2]
    values = [v.strip() for k, v in parse_qsl(query, keep_blank_values=True)
              if k.lower() == "view"]
    return values[0] if len(values) == 1 and values[0] else None


def launch_url(url: str) -> bool:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    route = parsed.path + "/" + parsed.fragment.partition("?")[0]
    return (parsed.scheme == "https" and (host == "netacad.com" or host.endswith(".netacad.com"))
            and "launch" in route.lower() and bool(view_id(url)))


def resource_iframe(page, frame) -> bool:
    if frame.page != page or frame == page.main_frame or frame.parent_frame is None or frame.is_detached():
        return False
    parsed = urlsplit(frame.url)
    host = (parsed.hostname or "").lower()
    return bool(parsed.scheme == "https" and host and (
        "authoring-resources" in host.split(".") or
        "authoring-resources" in unquote(parsed.path).lower().split("/")))


def exam_context_ok(page, frame) -> bool:
    """Read titles and non-question headers only, never the whole frame body."""
    if not launch_url(page.url) or not resource_iframe(page, frame):
        return False
    try:
        owner = frame.frame_element()
        try:
            if not overlaps_viewport(owner):
                return False
        finally:
            owner.dispose()
        headers = frame.locator(
            "h1, h2, .page__title-inner, .article__title-inner, .course__title, "
            ".exam-title, .assessment-title, .assessment__title, .page__title, "
            ".navigation__title, .component__title-inner, .page__display-title, .top-text"
        ).evaluate_all("""els => els.filter(e => {
            for (let n = e; n; n = n.parentElement || n.getRootNode().host) {
                if (n.matches('.component.is-question, .block, [aria-hidden=true], [hidden]')) return false;
            }
            return true;
        }).map(e => e.textContent).join(' ')""")
        frame_context = norm(" ".join((frame.title(), headers,
                                       unquote(urlsplit(frame.url).path))).replace("_", " "))
        # Secure assessments use a generic iframe title; the launch tab names the course.
        context = norm(" ".join((frame_context, page.title(),
                                 unquote(urlsplit(page.url).path))).replace("_", " "))
    except PlaywrightError:
        return False
    final = re.search(r"\bfinal exam(?:ination)?\b", frame_context)
    srwe = re.search(r"\bsrwe\b|\bccna\s*2\b|\bswitching routing and wireless essentials\b", context)
    return bool(final and srwe and not re.search(r"\bcheckpoint\b|\bpractice final\b", context))


@dataclass(frozen=True)
class Exam:
    page: object
    frame: object
    initial_url: str
    initial_frame_url: str
    initial_view: str

    def guard(self, number: int | None = None) -> None:
        check_stop()
        if self.page.url != self.initial_url or view_id(self.page.url) != self.initial_view:
            raise Paused("the NetAcad launch URL or view changed")
        if self.frame.url != self.initial_frame_url or not exam_context_ok(self.page, self.frame):
            raise Paused("the original SRWE Final Exam iframe is no longer active")
        if number is not None and active_number(self.frame) != number:
            raise Paused("the active question changed before the click")
        if number is not None:
            if final_page(self.frame):
                raise Paused("the final submission confirmation is active")
            progress(self.frame)


def find_exam(browser) -> Exam:
    candidates = []
    for context in browser.contexts:
        for page in context.pages:
            check_stop()
            if not launch_url(page.url):
                continue
            for frame in page.frames:
                if exam_context_ok(page, frame):
                    candidates.append(Exam(page, frame, page.url, frame.url, view_id(page.url)))
    if len(candidates) != 1:
        raise Paused(f"found {len(candidates)} eligible SRWE Final Exam iframes. "
                     "Open one NetAcad launch tab with a view ID and an authoring-resources exam iframe.")
    exam = candidates[0]
    exam.page.set_default_timeout(1800)
    exam.guard()
    print("GUARD Captured the active launch URL, view ID and SRWE Final Exam iframe.")
    return exam


def overlaps_viewport(element):
    try:
        return bool(element.evaluate('''e => {
            const w = e.ownerDocument.defaultView;
            const r = e.getBoundingClientRect();
            if (r.width <= 0 || r.height <= 0 || r.right <= 0 || r.bottom <= 0 ||
                r.left >= w.innerWidth || r.top >= w.innerHeight) return false;
            let node = e;
            while (node) {
                if (node.nodeType === 1) {
                    const style = w.getComputedStyle(node);
                    if (node.getAttribute('aria-hidden') === 'true' ||
                        style.display === 'none' || style.visibility === 'hidden' ||
                        Number(style.opacity) === 0) return false;
                    node = node.parentElement || node.getRootNode().host || null;
                } else node = node.host || null;
            }
            return true;
        }'''))
    except PlaywrightError:
        return False


def visible_in_component(element):
    """Check render visibility without discarding below-fold child controls."""
    try:
        if not element.is_visible():
            return False
        return bool(element.evaluate('''e => {
            const w = e.ownerDocument.defaultView;
            let node = e;
            while (node) {
                if (node.nodeType === 1) {
                    const style = w.getComputedStyle(node);
                    if (node.getAttribute('aria-hidden') === 'true' ||
                        style.display === 'none' || style.visibility === 'hidden' ||
                        Number(style.opacity) === 0) return false;
                    node = node.parentElement || node.getRootNode().host || null;
                } else node = node.host || null;
            }
            return true;
        }'''))
    except PlaywrightError:
        return False


def active_block_label(frame):
    active = frame.locator(ACTIVE).all()
    return clean_text(active[0].inner_text()) if len(active) == 1 else ""


def active_number(frame):
    match = re.fullmatch(r"Q\s*([1-9]\d*)", active_block_label(frame), re.I)
    return int(match[1]) if match else None


def final_page(frame):
    if norm(active_block_label(frame)) in {"submit page", "submit exam", "final submit", "submit"}:
        return True
    confirmations = frame.get_by_text(re.compile(r"^Yes,?\s+confirm my submission[.!]?$", re.I))
    return any(overlaps_viewport(label) for label in confirmations.all())


def progress(frame):
    number = active_number(frame)
    counters = set()
    for label in frame.locator(".question-label").all():
        if not visible_in_component(label):
            continue
        match = re.fullmatch(r"([1-9]\d*)\s+of\s+([1-9]\d*)\s+Questions", clean_text(label.text_content()), re.I)
        if match and int(match[1]) <= int(match[2]):
            counters.add((int(match[1]), int(match[2])))
    if counters:
        if len(counters) != 1 or next(iter(counters))[0] != number:
            raise Paused("the question counter and active Q button disagree")
        return next(iter(counters))
    total = sum(bool(re.fullmatch(r"Q\s*\d+", text.strip(), re.I))
                for text in frame.locator("button.block-button").all_inner_texts())
    return (number, total) if number and total else None


def active_question_container(frame, expected=None):
    """Index by the sole active Adapt button before reading any question text."""
    number = active_number(frame)
    if number is None or (expected is not None and number != expected):
        return None
    active = frame.locator(ACTIVE)
    block_id = active.get_attribute("data-block-id") if active.count() == 1 else None
    if block_id:
        if not re.fullmatch(r"[\w-]+", block_id):
            return None
        blocks = frame.locator(f'.block[data-socialgoodpulse-id="{block_id}"]').locator(BLOCK)
        if blocks.count() != 1:
            return None
        block = blocks.first
        return block if overlaps_viewport(block) else None
    blocks = frame.locator(BLOCK)
    if blocks.count() < number:
        return None
    block = blocks.nth(number - 1)
    return block if overlaps_viewport(block) else None


def question_text(frame, container=None):
    container = container or active_question_container(frame)
    if not container or not overlaps_viewport(container):
        return ""
    for selector in (".mcq__body-inner", ".component__body-inner", ".question-body",
                     ".component__body", ".component__title-inner", ".article__content"):
        texts = [clean_text(item.inner_text()) for item in container.locator(selector).all()
                 if visible_in_component(item)]
        if any(texts):
            return max(texts, key=len)
    return ""


def active_options(frame, container=None):
    container = container or active_question_container(frame)
    if not container or not overlaps_viewport(container):
        return []
    return [item for item in container.locator(OPTION).all() if visible_in_component(item)]


def option_text(item):
    labels = item.locator("label.js-item-label")
    return clean_text((labels.first if labels.count() == 1 else item).inner_text())


def option_selected(item):
    return bool(item.evaluate("""e =>
        e.getAttribute('aria-checked') === 'true' ||
        e.classList.contains('selected') || e.classList.contains('is-selected') ||
        e.matches('input:checked') || e.querySelector('input:checked,[aria-checked=true]')"""))


def live_flags(container):
    """Image metadata never blocks a complete prompt and option match."""
    flags = []
    classes = (container.get_attribute("class") or "").lower()
    if ("matching" in classes or "dragdrop" in classes or "ordering" in classes
            or container.locator(CONTROLS).count()):
        flags.append("matching")
    if "ptactivity" in classes or container.locator(
            'a[href*=".pka" i], a[href*=".pkt" i], .pt-activity').count():
        flags.append("pt_activity")
    if container.locator("img, picture, canvas, [role=img], .exhibit, .graphic__image").count():
        flags.append("image")
    return flags


def stable_question(exam: Exam, *, after=None, seconds=20):
    """Require a changed active number AND a settled on-screen component."""
    end = time.monotonic() + seconds
    last_state, stable = None, 0
    while time.monotonic() < end:
        exam.guard()
        frame = exam.frame
        if final_page(frame):
            return None
        number = active_number(frame)
        container = active_question_container(frame, number) if number and number != after else None
        if container:
            box = container.bounding_box()
            prompt = question_text(frame, container)
            if box and active_number(frame) == number and (
                    prompt or live_flags(container) or container.locator(OPTION).count()):
                state = (number, norm(prompt), round(box["x"]), round(box["y"]))
                stable = stable + 1 if state == last_state else 0
                last_state = state
                if stable >= 2:
                    return number, container, prompt
            else:
                last_state, stable = None, 0
        else:
            last_state, stable = None, 0
        pause(.15)
    if after:
        raise Paused(f"no confirmed block transition after Q{after}")
    raise Paused("the active question did not settle inside the iframe viewport")


# Adapt places some controls just outside the component in a block footer.
# Validate ancestry before reading text so we never inspect sibling questions.
_TARGET = r"""(el, {block, kind, active}) => {
    const up = n => n.parentElement || n.getRootNode().host;
    const parent = (node, selector) => {
        for (let n = node; n; n = up(n)) if (n.matches(selector)) return n;
        return null;
    };
    if (!el.isConnected || !block.isConnected || el.ownerDocument !== block.ownerDocument) return false;
    if (!el.getClientRects().length || getComputedStyle(el).visibility === 'hidden') return false;
    const owner = parent(el, '.component.is-question');
    if (owner && owner !== block) return false;
    const group = '.block, block-view, .question-block';
    const footer = parent(el, group);
    if (!owner && footer && footer !== parent(block, group)) return false;
    const toolbar = parent(el, 'secure-toolbar-view');
    let secureToolbar = false;
    if (toolbar) {
        const strip = parent(block, '.abs__container');
        const questionBlock = parent(block, '.block[data-socialgoodpulse-id]');
        if (!strip || parent(toolbar, '.abs__container') !== strip ||
            !parent(el, '.abs__toolbar.js-abs-toolbar') || !questionBlock ||
            !active || !active.isConnected || active.ownerDocument !== block.ownerDocument ||
            !active.matches('button.block-button.active-block') ||
            !/^Q\s*[1-9]\d*$/i.test(active.innerText.trim()) ||
            !active.getAttribute('data-block-id') ||
            active.getAttribute('data-block-id') !== questionBlock.getAttribute('data-socialgoodpulse-id'))
            return false;
        secureToolbar = true;
    }
    if (parent(el, '.submit-page, .submitPage, .submit-page__inner, .final-submit, ' +
                   '.skip-all, [data-action="skip-all"], .confirmation, .confirm-submission, .assessment-status, ' +
                   '[role=dialog], [aria-hidden=true], [inert]')) return false;
    if (el.matches(':disabled, .is-disabled, [aria-disabled=true]')) return false;
    if (!owner && !secureToolbar) {
        if (kind === 'option') return false;
        if (!footer) {
            // An external footer must be a direct sibling of the component, or
            // contained in that sibling, with no final confirmation controls.
            const root = up(block);
            const wrapper = up(el);
            if (!root || !wrapper || (wrapper !== root && up(wrapper) !== root)) return false;
            if (wrapper !== root && wrapper.querySelector('input[type=checkbox], [role=checkbox]'))
                return false;
            if (wrapper === root && [...root.children].some(child =>
                    child !== block && child.matches('label, input[type=checkbox], [role=checkbox]')))
                return false;
        }
        const a = el.getBoundingClientRect(), b = block.getBoundingClientRect();
        const gapX = Math.max(b.left - a.right, a.left - b.right, 0);
        const gapY = Math.max(b.top - a.bottom, a.top - b.bottom, 0);
        if (gapX > 120 || gapY > 80) return false;
        if (!footer && kind === 'skip' && (gapX > 0 || gapY > 0)) return false;
    }
    const plain = s => (s || '').replace(/\s+/g, ' ').trim().toLowerCase();
    const text = plain(el.innerText);
    const label = plain(el.getAttribute('aria-label'));
    const banned = /skip\s*all|confirm\s+my\s+submission|submit\s+(?:exam|assessment)|final\s+submit/;
    if (banned.test(text + ' ' + label)) return false;
    if (kind === 'skip') {
        if (el.matches('label') && el.control) {
            if (secureToolbar) {
                if (!el.control.matches('input#skip-question[type=checkbox]') ||
                    parent(el.control, 'secure-toolbar-view') !== toolbar ||
                    !parent(el.control, '.abs__skip-button.js-abs-toolbar-bottom')) return false;
            } else if (parent(el.control, '.component.is-question') !== block) return false;
        }
        return el.matches('button,label') && text === 'skip question' &&
               (!label || label === 'skip question');
    }
    if (kind === 'submit') {
        return el.matches('button.submit-button') && text === 'submit' &&
               (!label || /^(?:submit|submit (?:answer|question))$/.test(label));
    }
    if (kind !== 'option' || !el.matches('.mcq__item.js-mcq-item') || owner !== block) return false;
    return [...el.querySelectorAll('label')].every(label => !label.control || el.contains(label.control));
}"""


def valid_target(element, container, kind, exam):
    handle = container.element_handle()
    active = exam.frame.locator(ACTIVE)
    active_handle = active.element_handle() if active.count() == 1 else None
    try:
        return bool(element.evaluate(_TARGET, {"block": handle, "kind": kind, "active": active_handle}))
    finally:
        handle.dispose()
        if active_handle:
            active_handle.dispose()


def find_control(exam, number, kind):
    if final_page(exam.frame):
        return None
    exam.guard(number)
    block = active_question_container(exam.frame, number)
    if not block:
        raise Paused(f"Q{number} is no longer on screen")
    selector = "button.submit-button" if kind == "submit" else "button, label"
    # Reject every unrelated owner in a single pass before reading any text.
    controls = exam.frame.locator(selector)
    block_handle = block.element_handle()
    active = exam.frame.locator(ACTIVE)
    active_handle = active.element_handle() if active.count() == 1 else None
    try:
        indices = controls.evaluate_all(
            "(els, state) => els.flatMap((el, i) => (" + _TARGET + ")(el, state) ? [i] : [])",
            {"block": block_handle, "kind": kind, "active": active_handle},
        )
    finally:
        block_handle.dispose()
        if active_handle:
            active_handle.dispose()
    candidates = [controls.nth(i) for i in indices if visible_in_component(controls.nth(i))]
    if len(candidates) > 1:
        raise Paused(f"ambiguous {kind} control on Q{number}")
    return candidates[0] if candidates else None


def assert_question(exam, number, prompt):
    exam.guard(number)
    block = active_question_container(exam.frame, number)
    if not block or question_text(exam.frame, block) != prompt:
        raise Paused(f"Q{number} moved or changed")
    return block


def click_inside_exam(exam, number, prompt, element, kind, expected_text=None):
    """Freeze the target, then recheck ownership and the active block before input."""
    if kind not in {"option", "skip", "submit"}:
        raise Paused("action is not a question control")
    block = assert_question(exam, number, prompt)
    handle = element.element_handle()
    try:
        if not valid_target(handle, block, kind, exam) or not visible_in_component(element):
            raise Paused(f"{kind} is outside the active block or disabled")
        handle.scroll_into_view_if_needed(timeout=1800)
        block = assert_question(exam, number, prompt)
        if not valid_target(handle, block, kind, exam) or not overlaps_viewport(handle):
            raise Paused(f"{kind} changed while scrolling")
        if kind == "option" and (option_text(element) != expected_text or "matching" in live_flags(block)):
            raise Paused("option or question format changed")
        exam.guard(number)
        print(f"ACTION Q{number} {kind}")
        try:
            handle.click(timeout=5000 if kind == "submit" else 1800, no_wait_after=True)
        except PlaywrightError:
            if kind == "submit":
                # The secure assessment can advance before Chrome acknowledges input.
                # Confirm that transition; never retry a possibly successful Submit.
                exam.guard()
                if final_page(exam.frame) or active_number(exam.frame) == number + 1:
                    return
            if kind != "option":
                raise
        if kind != "option":
            return
        pause(.08)
        if option_selected(handle):
            return
        block = assert_question(exam, number, prompt)
        if not valid_target(handle, block, kind, exam) or option_text(element) != expected_text:
            raise Paused("option changed before label fallback")
        exam.guard(number)
        # Only the single visible label belonging to this exact option may be used.
        clicked = handle.evaluate(r"""e => {
            const labels = e.querySelectorAll('label.js-item-label, label');
            if (labels.length !== 1 || e.querySelector('input:checked,[aria-checked=true]')) return false;
            const label = labels[0];
            if (!label.getClientRects().length || (label.control && !e.contains(label.control)) ||
                /skip\s*all|confirm\s+my\s+submission|final\s+submit/i.test(label.innerText)) return false;
            label.click();
            return true;
        }""")
        pause(.08)
        if not clicked or not option_selected(handle):
            raise Paused("the option label did not confirm the selection")
        print(f"ACTION Q{number} selected by label fallback")
    finally:
        handle.dispose()


def submit_question(exam, number, prompt, expected_options, wanted, *, skipped, matching=None):
    """Wait for the exact per-question Submit and recheck selections after the delay."""
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        exam.guard()
        if active_number(exam.frame) != number:
            if skipped:
                return  # Some Adapt versions transition on Skip Question itself.
            raise Paused(f"Q{number} changed before Submit")
        if find_control(exam, number, "submit"):
            break
        pause(.1)
    else:
        raise Paused(f"Submit was unavailable for Q{number}")
    pause(random.uniform(3, 6))
    exam.guard()
    if skipped and active_number(exam.frame) != number:
        return
    block = assert_question(exam, number, prompt)
    options = active_options(exam.frame, block)
    if [option_text(item) for item in options] != expected_options:
        raise Paused(f"Q{number} choices changed before Submit")
    selected = tuple(i for i, item in enumerate(options) if option_selected(item))
    if matching:
        if options or skipped:
            raise Paused(f"Q{number} changed control type before matching Submit")
        matching.verify()
    elif selected != wanted or (not skipped and (not wanted or "matching" in live_flags(block))):
        raise Paused(f"Q{number} selections or format changed before Submit")
    submit = find_control(exam, number, "submit")
    if not submit:
        raise Paused(f"Submit became unavailable for Q{number}")
    click_inside_exam(exam, number, prompt, submit, "submit")


def skip_question(exam, number, prompt, option_texts):
    skip = find_control(exam, number, "skip")
    if not skip:
        raise Paused(f"no safe Skip Question control for Q{number}")
    click_inside_exam(exam, number, prompt, skip, "skip")
    submit_question(exam, number, prompt, option_texts, (), skipped=True)


class RunLog:
    """Write review records immediately so a stopped run remains inspectable."""
    def __init__(self, runtime):
        self.runtime = Path(runtime)
        self.runtime.mkdir(parents=True, exist_ok=True)
        previous = self.runtime / "unmatched.json"
        if previous.exists():
            content = previous.read_bytes()
            if content.strip() not in {b"", b"[]"}:
                history = self.runtime / "review-history"
                history.mkdir(exist_ok=True)
                (history / f"unmatched-{time.time_ns()}.json").write_bytes(content)
        self.unmatched = {}
        self.matched = set()

    def write(self, line):
        print(line, flush=True)
        with (self.runtime / "results.log").open("a", encoding="utf-8") as out:
            out.write(line + "\n")

    def save(self):
        target = self.runtime / "unmatched.json"
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(list(self.unmatched.values()), ensure_ascii=False,
                                  indent=2) + "\n", encoding="utf-8")
        tmp.replace(target)

    def review(self, number, prompt, reasons, **details):
        entry = {"q_index": number, "question": prompt, "reason": ", ".join(reasons), **details}
        self.unmatched[number] = entry
        self.save()
        self.write(f"[Q{number}] MANUAL {entry['reason']}")

    def finish(self):
        self.save()
        self.write(f"processed={len(self.matched) + len(self.unmatched)} matched={len(self.matched)} "
                   f"unmatched={len(self.unmatched)} | iframe-only run")


def run_exam(exam: Exam, bank: AnswerBank, runtime=RUNTIME):
    """Advance once per active block. The Submit Page is always a terminal state."""
    state = stable_question(exam)
    if state is None:
        print("Submit Page is active. No controls were touched.")
        return 0
    journal = RunLog(runtime)
    journal.write(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')} | CCNA Final Exam Solver")
    info = progress(exam.frame)
    if info:
        journal.write(f"EXAM_TOTAL={info[1]}")
    seen = set()
    pending = matching = None
    try:
        while state is not None:
            number, container, prompt = state
            if number in seen:
                raise Paused(f"Q{number} was already processed. Review the remaining items manually.")
            seen.add(number)
            pending = (number, prompt)
            matching = None
            exam.guard(number)
            flags = live_flags(container)
            options = active_options(exam.frame, container)
            texts = [option_text(o) for o in options]
            if not options and ("matching" in flags or "matching" in format_flags(prompt)):
                matching = MatchingSession(lambda: assert_question(exam, number, prompt),
                                           pause, visible_in_component)
                decision = matching.plan(bank, prompt)
            else:
                decision = bank.decide(prompt, texts, flags)
            existing = {i for i, item in enumerate(options) if option_selected(item)}
            if existing.difference(decision.indices):
                journal.review(number, prompt, ["prior_selection", *decision.review],
                               bank_ids=decision.ids, visible_options=texts)
                raise Paused(f"Q{number} has existing choices. They were left untouched.")
            if decision.review:
                details = {"bank_ids": decision.ids, "score": round(decision.score, 2),
                           "visible_options": texts}
                if matching:
                    details["matching_rows"] = matching.initial
                journal.review(number, prompt, decision.review, **details)
                skip_question(exam, number, prompt, texts)
            elif matching:
                matching.apply()
                submit_question(exam, number, prompt, texts, (), skipped=False, matching=matching)
            else:
                for index in decision.indices:
                    if not option_selected(options[index]):
                        click_inside_exam(exam, number, prompt, options[index], "option", texts[index])
                submit_question(exam, number, prompt, texts, decision.indices, skipped=False)
            state = stable_question(exam, after=number)
            if not decision.review:
                journal.matched.add(number)
                kind = f"MATCHING {matching.mode} " if matching else ""
                selected = len(decision.pairs) if matching else len(decision.indices)
                journal.write(f"[Q{number}] {kind}score={decision.score:.1f} selected={selected}")
            pending = None
        journal.write("Submit Page reached. Review all answers and submit manually.")
        return 0
    except (Paused, UnsafeMatch, PlaywrightError, KeyboardInterrupt) as exc:
        if pending and pending[0] not in journal.unmatched:
            reason = "stopped" if isinstance(exc, KeyboardInterrupt) else "unconfirmed"
            details = {}
            if matching:
                details = {"matching_rows": matching.initial, "completed_pairs": len(matching.completed)}
                if isinstance(exc, UnsafeMatch):
                    details["detail"] = str(exc)
            journal.review(*pending, [reason], **details)
        if isinstance(exc, KeyboardInterrupt):
            journal.write("Stopped by user.")
            return 130
        journal.write("PAUSED: " + (str(exc) if isinstance(exc, (Paused, UnsafeMatch))
                                  else "the question or control became unavailable."))
        return 3
    finally:
        journal.finish()


def cli(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="validate and re-match the local bank offline")
    parser.add_argument("--detect-only", action="store_true",
                        help="verify the live exam binding without touching any controls")
    parser.add_argument("--bank", type=Path, default=BANK, help="path to the Final Exam JSON bank")
    parser.add_argument("--cdp-port", type=int, default=CDP_PORT,
                        help="loopback Chrome debugging port (default: 9222)")
    args = parser.parse_args(argv)
    if not 1024 <= args.cdp_port <= 65535:
        parser.error("--cdp-port must be between 1024 and 65535")
    try:
        check_stop()
        bank = AnswerBank(args.bank)
        if args.verify:
            return verify_offline(bank)
        check_stop()
        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.connect_over_cdp(
                    f"http://127.0.0.1:{args.cdp_port}", timeout=4500)
            except PlaywrightError:
                print(f"ERROR: Cannot connect to Chrome on localhost:{args.cdp_port}. Use Open Chrome first.")
                return 2
            exam = find_exam(browser)
            if args.detect_only:
                info = progress(exam.frame)
                position = f" Active Q{info[0]} of {info[1]}." if info else ""
                print(f"DETECTED: SRWE Course Final Exam.{position} No controls were touched.")
                return 0
            return run_exam(exam, bank)
    except KeyboardInterrupt:
        print("Stopped by user.")
        return 130
    except Paused as exc:
        print(f"PAUSED: {exc}")
        return 3
    except PlaywrightError:
        print("ERROR: Could not verify the selected exam iframe. Check the page and try again.")
        return 2
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(cli())
