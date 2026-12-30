# orberad-home

<img src="docs/orberad.svg" align="right" width="72" alt="The logo of Orberad">

A plugin of [Orberad](https://github.com/Vasissualiyp/orberad): press your Home Assistant lights, switches,
scenes, scripts, automations and REST commands from a page and from the command line, and see their live states.

![The Home page: tiles by room with their states, and a brightness slider](docs/screenshots/page.png)

## What it does

- You decide what can be pressed. The plugin ships with an empty **catalogue**; you fill it, and every press names one
  entry of it.
- A page **Home**: tiles by group, a brightness slider for each dimmable light, states that follow changes made
  elsewhere. Sensors only show a state.
- The command `orberad home`: list, show, press, and keep the catalogue.
- It imports from Home Assistant, from a JSON file, or from a Stream Deck YAML file.

## What you need

- Orberad 1.13 or newer (below 2).
- Home Assistant, reachable from the computer that runs Orberad, and a long-lived access token of it.
- Optional: PyYAML, only to import a Stream Deck YAML file.

## Install

1. Install [Orberad](https://github.com/Vasissualiyp/orberad).
2. Add the plugin:

   ```sh
   orberad plugin add https://github.com/Vasissualiyp/orberad-home
   ```

3. In your Home Assistant profile, create a long-lived access token. Save it in a file, one line, readable only by you:
   `chmod 600 ~/.config/orberad-home/token`
4. Add to `~/.config/orberad/config.toml`:

   ```toml
   [plugins.home]
   url = "http://homeassistant.local:8123"
   token_file = "~/.config/orberad-home/token"
   ```

5. Run `orberad web restart`.
6. In a terminal, `orberad home status` says what is missing and whether Home Assistant answers. Then fill the catalogue
   (below).

**From a checkout** instead of `orberad plugin add`, name the directory in `config.toml`, then restart:

```toml
[plugins]
paths = ["/home/alice/src/orberad-home"]
```

**Update, switch off, remove:**

```sh
orberad plugin update home
orberad plugin disable home       # and: orberad plugin enable home
orberad plugin remove home        # keeps its settings and state; --purge deletes them
orberad web restart                # after any of these
```

A directory named in `paths` cannot be removed with `remove`: take it out of the file. See
[Plugins](https://github.com/Vasissualiyp/orberad/blob/main/docs/plugins.md).

## Use it

### Fill the catalogue

Every command below that changes the catalogue from a file or from Home Assistant first shows what
it would do. It writes only with `--yes`.

```sh
orberad home discover                        # lights, switches, scenes and scripts
orberad home discover --domains light,sensor --yes
orberad home import catalogue.json --yes
orberad home import deck.yaml --skip-page Settings --yes
orberad home export -o catalogue.json
orberad home import catalogue.json --replace --yes
```

`discover` also takes `input_boolean`, `automation`, `sensor` and `binary_sensor`.

`import` merges by id; `--replace` also removes what the input does not name. A JSON catalogue looks
like this:

```json
{
  "groups": ["Living room", "Kitchen"],
  "entries": [
    {
      "id": "living-room.lamp",
      "group": "Living room",
      "label": "Lamp",
      "kind": "light",
      "service": "light.toggle",
      "target": "light.example_lamp",
      "adjust": {"brightness": [1, 255], "color_temp_kelvin": [2000, 6500]}
    },
    {
      "id": "kitchen.temperature",
      "group": "Kitchen",
      "label": "Temperature",
      "kind": "sensor",
      "service": null,
      "entity": "sensor.kitchen_temperature"
    }
  ]
}
```

A file `{"entries": {"id": patch}}` changes single entries: a patch is merged into the entry, `null`
removes it.

A Stream Deck file is one of the
[home-assistant-streamdeck-yaml](https://github.com/basnijholt/home-assistant-streamdeck-yaml)
project: each page becomes a group. It needs PyYAML (`pip install pyyaml`), or convert the file to
JSON first.

Small changes:

```sh
orberad home edit living-room.lamp --label "Big lamp" --group Kitchen
orberad home hide kitchen.temperature        # kept, but not shown and not pressable
orberad home hide kitchen.temperature --off
orberad home remove kitchen.temperature
```

```sh
orberad home                                 # the list, with states
orberad home show living-room.lamp
orberad home state living-room.lamp
orberad home do living-room.lamp --yes
orberad home do living-room.lamp --brightness 120 --yes
orberad home ls --all                        # hidden entries too
orberad home status                          # settings and connection
```

`do` also takes `--color-temp K`, `--hue H` and `--saturation S`, where the entry allows them. `export -o` needs `--force`
to replace a file that exists. Every command takes `--json`. In the web app, open **More → Home**: tiles by group, a brightness
slider for each dimmable light, and states that follow changes made elsewhere. Sensors only show a
state. Devices that may only view do not see the controls.

<img src="docs/screenshots/phone.png" width="28%" alt="The Home page on a phone">

The pictures show made-up entries from the tests, with no real Home Assistant.

## Settings

All are read from `[plugins.home]` in `config.toml`. `url` and `token_file` decide where your token is sent, so they
are set in **config.toml only**: the Settings page shows them read-only and the web cannot change
them. The other two can also be changed on the Settings page; restart to apply.

| setting | default | where | meaning |
|---|---|---|---|
| `url` | empty | config.toml only | `http://` or `https://` with a host; no user, query or fragment |
| `token_file` | empty | config.toml only | the file that holds the token; read for each request |
| `timeout_s` | 6 | config.toml or web | seconds to wait for Home Assistant (1 to 30) |
| `poll_s` | 15 | config.toml or web | how often states are asked for while a browser is open (5 to 3600); 0 turns it off |

## Privacy and security

- **Only catalogue ids can be pressed.** No caller can name a service or an entity. The values a
  caller may add (brightness, colour temperature, hue and saturation) are those the entry allows,
  each range-checked.
- **People press, agents do not.** The page needs an owner device and a real click or key press.
  `orberad home do` needs `--yes`, and it and every change of the catalogue are refused inside an agent.
  The plugin adds no agent tool. Presses are limited to 30 a minute for each device.
- **The token** is never stored by the plugin, logged or shown. No proxy from the environment is used
  and no redirect is followed, so it goes only to the address you set. Over plain `http://` it
  travels unencrypted: use that only on a network you trust.
- **The audit line** of a press on the web holds the entry id, the entity and the outcome, never the
  values or the token.
- **The catalogue** holds entity names of your home. It stays in Orberad's state directory,
  in the plugin's own `catalogue.json`, readable only by you.

## Limits / not verified yet

- The tests use a made-up Home Assistant. No real installation is part of them.
- Only the entries of the catalogue can be pressed, with only the values each entry allows.

## For other plugins

Service `home.client`, version 1.0:

| method | gives |
|---|---|
| `setup()` | `None` when set up, else `{"missing": [...], "text": str}` |
| `listing(force=False, include_hidden=False)` | `{"configured", "setup", "ok", "error", "rev", "groups", "entries"}`; each entry has `id group label icon kind service entity data adjust readonly hidden state` |
| `entry(id)` | one entry, without its state |
| `states(force=False)` | `{"ok", "error", "rev", "states": {entity: {"state", "attrs", "changed"}}}` |
| `do(id, actor=..., brightness=None, color_temp_kelvin=None, hs_color=None)` | `{"ok", "id", "entity", "service", "state", "rev"}` |

`do` presses only for a person: pass the actor of the request the person made. An agent's actor, or
one that is not a person's, is refused.

Events: `home.changed` on the bus, `{"rev": int, "entities": [ids]}`, seen in the process that
noticed the change; browsers get `x.home.changed` with `{"rev": int}` only.

## Development

In a clone, with a Python environment that has Orberad and its development tools
(`pip install -e '../orberad[dev]' pyyaml`; without PyYAML the Stream Deck tests are skipped):

```sh
python -m pytest                  # everything, with a made-up Home Assistant
scripts/check fast                # lint, Python tests, JavaScript tests
scripts/check e2e                 # the browser tests
orberad plugin check .
```

`PYTHON` names another interpreter for `scripts/check`. The JavaScript tools are installed by
`npm ci` on the first lint. The browser tests need Playwright's Chromium
(`playwright install chromium`).

## Licence

AGPL-3.0-or-later. See [LICENSE](LICENSE).
