MKM
===

`mkm` is a skhd-inspired macOS hotkey daemon written in Python 3. It uses JSON
configuration instead of skhd's DSL and loads `pynput` only for runtime keyboard
monitoring/synthesis.

Features implemented:

- global hotkeys with skhd-style key strings such as `cmd + shift - return`
- passthrough hotkeys via `"passthrough": true`
- modal keymaps, including capture modes and `on_enter` commands
- application-specific actions and application blacklist
- hotload of config and manual reload with `--reload`
- shell command, mode switch, synthetic key, and synthetic text actions
- observe mode, one-shot key synthesis, and one-shot text synthesis
- pid file guard at `/tmp/mkm_$USER.pid`

Runtime dependencies:

```sh
python3 -m pip install typer pynput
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
    },
    {
      "keys": "cmd - x",
      "set_mode": "launcher"
    }
  ],
  "modes": {
    "launcher": {
      "capture": true,
      "on_enter": "echo launcher"
    }
  }
}
```

Bindings accept these action fields:

- `"command": "shell command"`
- `"set_mode": "mode-name"`
- `"key": "cmd-c"`
- `"text": "literal text"`
- `"applications": {"App Name": "command", "*": {"set_mode": "default"}}`

Use `"~"`, `null`, or `{"unbound": true}` in an application map to pass the
key through for that app. Include other files with `"include": "other.json"` or
`"include": ["base.json", "local.json"]`; relative includes are resolved from
the file that declared them.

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
