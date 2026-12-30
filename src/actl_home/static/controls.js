// One brightness slider and one tile. Each leaves a painter that brings it up to date.

import { el } from './dom.js';
import { glyph, pct, pressable, sliderValue, stateClass, stateText, swatch } from './logic.js';

/** @param {{rowOf: Function, painters: Function[], dim: Function}} page */
export function slider(page, item) {
  let held = false;
  const value = el('span', { class: 'home-slider-value' });
  const release = () => {
    held = false;
  };
  const input = el('input', {
    type: 'range',
    min: String(item.min),
    max: String(item.max),
    step: '1',
    'aria-label': `Brightness of ${item.label}`,
    oninput: () => {
      held = true;
      value.textContent = `${pct(input.value)}%`;
    },
    onchange: () => {
      release();
      page.dim(item.id, item.label, Number(input.value));
    },
    onblur: release,
    onpointerup: release,
    onpointercancel: release,
  });
  page.painters.push(() => {
    const row = page.rowOf(item.id);
    if (!row || held) return;
    const now = sliderValue({ state: row.state });
    input.value = String(now);
    const unlit = row.state ? 'off' : '';
    value.textContent = row.state?.state === 'on' ? `${pct(now)}%` : unlit;
  });
  return el(
    'label',
    { class: 'home-slider', 'data-testid': `home-slider-${item.entity}` },
    el('span', {}, 'Brightness'),
    el('span', { class: 'home-slider-name' }, item.label),
    value,
    input,
  );
}

/** @param {{rowOf: Function, painters: Function[], press: Function, busy: Set<string>, sdk: any}} page */
export function tile(page, first) {
  const button = pressable(first);
  const state = el('span', { class: 'home-state' });
  const dot = el('span', { class: 'home-swatch', 'aria-hidden': 'true' });
  const attrs = { 'data-testid': `home-tile-${first.id}` };
  if (button) {
    attrs.type = 'button';
    attrs.onclick = () => page.press(first.id, first.label);
  }
  const node = el(
    button ? 'button' : 'div',
    attrs,
    el('span', { class: 'home-glyph', 'aria-hidden': 'true' }, glyph(first)),
    el('span', { class: 'home-label' }, first.label),
    state,
    dot,
  );
  page.painters.push(() => {
    const row = page.rowOf(first.id);
    if (!row) return;
    const waiting = page.busy.has(row.id);
    const names = ['home-tile', stateClass(row), button ? '' : 'home-readonly'];
    node.className = [...names, waiting ? 'busy' : ''].filter(Boolean).join(' ');
    if (waiting) node.setAttribute('aria-busy', 'true');
    else node.removeAttribute('aria-busy');
    page.sdk.ui.text(state, stateText(row));
    const colour = swatch(row);
    dot.hidden = !colour;
    dot.style.backgroundColor = colour ?? '';
  });
  return node;
}
