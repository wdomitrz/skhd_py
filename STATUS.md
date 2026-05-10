Status
======

Implemented `mkm.py` as a single-file Python 3 macOS hotkey daemon with JSON
configuration, hotload/reload, modes, app-specific bindings, blacklist,
passthrough, observe mode, and key/text synthesis.

Current verification command:

```sh
make
```

Last meaningful validation:

- `make` passed
- `./mkm.py --validate --config mkm.example.json` passed
- parser/action smoke test passed
- `python3 -m compileall mkm.py` passed
