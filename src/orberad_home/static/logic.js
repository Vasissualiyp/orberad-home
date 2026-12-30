// What the Home page shows, computed from the server's answers: no DOM, no network, no clock.

export const ON_DOMAINS = [
  'light',
  'switch',
  'input_boolean',
  'binary_sensor',
  'script',
  'automation',
];

const ON_STATES = ['on', 'open', 'playing', 'home'];
const GONE_STATES = ['unavailable', 'unknown'];
const KIND_GLYPHS = {
  light: '💡',
  switch: '⏻',
  input_boolean: '⏻',
  scene: '🎨',
  script: '▶',
  automation: '⚙',
  command: '↯',
  sensor: '◉',
};

const domainOf = (row) => String(row.entity ?? '').split('.')[0];
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

/** A scene's state is the time it was last used, or "unknown" before that: nothing to show. */
const stateless = (row) => domainOf(row) === 'scene' && row.state?.state !== 'unavailable';

export function grouped(listing) {
  const groups = new Map((listing.groups ?? []).map((name) => [name, []]));
  for (const row of listing.entries ?? []) {
    if (!groups.has(row.group)) groups.set(row.group, []);
    groups.get(row.group).push(row);
  }
  return [...groups]
    .filter(([, items]) => items.length)
    .map(([group, items]) => ({ group, items }));
}

export function stateClass(row) {
  const value = row.state?.state;
  if (value === undefined || value === null || stateless(row)) return '';
  if (GONE_STATES.includes(value)) return 'na';
  if (!ON_DOMAINS.includes(domainOf(row))) return '';
  if (ON_STATES.includes(value)) return 'on';
  return value === 'off' ? 'off' : '';
}

export function stateText(row) {
  const value = row.state?.state;
  if (value === undefined || value === null || value === '' || stateless(row)) return '';
  if (GONE_STATES.includes(value)) return 'unavailable';
  const attrs = row.state.attrs ?? {};
  if (domainOf(row) === 'light' && value === 'on' && typeof attrs.brightness === 'number') {
    return `on · ${pct(attrs.brightness)}%`;
  }
  return attrs.unit_of_measurement ? `${value} ${attrs.unit_of_measurement}` : String(value);
}

/** Brightness (0-255) as a percentage. */
export function pct(brightness) {
  return clamp(Math.round((Number(brightness) / 255) * 100) || 0, 0, 100);
}

export function glyph(row) {
  if (row.icon && [...row.icon].length <= 2) return row.icon;
  return KIND_GLYPHS[row.kind] ?? '•';
}

export function pressable(row) {
  return !!row.service && !row.readonly;
}

function rgb(values) {
  if (!Array.isArray(values) || values.length !== 3) return null;
  if (!values.every((v) => Number.isFinite(v))) return null;
  return `rgb(${values.map((v) => clamp(Math.trunc(v), 0, 255)).join(',')})`;
}

function warmth(kelvin) {
  if (kelvin >= 5500) return 'rgb(235,242,255)';
  if (kelvin >= 3800) return 'rgb(255,236,214)';
  if (kelvin >= 2500) return 'rgb(255,206,150)';
  return 'rgb(255,178,102)';
}

/** The colour of a tile's dot, or null: the entry's own colour, else that of a light that is on. */
export function swatch(row) {
  const fixed = rgb(row.data?.rgb_color);
  if (fixed) return fixed;
  const kelvin = row.data?.color_temp_kelvin;
  if (Number.isFinite(kelvin)) return warmth(kelvin);
  if (domainOf(row) !== 'light' || row.state?.state !== 'on') return null;
  return rgb(row.state.attrs?.rgb_color);
}

/** Whether pressing the entry changes nothing but, at most, the brightness. */
const plain = (row) =>
  Object.keys(row.data ?? {}).every((key) => key === 'brightness' || key === 'brightness_pct');

/** One brightness slider for each dimmable light. */
export function sliders(listing) {
  const chosen = new Map();
  for (const { items } of grouped(listing)) {
    for (const row of items) {
      if (row.kind !== 'light' || !row.adjust?.brightness || !row.entity) continue;
      const before = chosen.get(row.entity);
      if (!before || (!plain(before) && plain(row))) chosen.set(row.entity, row);
    }
  }
  return [...chosen.values()].map((row) => ({
    entity: row.entity,
    id: row.id,
    group: row.group,
    label: row.label,
    min: row.adjust.brightness[0],
    max: row.adjust.brightness[1],
    state: row.state,
  }));
}

export function sliderValue(slider) {
  const brightness = slider.state?.attrs?.brightness;
  return slider.state?.state === 'on' && typeof brightness === 'number' ? brightness : 0;
}

/** The listing with the states, and the reachability, of a states answer. */
export function applyStates(listing, answer) {
  const states = answer.states ?? {};
  return {
    ...listing,
    ok: answer.ok ?? listing.ok,
    error: answer.error === undefined ? listing.error : answer.error,
    rev: answer.rev,
    entries: listing.entries.map((row) =>
      row.entity && Object.hasOwn(states, row.entity) ? { ...row, state: states[row.entity] } : row,
    ),
  };
}

/** The listing with the state that the answer to a press reports. */
export function applyOne(listing, doAnswer) {
  const { entity, state } = doAnswer;
  return {
    ...listing,
    entries: listing.entries.map((row) =>
      state && entity && row.entity === entity ? { ...row, state } : row,
    ),
  };
}

export function screen(listing) {
  if (!listing.configured) return 'setup';
  return listing.entries.length ? 'entries' : 'empty';
}
