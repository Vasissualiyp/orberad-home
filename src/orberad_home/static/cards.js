// The cards that stand in place of the controls, or above them.

import { el } from './dom.js';

const SETUP_LINES = [
  '[plugins.home]',
  'url = "http://homeassistant.local:8123"',
  'token_file = "~/.config/orberad-home/token"',
].join('\n');

export function setupCard(setup) {
  return el(
    'div',
    { class: 'home-card', 'data-testid': 'home-setup' },
    el('h2', {}, 'Connect Home Assistant'),
    el('p', {}, 'Put these lines into config.toml:'),
    el('pre', {}, SETUP_LINES),
    el(
      'p',
      {},
      'Create a long-lived access token in your Home Assistant profile, save it in that file ' +
        '(one line, readable only by you), then restart orberad.',
    ),
    setup?.text ? el('p', { class: 'home-muted' }, setup.text) : null,
  );
}

export function emptyCard() {
  const command = (text, what) => el('p', {}, el('code', {}, text), ` ${what}`);
  return el(
    'div',
    { class: 'home-card', 'data-testid': 'home-empty' },
    el('h2', {}, 'No home controls yet'),
    command(
      'orberad home discover --yes',
      '(take lights, switches, scenes and scripts from your Home Assistant),',
    ),
    command(
      'orberad home import FILE --yes',
      '(a catalogue JSON file or a Stream Deck YAML file),',
    ),
    el('p', {}, 'Run without ', el('code', {}, '--yes'), ' first to see what would change.'),
  );
}

export function viewerCard() {
  const text = 'Home controls need an owner device.';
  return el('p', { class: 'home-muted', 'data-testid': 'home-viewer' }, text);
}

export function failureCard(sdk, error, again) {
  const text = el('p', {});
  sdk.ui.text(text, `Cannot load home controls: ${error.message}`);
  const retry = el('button', { type: 'button', class: 'home-retry', onclick: again }, 'Retry');
  return el('div', { class: 'home-card', 'data-testid': 'home-failure' }, text, retry);
}
