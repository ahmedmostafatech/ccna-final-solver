"""Adapt matching controls scoped to one guarded, active question component.

A session inventories labels before making any selection, plans the whole answer
with the same matcher as --verify, then checks the resulting UI before Submit.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import time
from typing import Callable

from playwright.sync_api import Locator

from solver import AnswerBank, Decision, clean_text, normalise, row_key

DROPDOWN = "matching-dropdown-view"
CATEGORY = ".objectMatching-category-item, .object-matching__category-item"
OPTION = ".objectMatching-option-item, .object-matching__option-item"
DRAG = ('.dragndrop__draggable, .dragndrop__item[draggable], .dragdrop__item, '
        '.draggable, [data-drag-item], [draggable=true]:not(img):not(a)')
DROP = ('.dragndrop__dropzone, .dragndrop__drop-zone, .dragdrop__target, .droppable, '
        '.drop-zone, .dropzone, .drop-target, [data-drop-target], [data-dropzone]')
TRIGGER = "button.dropdown__btn, button.js-dropdown-btn, button[role=combobox]"
MENU_ITEM = '[role=option], .dropdown__item.js-dropdown-item'
TITLE = ".matching__item-title, .matching__item-title-inner, .matching__title, legend, label"
CONTROLS = f"{DROPDOWN}, .matching__item select, {CATEGORY}, {OPTION}, {DROP}"


class UnsafeMatch(RuntimeError):
    """A control changed, a prior selection conflicts or a pair was not confirmed."""


# Revalidate the exact node after every scroll, including open shadow roots.
_SAFE = r"""(el, {root, selector, enabled}) => {
    const up = n => n.parentElement || n.getRootNode().host;
    const forbidden = /skip\s*(all|question)|confirm\s+my\s+submission|\bsubmit\b/i;
    if (!el.isConnected || !root.isConnected || !el.matches(selector) ||
        el.ownerDocument !== root.ownerDocument || !el.getClientRects().length) return false;
    if (enabled && el.matches(':disabled,.is-disabled,[aria-disabled=true]')) return false;
    for (let n=el; n; n=up(n)) {
        if (n===root) return true;
        if (n.matches('.component.is-question, .submit-page, .submitPage, .submit-button, ' +
                      '.skip-all, .confirmation, [data-action="skip-all"], [role=dialog], ' +
                      '[aria-hidden=true], [inert], [hidden], a, [type=submit]')) return false;
        if (n.matches('label') && n.control && !n.contains(n.control)) return false;
        if (n.matches('button,[role=button],label') || n===el) {
            const txt = (n.innerText || '') + ' ' + (n.getAttribute('aria-label') || '');
            if (forbidden.test(txt)) return false;
            if (n.matches('button') && n.form && n.type==='submit') return false;
        }
        const css = getComputedStyle(n);
        if (css.display==='none' || css.visibility==='hidden' || Number(css.opacity)===0) return false;
    }
    return false;
}"""

_LABEL = r"""(e, zone) => {
    const plain = s => (s || '').replace(/\s+/g,' ').trim();
    const text = node => {
        const copy = node.cloneNode(true);
        copy.querySelectorAll('.sr-only, .screenReader-position-text, [aria-hidden=true], style, script')
            .forEach(n => n.remove());
        return plain(copy.textContent);
    };
    const up = n => n.parentElement || n.getRootNode().host;
    const usable = value => value && !/^(?:target|drop here|drop zone|empty|drag here)(?:\s*\d+)?$/i.test(value);
    const named = node => {
        for (const key of ['data-label','data-title','aria-label']) {
            const label = plain(node.getAttribute(key));
            if (usable(label)) return label;
        }
        const id = node.getAttribute('aria-labelledby');
        if (id) {
            const label = plain(node.getRootNode().getElementById(id)?.innerText);
            if (usable(label)) return label;
        }
        return '';
    };
    if (zone) {
        const direct = named(e);
        if (direct) return direct;
        let node = e;
        for (let i = 0; i < 4 && node && !node.matches('.component.is-question'); i++, node = up(node)) {
            const title = node.querySelector(':scope > legend, :scope > .dragndrop__zone-title, ' +
                ':scope > .drop-title, :scope > .drop-label, :scope > .dragndrop__item-title, ' +
                ':scope > [data-group-label], :scope > h3, :scope > h4');
            const label = plain(title?.innerText) || named(node);
            if (usable(label)) return label;
        }
    }
    const part = e.querySelector('.objectMatching-item-text, .objectMatching-item-title, ' +
        '.objectMatching-category-text, .objectMatching-option-text, .category-item-text, ' +
        '.dropdown__item-inner, .js-dropdown-inner, [data-item-text]');
    if (part) return text(part);
    const value = text(e);
    return usable(value) ? value : named(e);
}"""

_PAIRED = r"""e => {
    const classes = /(^|\s)(?:is-)?(matched|connected|paired|complete|completed|assigned|linked|dropped)(\s|$)/;
    return classes.test(e.className) || e.matches(':disabled,[aria-disabled=true],[aria-checked=true]') ||
        (e.matches('.objectMatching-option-item') &&
         !!e.querySelector('.category-item-number')?.textContent.trim()) ||
        ['data-pair','data-match','data-matched','data-connected','data-assigned'].some(
            k=>e.hasAttribute(k) && !['false',''].includes(e.getAttribute(k)));
}"""


def _placeholder(text: str) -> bool:
    value = normalise(text)
    return not value or bool(re.fullmatch(
        r"(?:please )?(?:choose|select|pick)(?: (?:an? |the )?(?:option|answer|item|match|value|one))?"
        r"(?: from (?:the )?(?:list|dropdown))?", value))


@dataclass
class Menu:
    container: Locator
    control: Locator
    title: str
    current: str
    options: list[str]
    native: bool


class MatchingSession:
    def __init__(self, guard: Callable[[], Locator], pause: Callable[[float], None],
                 visible: Callable[[Locator], bool]):
        self.guard = guard
        self.pause = pause
        self.visible = visible
        self.mode = ""
        self.menus: list[Menu] = []
        self.left: list[Locator] = []
        self.right: list[Locator] = []
        self.labels: list[str] = []
        self.pools: list[list[str]] = []
        self.pairs: tuple[tuple[int, int], ...] = ()
        self.completed = []
        self.initial = []
        self.dirty = False

    def _visible(self, container, selector):
        return [node for node in container.locator(selector).all() if self.visible(node)]

    def _check(self, node, selector, *, enabled=True):
        block = self.guard()
        root = block.element_handle()
        try:
            if not node.evaluate(_SAFE, {"root": root, "selector": selector, "enabled": enabled}):
                raise UnsafeMatch("matching control is disabled, outside the question or unsafe")
        finally:
            root.dispose()

    def _click(self, node, selector, expected=None):
        handle = node.element_handle()
        try:
            self._check(handle, selector)
            handle.scroll_into_view_if_needed(timeout=1600)
            self._check(handle, selector)
            if expected is not None and row_key(handle.evaluate(_LABEL, False)) != row_key(expected):
                raise UnsafeMatch("matching label changed before click")
            handle.click(timeout=5000, no_wait_after=True)
        finally:
            handle.dispose()
        self.pause(.06)

    def _until(self, condition, message, seconds=1.5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.guard()
            if condition():
                return
            self.pause(.08)
        raise UnsafeMatch(message)

    def _title(self, row, control):
        titles = self._visible(row, TITLE)
        if titles:
            return clean_text(titles[0].inner_text())
        return clean_text(control.get_attribute("aria-label") or row.get_attribute("data-label"))

    @staticmethod
    def _current(control, native):
        if native:
            return clean_text(control.evaluate("e => e.selectedOptions[0]?.label || ''"))
        return clean_text(control.evaluate(_LABEL, False))

    @staticmethod
    def _options(row):
        # textContent includes accessibility counters even while a menu is closed.
        return [clean_text(item.evaluate(_LABEL, False)) for item in row.locator(MENU_ITEM).all()]

    def _menu(self, row, control, native, title):
        current = self._current(control, native)
        if native:
            options = control.evaluate("e => Array.from(e.options, o => o.disabled || o.hidden ? '' : o.label)")
        else:
            # Some Adapt menus create their list only on open. Inventory the
            # scoped options and close again before selecting any row.
            options = self._options(row)
            if not options:
                self._click(control, TRIGGER)
                self._until(lambda: self._visible(row, MENU_ITEM), "matching dropdown did not open")
                options = self._options(row)
                self._click(control, TRIGGER)
                self._until(lambda: not self._visible(row, MENU_ITEM), "matching dropdown stayed open")
        return Menu(row, control, title, current, [clean_text(v) for v in options], native)

    def _read_menus(self, container, bank, prompt):
        rows = self._visible(container, DROPDOWN)
        if not rows:
            rows = self._visible(container, ".matching__item, .matching__item_main")
        pending = []
        for row in rows:
            native = self._visible(row, "select")
            controls = native or self._visible(row, TRIGGER)
            if len(controls) != 1:
                return False
            title = self._title(row, controls[0])
            if not title:
                return False
            self.labels.append(title)
            pending.append((row, controls[0], bool(native), title))
        if not pending:
            return False
        self.mode = "dropdown"
        self.initial = [{"description": title, "current": self._current(control, native)}
                        for _, control, native, title in pending]
        # Unknown rows should never cause the solver to open a menu.
        if not bank.recognises_rows(prompt, self.labels):
            return True
        for row, control, native, title in pending:
            self.guard()
            menu = self._menu(row, control, native, title)
            self.menus.append(menu)
            self.pools.append(menu.options)
        return True

    def plan(self, bank: AnswerBank, prompt: str) -> Decision:
        container = self.guard()
        if self._read_menus(container, bank, prompt):
            result = bank.decide_matching(prompt, self.labels, self.pools)
        else:
            self.mode = "buttons"
            self.left = self._visible(container, CATEGORY)
            self.right = self._visible(container, OPTION)
            if not self.left and not self.right:
                self.mode = "drag"
                self.left = self._visible(container, DRAG)
                self.right = self._visible(container, DROP)
            self.labels = [clean_text(node.evaluate(_LABEL, False)) for node in self.left]
            targets = [clean_text(node.evaluate(_LABEL, self.mode == "drag")) for node in self.right]
            self.pools = [targets]
            self.initial = ([{"category": label} for label in self.labels] +
                            [{"option": label} for label in targets])
            if self.mode == "drag" and len(self.left) != len(set(map(row_key, self.labels))):
                return Decision((), 0, ("ambiguous_draggable_items",))
            reusable = self.mode == "drag" and any(
                target.get_attribute("data-multiple") == "true" for target in self.right)
            result = bank.decide_matching(prompt, self.labels, self.pools,
                                          shared=True, reusable=reusable)
        self.pairs = result.pairs
        return result

    def _choose(self, i, j):
        menu = self.menus[i]
        selected = menu.options[j]
        if self._title(menu.container, menu.control) != menu.title:
            raise UnsafeMatch("matching row changed before selection")
        current = self._current(menu.control, menu.native)
        if row_key(current) == row_key(selected):
            return
        if current != menu.current or not _placeholder(current):
            raise UnsafeMatch("matching row already has a different answer")
        self.dirty = True
        if menu.native:
            self._check(menu.control, "select")
            label = menu.control.evaluate("(e, i) => e.options[i]?.label || ''", j)
            if row_key(label) != row_key(selected):
                raise UnsafeMatch("native options changed")
            menu.control.select_option(index=j, timeout=1600)
        else:
            self._click(menu.control, TRIGGER)
            self._until(lambda: self._visible(menu.container, MENU_ITEM), "matching options unavailable")
            choices = [item for item in self._visible(menu.container, MENU_ITEM)
                       if row_key(item.evaluate(_LABEL, False)) == row_key(selected)]
            if len(choices) != 1:
                raise UnsafeMatch("matching option unavailable or duplicated")
            self._click(choices[0], MENU_ITEM, selected)
        self._until(lambda: self._menu_matches(i, j), "dropdown selection was not confirmed")

    def _menu_matches(self, i, j):
        menu = self.menus[i]
        return (self._title(menu.container, menu.control) == menu.title and
                row_key(self._current(menu.control, menu.native)) == row_key(menu.options[j]))

    def _connect(self, i, j):
        left, right = self.left[i], self.right[j]
        if self._connected(i, j):
            return
        self.dirty = True
        self._click(left, CATEGORY, self.labels[i])
        self._click(right, OPTION, self.pools[0][j])
        self._until(lambda: self._connected(i, j), "pair controls did not confirm the connection")

    def _connected(self, i, j):
        left, right = self.left[i], self.right[j]
        if (row_key(left.evaluate(_LABEL, False)) != row_key(self.labels[i]) or
                row_key(right.evaluate(_LABEL, False)) != row_key(self.pools[0][j])):
            return False
        # When the UI exposes a shared pairing ID it must agree on both ends.
        pair_a = left.get_attribute("data-pair")
        pair_b = right.get_attribute("data-pair")
        if pair_a and pair_b and pair_a != pair_b:
            return False
        # Secure objectMatching draws a line and copies the category's visible
        # letter badge to the option instead of adding paired classes/IDs.
        left_badge = left.locator('.category-item-number')
        right_badge = right.locator('.category-item-number')
        if left_badge.count() == 1 and right_badge.count() == 1:
            badge = clean_text(left_badge.inner_text())
            if not badge or clean_text(right_badge.inner_text()) != badge:
                return False
            return sum(clean_text(node.locator('.category-item-number').inner_text()) == badge
                       for node in self.right if node.locator('.category-item-number').count() == 1) == 1
        return left.evaluate(_PAIRED) and right.evaluate(_PAIRED)

    def _dropped(self, i, j):
        target = self.right[j]
        if row_key(target.evaluate(_LABEL, True)) != row_key(self.pools[0][j]):
            return False
        expected = row_key(self.labels[i])
        values = [target.get_attribute("data-assigned") or "", target.inner_text()]
        values.extend(child.inner_text() for child in self._visible(target, DRAG))
        return any(row_key(value) == expected for value in values)

    def _drag(self, i, j):
        container = self.guard()
        sources = [node for node in self._visible(container, DRAG)
                   if row_key(node.evaluate(_LABEL, False)) == row_key(self.labels[i])]
        target = self.right[j]
        if len(sources) != 1 or row_key(target.evaluate(_LABEL, True)) != row_key(self.pools[0][j]):
            raise UnsafeMatch("drag item or destination changed")
        self._check(sources[0], DRAG)
        self._check(target, DROP)
        self.dirty = True
        sources[0].drag_to(target, timeout=1800)
        self._until(lambda: self._dropped(i, j), "drag target did not confirm the assigned item")

    def apply(self):
        if not self.pairs:
            raise UnsafeMatch("no complete matching plan")
        # Check the entire plan before committing even the first row.
        for i, j in self.pairs:
            if self.mode == "dropdown":
                menu = self.menus[i]
                if not _placeholder(menu.current) and not self._menu_matches(i, j):
                    raise UnsafeMatch("existing dropdown selection conflicts with the key")
                self._check(menu.control, "select" if menu.native else TRIGGER)
            else:
                self._check(self.left[i], CATEGORY if self.mode == "buttons" else DRAG)
                self._check(self.right[j], OPTION if self.mode == "buttons" else DROP)
                if self.mode == "buttons":
                    if self._connected(i, j):
                        continue
                    if any(self._connected(i, other) for other in range(len(self.right))):
                        raise UnsafeMatch("a matching category already has a different answer")
                if self.left[i].evaluate(_PAIRED) or self.right[j].evaluate(_PAIRED):
                    raise UnsafeMatch("a matching control is already assigned")
        method = {"dropdown": self._choose, "buttons": self._connect, "drag": self._drag}[self.mode]
        for i, j in self.pairs:
            self.guard()
            method(i, j)
            self.completed.append((i, j))
            print(f"ACTION matching {self.mode} {len(self.completed)}/{len(self.pairs)}")
        self.verify()

    def verify(self):
        confirm = {"dropdown": self._menu_matches, "buttons": self._connected, "drag": self._dropped}
        if not self.pairs or tuple(self.completed) != self.pairs:
            raise UnsafeMatch("incomplete matching plan")
        for i, j in self.pairs:
            self.guard()
            if not confirm[self.mode](i, j):
                raise UnsafeMatch("matching state changed before Submit")
