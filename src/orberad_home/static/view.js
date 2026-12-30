// The Home page: a section per group, with brightness sliders and a grid of tiles.

import { emptyCard, failureCard, setupCard, viewerCard } from './cards.js';
import { slider, tile } from './controls.js';
import { clear, el } from './dom.js';
import { applyOne, applyStates, grouped, screen, sliders } from './logic.js';

class HomePage {
  constructor(host, sdk) {
    this.sdk = sdk;
    this.root = el('div', { class: 'home-page', 'data-testid': 'home-page', tabindex: '-1' });
    host.append(this.root);
    this.listing = null;
    this.painters = []; // each brings one part of the page up to date with `listing`
    this.gone = false;
    this.loads = 0;
    this.refreshing = false;
    this.again = false;
    this.missed = null; // the revision of an event that came before the listing
    this.busy = new Set();
    this.stop = sdk.events.on('x.home.changed', (event) => this.changed(event));
  }

  paint() {
    for (const painter of this.painters) painter();
  }

  rowOf(id) {
    return this.listing.entries.find((row) => row.id === id);
  }

  refused(error) {
    this.painters = [];
    this.listing = null;
    if (error.code === 'viewer') clear(this.root, viewerCard());
    else
      clear(
        this.root,
        failureCard(this.sdk, error, () => this.load()),
      );
  }

  async load() {
    const mine = ++this.loads;
    let answer;
    try {
      answer = await this.sdk.api.get('/api/x/home/');
    } catch (error) {
      if (!this.gone && mine === this.loads) this.refused(error);
      return;
    }
    if (this.gone || mine !== this.loads) return;
    this.listing = answer;
    this.build();
    const rev = this.missed;
    this.missed = null;
    if (rev !== null) this.changed({ rev });
  }

  /** Fetch the states; one request at a time, and one more when asked meanwhile. */
  async refresh() {
    if (this.refreshing) {
      this.again = true;
      return;
    }
    this.refreshing = true;
    do {
      this.again = false;
      if (this.gone || !this.listing?.configured) break;
      try {
        const answer = await this.sdk.api.get('/api/x/home/states');
        if (this.gone || !this.listing) break;
        this.take(answer);
      } catch (error) {
        console.warn('cannot read the home states', error.message);
      }
    } while (this.again);
    this.refreshing = false;
  }

  take(answer) {
    this.listing = applyStates(this.listing, answer);
    const known = new Set(this.listing.entries.map((row) => row.entity));
    // an entity that no row shows means that the catalogue has changed
    if (Object.keys(answer.states ?? {}).some((entity) => !known.has(entity))) this.load();
    else this.paint();
  }

  // Any other revision counts, not only a greater one: a restarted server counts from 0 again.
  changed({ rev }) {
    if (!this.listing) this.missed = rev;
    else if (screen(this.listing) === 'empty') this.load();
    else if (rev !== this.listing.rev) this.refresh();
  }

  async send(label, values) {
    try {
      const answer = await this.sdk.api.post('/api/x/home/do', values, { via: 'click' });
      if (!this.gone && this.listing) this.listing = applyOne(this.listing, answer);
    } catch (error) {
      if (!this.gone) this.sdk.ui.toast(`${label}: ${error.message}`, { tone: 'error' });
    }
  }

  settle() {
    if (this.gone) return;
    this.paint();
    this.refresh();
  }

  async press(id, label) {
    if (this.busy.has(id)) return;
    this.busy.add(id);
    this.paint();
    await this.send(label, { id });
    this.busy.delete(id);
    this.settle();
  }

  // A slider is not held back while an earlier value is on its way: the last one must arrive.
  async dim(id, label, brightness) {
    await this.send(label, { id, brightness });
    this.settle();
  }

  note() {
    const note = el('p', { class: 'home-note', role: 'status', 'data-testid': 'home-error' });
    this.painters.push(() => {
      const { configured, ok, error } = this.listing;
      note.hidden = !configured || ok || !error;
      this.sdk.ui.text(note, note.hidden ? '' : `No live states: ${error}`);
    });
    return note;
  }

  build() {
    this.painters = [];
    const kind = screen(this.listing);
    const note = this.note();
    const lights = sliders(this.listing);
    const sections = grouped(this.listing).map(({ group, items }, index) =>
      el(
        'section',
        { class: 'home-group', 'data-testid': `home-group-${index}` },
        el('h2', {}, group),
        ...lights.filter((item) => item.group === group).map((item) => slider(this, item)),
        el('div', { class: 'home-grid' }, ...items.map((item) => tile(this, item))),
      ),
    );
    clear(
      this.root,
      kind === 'setup' && setupCard(this.listing.setup),
      kind === 'empty' && emptyCard(),
      note,
      ...sections,
    );
    this.paint();
  }

  focus() {
    (this.root.querySelector('button, input') ?? this.root).focus();
  }

  destroy() {
    this.gone = true;
    this.stop();
    this.root.remove();
  }
}

export function createHomePage(host, _state, api) {
  const page = new HomePage(host, api.sdk);
  page.load();
  return { update() {}, focus: () => page.focus(), destroy: () => page.destroy() };
}
