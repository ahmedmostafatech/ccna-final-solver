"""Network-free Adapt regression tests using a disposable headless Chrome profile."""
import html
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from playwright.sync_api import sync_playwright

import solve_now as runner
from solver import AnswerBank
from adapt_fixtures import MATCH_SCRIPT, matching_block, expected_pairs


LAUNCH = "https://www.netacad.com/courses/launch?course=srwe&view=fixture-73"
RESOURCE = "https://content.netacad.com/authoring-resources/test/index.html"

STYLE = """
body {margin: 4px; font: 14px sans-serif}
nav {height: 30px}
.block {position:absolute; width: 880px; top:40px; left:1050px; transition:left .12s}
.block.current {left:10px}
.component {padding:10px; border:1px solid #999}
.mcq__item {margin-top:6px; width:840px; padding:3px}
label {display:block}
.fallback label {display:inline-block; width:200px}
button {margin:3px}
.submit-page {margin:10px}
"""

SCRIPT = """
window.actions = [];
const blocks = [...document.querySelectorAll('.block')];
const buttons = [...document.querySelectorAll('.block-button')];
const record = text => window.actions.push(text);
const show = index => {
    blocks.forEach((b,i)=>b.classList.toggle('current',i===index));
    buttons.forEach((b,i)=>b.classList.toggle('active-block',i===index));
    document.querySelector('.submit-page').hidden = index !== blocks.length;
};
for (const [i, b] of blocks.entries()) {
    const submit = b.querySelector('button.submit-button');
    const skip = b.querySelector('button.skip');
    b.querySelectorAll('.mcq__item input').forEach((item,j)=>{
        item.onchange = () => {
            record([i+1,'answer',j]);
            submit.disabled = false;
        };
    });
    if (skip) skip.onclick = () => {
        record([i+1,'skip']);
        setTimeout(()=>submit.disabled=false, 200);
    };
    submit.onclick = () => {
        record([i+1,'submit']);
        setTimeout(()=>show(i+1),200);
    };
}
for (const drop of document.querySelectorAll('matching-dropdown-view:not([data-fixture])')) {
    drop.attachShadow({mode:'open'}).innerHTML =
        '<div class="matching__item-title">Example row</div>' +
        '<button class="dropdown__btn js-dropdown-btn" onclick="record(99)">Choose</button>';
}
show(0);
"""


def block(q, *, extra="", fallback=False, can_skip=True):
    # Reverse all choices and add the same kind of invisible character/counter as Adapt.
    prompt = "\u200b" + html.escape(q["prompt"]) + " 3 of 75"
    options = ""
    for value in reversed(q.get("choices", [])):
        kind = "checkbox" if len(q.get("answers", [])) > 1 else "radio"
        options += (f'<div class="mcq__item js-mcq-item"><label class="js-item-label">'
                    f'<input type="{kind}">{html.escape(value)}</label></div>')
    skip = '<button class="skip">Skip Question</button>' if can_skip else ""
    return f"""
    <div class="block">
      <div class="component is-question {'fallback' if fallback else ''}">
        <div class="component__body-inner">{prompt}</div>{extra}{options}
        <button onclick="record(98)">Skip All</button>{skip}
      </div>
      <button class="submit-button" disabled>Submit</button>
    </div>"""


def document(items):
    nav = "".join(f'<button class="block-button">Q{i + 1}</button>' for i in range(len(items)))
    return f"""<!doctype html><title>CCNA 2 SRWE Course Final Exam</title><style>{STYLE}</style>
    <nav>{nav}<button class="block-button">Submit Page</button></nav>
    {''.join(items)}
    <div class="submit-page" hidden>
      <label><input type="checkbox" onchange="record(97)">Yes, confirm my submission</label>
      <button class="submit-button" onclick="record(96)">Submit</button>
    </div>
    <script>{SCRIPT}</script><script>{MATCH_SCRIPT}</script>"""


class BrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(channel="chrome", headless=True)
        cls.bank = AnswerBank()
        cls.q = {q["number"]: q for q in cls.bank.questions}

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.context = self.browser.new_context(service_workers="block")
        self.addCleanup(self.context.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.runtime = Path(self.tmp.name)
        self.page = self.context.new_page()
        self.page.set_default_timeout(2200)
        self.context.route("**/*", self.route)
        fast = patch.object(runner.random, "uniform", return_value=.04)
        fast.start()
        self.addCleanup(fast.stop)

    def route(self, route):
        url = route.request.url
        if url == LAUNCH:
            body = ('<button onclick="window.outside=true">Submit</button>'
                    f'<iframe width="950" height="610" src="{RESOURCE}"></iframe>')
        elif url == RESOURCE:
            body = self.doc
        else:
            route.abort()
            return
        route.fulfill(content_type="text/html; charset=utf-8", body=body)

    def load(self, *items):
        self.doc = document(items)
        self.page.goto(LAUNCH)
        self.exam = runner.find_exam(self.browser)
        self.frame = self.exam.frame
        self.assertEqual(self.exam.initial_view, "fixture-73")

    def run_fixture(self):
        result = runner.run_exam(self.exam, self.bank, self.runtime)
        self.assertFalse(self.page.evaluate("!!window.outside"))
        self.assertFalse(self.frame.locator(".submit-page input").is_checked())
        return result

    def reviews(self):
        return json.loads((self.runtime / "unmatched.json").read_text(encoding="utf-8"))

    def install_secure_toolbar(self, total=None):
        self.frame.evaluate("""total => {
            const strip = document.createElement('div');
            strip.className = 'abs__container';
            document.body.append(strip);
            blocks.forEach((b,i) => {
                b.dataset.socialgoodpulseId = 'fixture-block-' + (i+1);
                buttons[i].dataset.blockId = b.dataset.socialgoodpulseId;
                b.querySelector('button.submit-button').hidden = true;
                const skip = b.querySelector('button.skip');
                if (skip) skip.hidden = true;
                strip.append(b);
            });
            const footer = document.createElement('div');
            footer.className = 'abs__toolbar js-abs-toolbar';
            footer.style = 'position:absolute;left:10px;top:480px';
            footer.innerHTML = '<secure-toolbar-view></secure-toolbar-view>';
            strip.append(footer);
            const toolbar = footer.firstElementChild;
            toolbar.attachShadow({mode:'open'}).innerHTML =
                '<div class="question-label">1 of ' + (total || blocks.length) + ' Questions</div>' +
                '<button class="submit-button" aria-label="submit">Submit</button>';
            toolbar.shadowRoot.querySelector('button').onclick = () => {
                const index = buttons.findIndex(b => b.classList.contains('active-block'));
                blocks[index].querySelector('button.submit-button').click();
                setTimeout(() => {
                    const next = buttons.findIndex(b => b.classList.contains('active-block'));
                    toolbar.shadowRoot.querySelector('.question-label').textContent =
                        (next+1) + ' of ' + (total || blocks.length) + ' Questions';
                }, 200);
            };
        }""", total)

    def test_secure_toolbar_progresses_without_touching_final_submit(self):
        self.load(block(self.q[4]), block(self.q[82]))
        self.install_secure_toolbar()
        self.assertEqual(runner.progress(self.frame), (1, 2))
        self.assertIsNotNone(runner.find_control(self.exam, 1, "submit"))
        self.assertEqual(self.run_fixture(), 0)
        self.assertEqual(sum(a[1] == "submit" for a in self.frame.evaluate("actions")), 2)
        self.assertTrue(runner.final_page(self.frame))

    def test_secure_toolbar_counter_and_lazy_question_mapping(self):
        self.load(block(self.q[4]), block(self.q[82]))
        self.install_secure_toolbar(total=60)
        self.frame.locator('button.block-button').nth(1).evaluate("e=>e.hidden=true")
        self.frame.locator('.question-label').evaluate("e=>e.innerHTML='1 of 60 <span hidden>Questions</span>'")
        self.assertEqual(runner.progress(self.frame), (1, 60))
        self.frame.evaluate("""() => {
            show(1);
            blocks[0].remove();
            document.querySelector('secure-toolbar-view').shadowRoot.querySelector('.question-label').textContent='2 of 60 Questions';
        }""")
        self.frame.wait_for_timeout(300)
        self.assertIn(self.q[82]["prompt"], runner.question_text(self.frame))
        self.assertIsNotNone(runner.find_control(self.exam, 2, "submit"))
        self.assertEqual(runner.progress(self.frame), (2, 60))
        self.frame.locator('.question-label').evaluate("e=>e.textContent='3 of 60 Questions'")
        with self.assertRaises(runner.Paused):
            runner.progress(self.frame)
        self.assertEqual(self.frame.evaluate("actions"), [])

    def test_secure_toolbar_rejects_unbound_and_final_controls(self):
        self.load(block(self.q[4]))
        self.install_secure_toolbar(total=60)
        toolbar = self.frame.locator('secure-toolbar-view')
        toolbar.evaluate("e=>{const other=document.createElement('div');other.className='abs__container';document.body.append(other);other.append(e.parentElement)}")
        self.assertIsNone(runner.find_control(self.exam, 1, "submit"))
        toolbar.evaluate("e=>document.querySelector('.abs__container').append(e.parentElement)")
        self.assertIsNotNone(runner.find_control(self.exam, 1, "submit"))
        toolbar.locator('button').evaluate("e=>{const wrap=document.createElement('div');wrap.className='confirmation';e.replaceWith(wrap);wrap.append(e)}")
        self.assertIsNone(runner.find_control(self.exam, 1, "submit"))
        self.frame.locator(runner.ACTIVE).evaluate("e=>e.dataset.blockId='wrong-block'")
        self.assertIsNone(runner.active_question_container(self.frame))
        self.assertEqual(self.frame.evaluate("actions"), [])

    def test_secure_toolbar_skip_label_and_final_confirmation(self):
        self.load(block(self.q[4]))
        self.install_secure_toolbar(total=60)
        self.frame.locator('secure-toolbar-view').evaluate("""e => {
            const skip = document.createElement('div');
            skip.className = 'abs__skip-button js-abs-toolbar-bottom';
            skip.innerHTML = '<input type="checkbox" id="skip-question"><label for="skip-question">Skip Question</label>';
            e.shadowRoot.append(skip);
        }""")
        self.assertIsNotNone(runner.find_control(self.exam, 1, "skip"))
        self.frame.locator('.submit-page').evaluate("e=>e.hidden=false")
        self.assertTrue(runner.final_page(self.frame))
        self.assertIsNone(runner.find_control(self.exam, 1, "submit"))
        with self.assertRaises(runner.Paused):
            self.exam.guard(1)
        self.assertFalse(self.frame.locator('.submit-page input').is_checked())
        self.assertEqual(self.frame.evaluate("actions"), [])

    def test_offscreen_final_confirmation_does_not_block_review(self):
        self.load(block(self.q[4]))
        self.install_secure_toolbar()
        self.frame.locator('.submit-page').evaluate("e=>{e.hidden=false;e.style='position:absolute;left:5000px;top:60px'}")
        self.assertFalse(runner.final_page(self.frame))
        self.assertIsNotNone(runner.find_control(self.exam, 1, "submit"))
        self.exam.guard(1)
        self.frame.locator('.submit-page').evaluate("e=>e.style.left='10px'")
        self.assertTrue(runner.final_page(self.frame))
        self.assertIsNone(runner.find_control(self.exam, 1, "submit"))
        self.assertFalse(self.frame.locator('.submit-page input').is_checked())
        self.assertEqual(self.frame.evaluate('actions'), [])

    def test_secure_dropdown_accessibility_text_is_not_an_answer(self):
        self.load(matching_block(self.q[10], dynamic=False))
        for host in self.frame.locator('matching-dropdown-view').all():
            host.evaluate("""e => {
                const root=e.shadowRoot;
                const css=document.createElement('style');
                css.textContent='.sr-only{position:absolute;left:-10000px}';
                root.append(css);
                for (const [i, item] of [...root.querySelectorAll('[role=option]')].entries()) {
                    const label=item.textContent;
                    item.innerHTML='<div class="dropdown__item-inner"></div>';
                    item.firstChild.textContent=label;
                    const counter=document.createElement('span');
                    counter.className='sr-only';
                    counter.textContent=', '+(i+1)+' of 2, not selected';
                    item.firstChild.append(counter);
                }
            }""")
        self.assertEqual(self.run_fixture(), 0)
        self.assertEqual(len([a for a in self.frame.evaluate('actions') if a[1]=='match']), 6)
        self.assertEqual(self.reviews(), [])

    def test_new_run_preserves_previous_unanswered_question_details(self):
        self.load(block({"prompt": "An unfamiliar question to review manually"}))
        self.assertEqual(self.run_fixture(), 0)
        previous = self.reviews()
        self.assertEqual(len(previous), 1)
        self.load(block(self.q[4]))
        self.assertEqual(self.run_fixture(), 0)
        self.assertEqual(self.reviews(), [])
        history = list((self.runtime / 'review-history').glob('*.json'))
        self.assertEqual(len(history), 1)
        self.assertEqual(json.loads(history[0].read_text(encoding='utf-8')), previous)

    def test_complete_run_and_never_touch_final_controls(self):
        first = self.q[4]
        multi = self.q[82]
        self.load(block(first, fallback=True), block(self.q[1], extra='<canvas height="40"></canvas>'),
                  block(self.q[10], extra='<matching-dropdown-view class="matching__item_main"></matching-dropdown-view>'),
                  block({"prompt": "Open the PT Activity. Follow the instructions."}),
                  block(multi), block(self.q[162], extra='<div role="img">diagram</div>'))
        self.assertEqual(runner.progress(self.frame), (1, 6))
        self.assertEqual(self.run_fixture(), 0)
        matches = lambda q: sorted(list(reversed(q["choices"])).index(a) for a in q["answers"])
        actions = self.frame.evaluate("actions")
        self.assertEqual(actions, [
            [1, "answer", matches(first)[0]], [1, "submit"],
            [2, "answer", matches(self.q[1])[0]], [2, "submit"], [3, "skip"], [3, "submit"],
            [4, "skip"], [4, "submit"],
            *[[5, "answer", j] for j in matches(multi)], [5, "submit"],
            [6, "answer", matches(self.q[162])[0]], [6, "submit"]])
        rows = self.reviews()
        self.assertEqual([r["q_index"] for r in rows], [3, 4])
        self.assertIn("matching", rows[0]["reason"])
        self.assertEqual(rows[0]["matching_rows"], [{"description": "Example row", "current": "Choose"}])
        self.assertEqual(rows[1]["reason"], "pt_activity")
        self.assertTrue(runner.final_page(self.frame))
        self.assertEqual(self.run_fixture(), 0)
        self.assertEqual(self.reviews(), rows)
        self.assertEqual(self.frame.evaluate("actions"), actions)

    def test_skip_all_only_stops_without_click(self):
        self.load(block(self.q[10], can_skip=False), block(self.q[1]))
        self.assertEqual(self.run_fixture(), 3)
        self.assertEqual(self.frame.evaluate("actions"), [])
        self.assertEqual(len(self.reviews()), 1)

    def test_only_the_active_onscreen_question(self):
        self.load(block(self.q[4]), block(self.q[82]))
        self.frame.evaluate("show(1)")
        self.frame.wait_for_timeout(300)
        self.assertIn(self.q[82]["prompt"], runner.question_text(self.frame))
        self.frame.evaluate("document.querySelector('.current').style.left='1600px'")
        self.frame.wait_for_timeout(300)
        self.assertIsNone(runner.active_question_container(self.frame))
        self.assertEqual(runner.question_text(self.frame), "")
        self.assertEqual(runner.active_options(self.frame), [])
        self.frame.evaluate("buttons[0].classList.add('active-block')")
        self.assertIsNone(runner.active_number(self.frame))

    def test_wrong_or_ambiguous_context_is_rejected(self):
        self.load(block(self.q[4]))
        self.assertFalse(runner.resource_iframe(self.page, self.page.main_frame))
        self.frame.evaluate("document.title='SRWE Checkpoint Exam'")
        with self.assertRaises(runner.Paused):
            runner.find_exam(self.browser)
        self.frame.evaluate("document.title='CCNA 3 Final Exam'")
        with self.assertRaises(runner.Paused):
            self.exam.guard()
        self.frame.evaluate("document.title='SRWE Course Final Exam'")
        page2 = self.context.new_page()
        page2.goto(LAUNCH)
        with self.assertRaises(runner.Paused):
            runner.find_exam(self.browser)
        page2.close()
        self.page.evaluate("history.pushState(null,'','?view=different')")
        with self.assertRaises(runner.Paused):
            self.exam.guard(1)
        self.assertEqual(self.frame.evaluate("actions"), [])

    def test_secure_assessment_uses_launch_tab_course_title(self):
        self.load(block(self.q[4]))
        self.page.evaluate("document.title='CCNA: Switching, Routing, and Wireless Essentials - Course Final Exam'")
        self.frame.evaluate("document.title='Common Secure Assessment | Course Final Exam'")
        exam = runner.find_exam(self.browser)
        self.assertEqual(exam.page, self.page)
        self.assertEqual(exam.frame, self.frame)
        self.assertEqual(exam.initial_url, LAUNCH)
        self.assertEqual(exam.initial_frame_url, RESOURCE)
        self.assertEqual(exam.initial_view, "fixture-73")
        exam.guard(1)
        self.assertEqual(self.frame.evaluate("actions"), [])

        # The visible assessment heading also works when the iframe title is generic.
        self.frame.evaluate("""() => {
            document.title = 'Common Secure Assessment';
            document.body.insertAdjacentHTML('afterbegin', '<p class="top-text">Course Final Exam</p>');
        }""")
        runner.find_exam(self.browser).guard(1)

        # A final-exam tab title alone cannot qualify unrelated iframe content.
        self.frame.locator(".top-text").evaluate("e => e.remove()")
        with self.assertRaises(runner.Paused):
            runner.find_exam(self.browser)
        self.assertEqual(self.frame.evaluate("actions"), [])

    def test_secure_assessment_retains_course_and_exact_url_guards(self):
        self.load(block(self.q[4]))
        self.frame.evaluate("document.title='Common Secure Assessment | Course Final Exam'")
        self.page.evaluate("document.title='CCNA: Introduction to Networks - Course Final Exam'")
        with self.assertRaises(runner.Paused):
            runner.find_exam(self.browser)
        self.page.evaluate("document.title='CCNA: Switching, Routing, and Wireless Essentials - Course Final Exam'")
        exam = runner.find_exam(self.browser)
        self.frame.evaluate("document.title='Common Secure Assessment | Practice Final Exam'")
        with self.assertRaises(runner.Paused):
            exam.guard()
        self.frame.evaluate("document.title='Common Secure Assessment | Course Final Exam'")
        self.page.evaluate("url => history.pushState(null,'',url)", LAUNCH + "&tab=other")
        self.assertEqual(runner.view_id(self.page.url), exam.initial_view)
        with self.assertRaises(runner.Paused):
            exam.guard()
        self.page.evaluate("url => history.pushState(null,'',url)", LAUNCH)
        self.frame.evaluate("history.pushState(null,'','?changed=1')")
        self.assertTrue(runner.resource_iframe(self.page, self.frame))
        with self.assertRaises(runner.Paused):
            exam.guard()
        self.assertEqual(self.frame.evaluate("actions"), [])

    def test_guard_during_submit_delay(self):
        self.load(block(self.q[4]))
        def change_page(*_):
            self.frame.evaluate("show(1)")
            return .02
        with patch.object(runner.random, "uniform", side_effect=change_page):
            self.assertEqual(self.run_fixture(), 3)
        self.assertEqual(len(self.frame.evaluate("actions")), 1)
        self.assertEqual(self.reviews()[0]["reason"], "unconfirmed")

    def test_cooperative_stop_in_submit_delay(self):
        self.load(block(self.q[4]))
        stop = self.runtime / "stop.json"
        def stop_now(*_):
            stop.touch()
            return .05
        with patch.object(runner, "STOP_FILE", str(stop)), patch.object(
                runner.random, "uniform", side_effect=stop_now):
            self.assertEqual(self.run_fixture(), 130)
        self.assertEqual(len(self.frame.evaluate("actions")), 1)
        self.assertEqual(self.reviews()[0]["reason"], "stopped")


    def test_prior_choice_is_not_cleared_or_submitted(self):
        self.load(block(self.q[4]))
        self.frame.evaluate("document.querySelector('.mcq__item input').checked=true")
        self.assertEqual(self.run_fixture(), 3)
        self.assertEqual(self.frame.evaluate("actions"), [])
        self.assertTrue(self.frame.locator(".mcq__item input").first.is_checked())
        self.assertIn("prior_selection", self.reviews()[0]["reason"])

    def test_missing_answer_cannot_partially_select(self):
        q = self.q[82].copy()
        q["choices"] = list(q["choices"])
        q["choices"][q["choices"].index(q["answers"][0])] = "Unavailable choice"
        self.load(block(q))
        self.assertEqual(self.run_fixture(), 0)
        self.assertEqual(self.frame.evaluate("actions"), [[1, "skip"], [1, "submit"]])
        self.assertIn("ambiguous_or_missing_options", self.reviews()[0]["reason"])

    def test_duplicate_footer_pauses(self):
        self.load(block(self.q[1]))
        self.frame.evaluate("""() => {
            const copy = document.createElement('button');
            copy.className = 'submit-button';
            copy.textContent = 'Submit';
            copy.onclick = () => record(91);
            blocks[0].append(copy);
            blocks[0].querySelector('.submit-button').disabled = false;
        }""")
        with self.assertRaises(runner.Paused):
            runner.find_control(self.exam, 1, "submit")
        self.assertEqual(self.frame.evaluate("actions"), [])

    def test_final_submit_decoy_is_never_eligible(self):
        self.load(block(self.q[1]))
        self.frame.evaluate("""() => {
            const confirm = document.querySelector('.submit-page');
            confirm.hidden = false;
            confirm.style = 'position:absolute;left:10px;top:190px';
            const footer = document.createElement('div');
            footer.innerHTML = '<label><input type="checkbox">Yes, confirm my submission</label>' +
                '<button class="submit-button">Submit</button>';
            footer.style = 'position:absolute;left:10px;top:190px';
            document.body.append(footer);
        }""")
        self.assertIsNone(runner.find_control(self.exam, 1, "submit"))
        self.assertEqual(self.frame.evaluate("actions"), [])

    def test_skip_that_directly_advances_does_not_submit_the_next_block(self):
        self.load(block(self.q[10]), block(self.q[13], can_skip=False))
        self.frame.evaluate("""() => {
            blocks[0].querySelector('.skip').onclick = () => {
                record([1,'skip']);
                show(1);
            };
            blocks[1].querySelector('.submit-button').disabled = false;
        }""")
        self.assertEqual(self.run_fixture(), 3)
        self.assertEqual(self.frame.evaluate("actions"), [[1, "skip"]])
        self.assertEqual([q["q_index"] for q in self.reviews()], [1, 2])

    def test_changed_frame_path_and_query_only_marker_rejected(self):
        self.load(block(self.q[1]))
        self.frame.evaluate("history.pushState(null,'','/other/?name=authoring-resources')")
        self.assertFalse(runner.resource_iframe(self.page, self.frame))
        with self.assertRaises(runner.Paused):
            self.exam.guard()
        self.assertEqual(self.frame.evaluate("actions"), [])


    def test_invisible_iframe_is_not_a_candidate(self):
        self.load(block(self.q[4]))
        self.page.locator("iframe").evaluate("el => el.style.display='none'")
        with self.assertRaises(runner.Paused):
            runner.find_exam(self.browser)
        self.assertEqual(self.frame.evaluate("actions"), [])

    def test_label_redirecting_to_confirmation_is_refused(self):
        self.load(block(self.q[4]))
        self.frame.evaluate("""() => {
            document.querySelector('.submit-page input').id = 'confirmation';
            for (const label of document.querySelectorAll('.mcq__item label')) {
                label.htmlFor = 'confirmation';
            }
        }""")
        self.assertEqual(self.run_fixture(), 3)
        self.assertEqual(self.frame.evaluate("actions"), [])

    def test_all_matching_maps_and_variants_in_shadow_dropdowns(self):
        cases = [(q, variant) for q in self.q.values() if q["type"] == "matching"
                 for variant in [None, *range(len(q["matching_variants"]))]]
        self.load(*(matching_block(q, variant=variant, distractor=True) for q, variant in cases))
        self.assertEqual(self.run_fixture(), 0)
        actions = self.frame.evaluate("actions")
        for number, (q, variant) in enumerate(cases, 1):
            expected = sorted(expected_pairs(q, variant=variant))
            actual = sorted((event[2], event[3]) for event in actions
                            if event[:2] == [number, "match"])
            self.assertEqual(actual, expected, (q["id"], variant))
        self.assertEqual(self.reviews(), [])
        self.assertEqual(sum(event[1] == "submit" for event in actions), len(cases))

    def test_native_dropdowns_and_reversed_rows(self):
        cases = [q for q in self.q.values() if q["type"] == "matching"
                 and len(set(q["matching_map"].values())) == len(q["matching_map"])]
        self.load(*(matching_block(q, mode="native", reverse=True, distractor=True) for q in cases))
        self.assertEqual(self.run_fixture(), 0)
        actions = self.frame.evaluate("actions")
        for number, q in enumerate(cases, 1):
            actual = sorted((event[2], event[3]) for event in actions if event[:2] == [number, "match"])
            self.assertEqual(actual, sorted(expected_pairs(q, reverse=True)))
        self.assertEqual(self.reviews(), [])

    def test_pair_buttons_and_drag_targets(self):
        cases = [(self.q[13], "buttons", False, False),
                 (self.q[16], "buttons", True, False),
                 (self.q[10], "buttons", False, False),
                 (self.q[108], "drag", False, False),
                 (self.q[97], "drag", True, False),
                 (self.q[10], "drag", False, False),
                 (self.q[10], "drag", False, True)]
        self.load(*(matching_block(q, mode=mode, reverse=reverse, reusable=reusable)
                    for q, mode, reverse, reusable in cases))
        self.assertEqual(self.run_fixture(), 0)
        actions = self.frame.evaluate("actions")
        for number, (q, _, reverse, _) in enumerate(cases, 1):
            actual = sorted((event[2], event[3]) for event in actions if event[:2] == [number, "match"])
            self.assertEqual(actual, sorted(expected_pairs(q, reverse=reverse)), number)
        self.assertEqual(self.reviews(), [])

    def test_secure_matching_letter_badges_resume_and_verify(self):
        self.load(matching_block(self.q[108], mode="buttons"))
        self.frame.evaluate("""() => {
            const component = document.querySelector('.component.is-question');
            const categories = [...component.querySelectorAll('.objectMatching-category-item')];
            const options = [...component.querySelectorAll('.objectMatching-option-item')];
            let pending;
            for (const [i, node] of categories.entries()) {
                const text = node.textContent;
                node.innerHTML = '<span class="category-item-text"></span><span class="category-item-number"></span>';
                node.firstChild.textContent = text;
                node.lastChild.textContent = String.fromCharCode(65+i);
                node.onclick = () => pending=node;
            }
            for (const node of options) {
                const text = node.textContent;
                node.innerHTML = '<span class="category-item-number"></span><span class="category-item-text"></span>';
                node.lastChild.textContent = text;
                node.onclick = () => {
                    if (!pending) return;
                    node.firstChild.textContent = pending.lastChild.textContent;
                    actions.push([1,'match',pending.firstChild.textContent,node.lastChild.textContent]);
                    document.querySelector('button.submit-button').disabled=false;
                    pending=null;
                };
            }
        }""")
        session = runner.MatchingSession(lambda: runner.assert_question(self.exam, 1, runner.question_text(self.frame)),
                                         runner.pause, runner.visible_in_component)
        decision = session.plan(self.bank, runner.question_text(self.frame))
        self.assertFalse(decision.review)
        i, j = decision.pairs[0]
        session.left[i].click()
        session.right[j].click()
        self.assertEqual(self.run_fixture(), 0)
        events = [a for a in self.frame.evaluate('actions') if a[1] == 'match']
        self.assertEqual(len(events), len(decision.pairs))
        self.assertEqual(len({(a[2],a[3]) for a in events}), len(decision.pairs))

    def test_matching_conflicting_prior_selection_pauses_before_any_assignment(self):
        self.load(matching_block(self.q[13], mode="native"))
        self.frame.locator("select").last.select_option(label="up/up")
        self.frame.evaluate("actions.length = 0")
        self.assertEqual(self.run_fixture(), 3)
        self.assertEqual(self.frame.evaluate("actions"), [])
        self.assertIn("conflicts", self.reviews()[0]["detail"])

    def test_incomplete_matching_pools_skip_without_partial_assignment(self):
        self.load(matching_block(self.q[13], mode="native"))
        self.frame.locator("select").first.evaluate(
            "e => [...e.options].find(o => o.label === 'up/up').remove()")
        self.assertEqual(self.run_fixture(), 0)
        self.assertEqual(self.frame.evaluate("actions"), [[1, "skip"], [1, "submit"]])
        self.assertIn("unresolved_matching_rows", self.reviews()[0]["reason"])

    def test_unknown_matching_rows_do_not_open_dropdowns(self):
        self.load(matching_block(self.q[13]))
        for host in self.frame.locator("matching-dropdown-view").all():
            host.locator(".matching__item-title").evaluate("e => e.textContent = 'Unrecognised row'")
            host.locator("button").first.evaluate("e => e.onclick = () => record(92)")
        self.assertEqual(self.run_fixture(), 0)
        self.assertEqual(self.frame.evaluate("actions"), [[1, "skip"], [1, "submit"]])

    def test_matching_stop_and_view_change_interrupt_further_assignments(self):
        for change in ("stop", "view"):
            with self.subTest(change=change):
                self.load(matching_block(self.q[13]))
                stop = self.runtime / "stop-matching.json"
                original_pause = runner.pause
                changed = False
                def change_after_first(seconds):
                    nonlocal changed
                    if not changed and self.frame.evaluate("actions.some(a => a[1] === 'match')"):
                        changed = True
                        if change == "stop":
                            stop.touch()
                        else:
                            self.page.evaluate("history.pushState(null,'','?view=changed-during-matching')")
                    original_pause(seconds)
                with patch.object(runner, "STOP_FILE", str(stop)), patch.object(
                        runner, "pause", side_effect=change_after_first):
                    self.assertEqual(self.run_fixture(), 130 if change == "stop" else 3)
                actions = self.frame.evaluate("actions")
                self.assertEqual(sum(e[1] == "match" for e in actions), 1)
                self.assertFalse(any(e[1] == "submit" for e in actions))
                self.assertEqual(self.reviews()[0]["reason"], "stopped" if change == "stop" else "unconfirmed")
                stop.unlink(missing_ok=True)

    def test_matching_is_reverified_before_submit(self):
        self.load(matching_block(self.q[13], mode="native"))
        def alter_selection(*_):
            self.frame.locator("select").first.evaluate("e => e.selectedIndex = 0")
            return .01
        with patch.object(runner.random, "uniform", side_effect=alter_selection):
            self.assertEqual(self.run_fixture(), 3)
        self.assertFalse(any(e[1] == "submit" for e in self.frame.evaluate("actions")))
        self.assertIn("changed before Submit", self.reviews()[0]["detail"])
