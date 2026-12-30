import assert from 'node:assert/strict';
import { test } from 'node:test';

import * as logic from '../../src/orberad_home/static/logic.js';

const state = (value, attrs = {}) => ({ state: value, attrs, changed: null });
const row = (id, over = {}) => ({
  id,
  group: 'Living room',
  label: id,
  icon: null,
  kind: 'light',
  service: 'light.toggle',
  entity: 'light.example_lamp',
  data: {},
  adjust: { brightness: [1, 255] },
  readonly: false,
  state: null,
  ...over,
});
const listing = (entries, over = {}) => ({
  configured: true,
  ok: true,
  error: null,
  rev: 1,
  groups: ['Living room', 'Kitchen'],
  entries,
  ...over,
});

test('grouped keeps the group order, appends unknown groups and drops empty ones', () => {
  const found = logic.grouped(
    listing([row('a', { group: 'Attic' }), row('b', { group: 'Kitchen' }), row('c')], {
      groups: ['Living room', 'Empty', 'Kitchen'],
    }),
  );
  assert.deepEqual(
    found.map((g) => [g.group, g.items.map((r) => r.id)]),
    [
      ['Living room', ['c']],
      ['Kitchen', ['b']],
      ['Attic', ['a']],
    ],
  );
});

test('stateClass knows which domains can be on', () => {
  for (const domain of logic.ON_DOMAINS) {
    const entity = `${domain}.example`;
    assert.equal(logic.stateClass(row('a', { entity, state: state('on') })), 'on', domain);
    assert.equal(logic.stateClass(row('a', { entity, state: state('off') })), 'off', domain);
  }
  for (const value of ['open', 'playing', 'home']) {
    assert.equal(logic.stateClass(row('a', { state: state(value) })), 'on');
  }
  for (const value of ['unavailable', 'unknown']) {
    assert.equal(logic.stateClass(row('a', { state: state(value) })), 'na');
  }
  assert.equal(logic.stateClass(row('a', { entity: 'sensor.x', state: state('on') })), '');
  assert.equal(logic.stateClass(row('a')), '');
  // a script button may show a binary sensor
  const door = row('a', { kind: 'script', entity: 'binary_sensor.front_door', state: state('on') });
  assert.equal(logic.stateClass(door), 'on');
});

test('a scene has no state to show unless it is unavailable', () => {
  const scene = (value) => row('a', { entity: 'scene.evening', state: state(value) });
  for (const value of ['2026-01-01T00:00:00+00:00', 'unknown']) {
    assert.equal(logic.stateText(scene(value)), '');
    assert.equal(logic.stateClass(scene(value)), '');
  }
  assert.equal(logic.stateText(scene('unavailable')), 'unavailable');
  assert.equal(logic.stateClass(scene('unavailable')), 'na');
});

test('stateText gives percent, unit, the state or nothing', () => {
  assert.equal(logic.stateText(row('a', { state: state('on', { brightness: 128 }) })), 'on · 50%');
  assert.equal(logic.stateText(row('a', { state: state('on') })), 'on');
  assert.equal(logic.stateText(row('a', { state: state('off', { brightness: 5 }) })), 'off');
  const temperature = state('21.5', { unit_of_measurement: '°C' });
  assert.equal(logic.stateText(row('a', { entity: 'sensor.t', state: temperature })), '21.5 °C');
  assert.equal(logic.stateText(row('a', { state: state('unavailable') })), 'unavailable');
  assert.equal(logic.stateText(row('a')), '');
});

test('pct stays within its range', () => {
  assert.deepEqual([0, 128, 255, 999, -5, 'x'].map(logic.pct), [0, 50, 100, 100, 0, 0]);
});

test('glyph takes a short icon, else one for the kind', () => {
  assert.equal(logic.glyph(row('a', { icon: '🌙' })), '🌙');
  assert.equal(logic.glyph(row('a', { icon: 'mdi:lamp' })), '💡');
  const kinds = ['switch', 'scene', 'script', 'automation', 'command', 'sensor', 'other'];
  assert.deepEqual(
    kinds.map((kind) => logic.glyph(row('a', { kind }))),
    ['⏻', '🎨', '▶', '⚙', '↯', '◉', '•'],
  );
});

test('pressable needs a service', () => {
  assert.equal(logic.pressable(row('a')), true);
  assert.equal(logic.pressable(row('a', { service: null, readonly: true })), false);
});

test('swatch builds colours from clamped numbers only', () => {
  const data = (d) => logic.swatch(row('a', { data: d }));
  assert.equal(data({ rgb_color: [300, -1, 12.7] }), 'rgb(255,0,12)');
  assert.equal(data({ rgb_color: ['1);x', 0, 0] }), null);
  assert.equal(data({ color_temp_kelvin: 6000 }), 'rgb(235,242,255)');
  assert.equal(data({ color_temp_kelvin: 5500 }), 'rgb(235,242,255)');
  assert.equal(data({ color_temp_kelvin: 3800 }), 'rgb(255,236,214)');
  assert.equal(data({ color_temp_kelvin: 2500 }), 'rgb(255,206,150)');
  assert.equal(data({ color_temp_kelvin: 2000 }), 'rgb(255,178,102)');
  const lit = state('on', { rgb_color: [1, 2, 3] });
  assert.equal(logic.swatch(row('a', { state: lit })), 'rgb(1,2,3)');
  assert.equal(logic.swatch(row('a', { state: { ...lit, state: 'off' } })), null);
  assert.equal(logic.swatch(row('a', { entity: 'switch.x', state: lit })), null);
});

test('one slider per dimmable light; a plain entry wins over a colour one', () => {
  const colour = row('pink', { data: { rgb_color: [1, 2, 3] } });
  const plain = row('lamp', { data: { brightness_pct: 40 }, adjust: { brightness: [10, 200] } });
  const found = logic.sliders(
    listing([
      colour,
      plain,
      row('off', { adjust: null }),
      row('plug', { kind: 'switch', entity: 'switch.example_plug' }),
      row('alone', { entity: 'light.other', data: { color_temp_kelvin: 2700 } }),
    ]),
  );
  assert.deepEqual(
    found.map((s) => [s.entity, s.id, s.min, s.max, s.group]),
    [
      ['light.example_lamp', 'lamp', 10, 200, 'Living room'],
      ['light.other', 'alone', 1, 255, 'Living room'],
    ],
  );
});

test('sliderValue is 0 unless the light is on with a brightness', () => {
  assert.equal(logic.sliderValue({ state: state('on', { brightness: 90 }) }), 90);
  assert.equal(logic.sliderValue({ state: state('off', { brightness: 90 }) }), 0);
  assert.equal(logic.sliderValue({ state: state('on') }), 0);
  assert.equal(logic.sliderValue({ state: null }), 0);
});

test('applyStates and applyOne make new objects and leave their input alone', () => {
  const before = listing([row('a'), row('b', { entity: 'switch.x' }), row('c', { entity: null })]);
  const copy = structuredClone(before);

  const after = logic.applyStates(before, {
    ok: false,
    error: 'home assistant unreachable',
    rev: 7,
    states: { 'light.example_lamp': state('on') },
  });
  assert.deepEqual([after.rev, after.ok, after.error], [7, false, 'home assistant unreachable']);
  assert.equal(after.entries[0].state.state, 'on');
  assert.equal(after.entries[1], before.entries[1]);

  const one = logic.applyOne(before, { entity: 'switch.x', state: state('off') });
  assert.equal(one.entries[1].state.state, 'off');
  assert.equal(one.entries[0], before.entries[0]);
  const nothing = logic.applyOne(before, { entity: null, state: state('off') });
  assert.deepEqual(nothing.entries, before.entries);
  assert.deepEqual(before, copy);
});

test('screen says what the page shows', () => {
  assert.equal(logic.screen(listing([], { configured: false })), 'setup');
  assert.equal(logic.screen(listing([])), 'empty');
  assert.equal(logic.screen(listing([row('a')])), 'entries');
});
