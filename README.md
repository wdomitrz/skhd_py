MKM
===

`mkm` is a skhd-inspired macOS hotkey daemon written in Python 3. It uses JSON
configuration instead of skhd's DSL and loads `pynput` only for runtime keyboard
monitoring/synthesis. Bindings are global, with optional per-application
overrides; unbound keys always pass through to the active app.

Features implemented:

- global hotkeys with skhd-style key strings such as `cmd + shift - return`
- passthrough hotkeys via `"passthrough": true`
- application-specific actions
- manual config reload with `--reload`
- shell command, synthetic key, and synthetic text actions
- observe mode, one-shot key synthesis, and one-shot text synthesis
- pid file guard at `/tmp/mkm_$USER.pid`

Runtime dependencies:

```sh
python3 -m pip install pynput
```

On macOS, `pynput` needs Accessibility permission. Secure Keyboard Entry must be
disabled for key event taps to receive all key events.

Usage
-----

```sh
./mkm.py --config ~/.config/mkm/config.json
./mkm.py --validate --config mkm.example.json
./mkm.py --observe
./mkm.py --reload
./mkm.py --key "cmd-c"
./mkm.py --text "hello"
```

Default config search order:

1. `$XDG_CONFIG_HOME/mkm/config.json`
2. `~/.config/mkm/config.json`
3. `~/.mkm.json`

Config
------

See `mkm.example.json` for a complete example. A minimal config:

```json
{
  "bindings": [
    {
      "keys": "cmd - return",
      "command": "open -na /Applications/Terminal.app"
    }
  ]
}
```

Bindings accept these action fields:

- `"command": "shell command"`
- `"key": "cmd-c"`
- `"text": "literal text"`
- `"applications": {"App Name": "command", "*": {"key": "cmd-c"}}`

Use `"~"`, `null`, or `{"unbound": true}` in an application map to pass the
key through for that app. Include other files with `"include": "other.json"` or
`"include": ["base.json", "local.json"]`; relative includes are resolved from
the file that declared them.

There are no modes, capture layers, blacklist, or hotload config flag.

Key Syntax
----------

Modifiers are `cmd`, `ctrl`, `alt`, and `shift`, with common aliases such as
`command`, `control`, and `option`. The final token is the trigger key.

```pycon
>>> from mkm import KeyChord
>>> str(KeyChord.parse("cmd + shift - return"))
'cmd+shift-enter'
>>> str(KeyChord.parse("<ctrl>+<alt>+h"))
'ctrl+alt-h'

```
