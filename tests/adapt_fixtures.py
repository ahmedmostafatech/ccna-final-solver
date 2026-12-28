"""In-memory Adapt controls. No remote content or course account is used."""
from __future__ import annotations

import html
import json


def key_map(q, variant=None):
    return q["matching_map"] if variant is None else q["matching_variants"][variant]


def expected_pairs(q, *, reverse=False, variant=None):
    items = list(key_map(q, variant).items())
    return [(b, a) if reverse else (a, b) for a, b in items]


def matching_block(q, *, mode="shadow", reverse=False, variant=None, distractor=False,
                   reusable=False, dynamic=True):
    pairs = expected_pairs(q, reverse=reverse, variant=variant)
    rows = list(reversed([a for a, _ in pairs]))
    targets = list(reversed([b for _, b in pairs]))
    if mode in ("shadow", "native") or reusable:
        targets = list(dict.fromkeys(targets))
    if distractor:
        targets.append("Unused distractor")
    esc = html.escape
    content = ""
    if mode in ("shadow", "native"):
        for label in rows:
            options = '<option disabled selected>Choose</option>' + "".join(
                f'<option>{esc(value)}</option>' for value in targets)
            if mode == "native":
                content += (f'<div class="matching__item"><div class="matching__item-title">{esc(label)}</div>'
                            f'<select aria-label="{esc(label, quote=True)}">{options}</select></div>')
            else:
                data = esc(json.dumps({"title": label, "options": targets, "dynamic": dynamic}), quote=True)
                content += f'<matching-dropdown-view data-fixture="{data}"></matching-dropdown-view>'
    elif mode == "buttons":
        content = '<div>' + "".join(
            f'<button type="button" class="objectMatching-category-item">{esc(value)}</button>' for value in rows)
        content += '</div><div>' + "".join(
            f'<button type="button" class="objectMatching-option-item">{esc(value)}</button>' for value in targets) + '</div>'
    elif mode == "drag":
        content = '<div>' + "".join(
            f'<div class="dragndrop__draggable" draggable="true">{esc(value)}</div>' for value in rows) + '</div>'
        content += '<div>' + "".join(
            f'<div class="dragndrop__dropzone" data-label="{esc(value, quote=True)}" '
            f'data-multiple="{str(reusable).lower()}"><span class="drop-label">{esc(value)}</span></div>'
            for value in targets) + '</div>'
    else:
        raise ValueError(mode)
    return f"""
    <div class="block">
      <div class="component is-question matching" data-fixture-mode="{mode}" data-required="{len(pairs)}">
        <div class="component__body-inner">\u200b{esc(q["prompt"])} 1 of 75</div>
        {content}
        <button type="button" onclick="record(98)">Skip All</button><button class="skip">Skip Question</button>
      </div>
      <button class="submit-button" disabled>Submit</button>
    </div>"""


MATCH_SCRIPT = r"""
const fixtureStyle = document.createElement('style');
fixtureStyle.textContent = `
matching-dropdown-view {display:block; margin:5px}
.matching__item {margin:5px}
.objectMatching-category-item, .objectMatching-option-item {font-size:11px}
.dragndrop__draggable {border:1px solid #777; display:inline-block; padding:3px; margin:2px; font-size:11px}
.dragndrop__dropzone {border:1px solid #777; padding:3px; margin:2px; font-size:11px}
`;
document.head.append(fixtureStyle);
let fixtureId = 0;
for (const component of document.querySelectorAll('[data-fixture-mode]')) {
    const index = blocks.indexOf(component.closest('.block')) + 1;
    let assigned = 0;
    const done = (left, right) => {
        record([index, 'match', left, right]);
        assigned++;
        if (assigned >= Number(component.dataset.required))
            component.closest('.block').querySelector('.submit-button').disabled = false;
    };
    for (const host of component.querySelectorAll('matching-dropdown-view[data-fixture]')) {
        const config = JSON.parse(host.dataset.fixture);
        const root = host.attachShadow({mode:'open'});
        const title = document.createElement('div');
        title.className = 'matching__item-title';
        title.textContent = config.title;
        const trigger = document.createElement('button');
        trigger.type = 'button';
        trigger.className = 'dropdown__btn js-dropdown-btn';
        trigger.textContent = 'Choose';
        const createMenu = () => {
            const menu = document.createElement('div');
            menu.className = 'fixture-menu';
            for (const value of config.options) {
                const option = document.createElement('button');
                option.type = 'button';
                option.setAttribute('role', 'option');
                option.className = 'dropdown__item js-dropdown-item';
                option.textContent = value;
                option.onclick = () => {
                    trigger.textContent = value;
                    menu.remove();
                    done(config.title, value);
                };
                menu.append(option);
            }
            return menu;
        };
        trigger.onclick = () => {
            const menu = root.querySelector('.fixture-menu');
            if (menu) menu.remove(); else root.append(createMenu());
        };
        root.append(title, trigger);
        if (!config.dynamic) {
            const menu = createMenu();
            menu.hidden = true;
            root.append(menu);
            trigger.onclick = () => {
                if (menu.isConnected) menu.hidden = !menu.hidden; else root.append(createMenu());
            };
        }
    }
    for (const select of component.querySelectorAll('select')) {
        const title = select.closest('.matching__item').querySelector('.matching__item-title').textContent;
        select.onchange = () => done(title, select.selectedOptions[0].label);
    }
    let pending = null;
    for (const button of component.querySelectorAll('.objectMatching-category-item'))
        button.onclick = () => { pending = button; };
    for (const button of component.querySelectorAll('.objectMatching-option-item'))
        button.onclick = () => {
            if (!pending) return;
            const pair = 'pair-' + (++fixtureId);
            pending.dataset.pair = pair;
            button.dataset.pair = pair;
            pending.classList.add('matched');
            button.classList.add('matched');
            done(pending.textContent, button.textContent);
            pending = null;
        };
    let dragged = null;
    for (const item of component.querySelectorAll('[draggable]')) {
        item.ondragstart = e => {
            dragged = item;
            e.dataTransfer.setData('text/plain', item.textContent);
        };
    }
    for (const target of component.querySelectorAll('.dragndrop__dropzone')) {
        target.ondragover = e => e.preventDefault();
        target.ondrop = e => {
            e.preventDefault();
            if (!dragged) return;
            const label = dragged.textContent;
            target.append(dragged);
            done(label, target.dataset.label);
            dragged = null;
        };
    }
}
"""
