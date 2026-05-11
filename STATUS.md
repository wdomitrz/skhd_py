Status
======

Implemented `mkm.py` as a single-file Python 3 macOS hotkey daemon with JSON
configuration, manual reload, app-specific bindings, passthrough, observe mode,
and key/text synthesis. The config model has no modes, capture layers,
blacklist, or hotload flag.

Current verification command:

```sh
make
```

Last meaningful validation:

- `make` passed
- `./mkm.py --validate --config mkm.example.json` passed
- `./mkm.py --validate --config mkm.m3.json` passed
- `./mkm.py --help` and `./mkm.py --version` passed
- `python3 -m compileall mkm.py` passed
