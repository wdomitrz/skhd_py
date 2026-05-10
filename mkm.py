#!/usr/bin/env python3
################################################################
# Copyright (c) 2026 Witalis Domitrz <witekdomitrz@gmail.com>
# AGPL License
################################################################
#
# /// script
# dependencies = [
#   "pynput",
#   "typer",
# ]
# ///

from __future__ import annotations

import importlib
import json
import logging
import os
import queue
import re
import signal
import subprocess
import sys
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from json import JSONDecodeError
from pathlib import Path
from types import FrameType, ModuleType
from typing import Annotated, Any, ClassVar, Literal, TypeAlias, assert_never, cast

typer = cast(Any, importlib.import_module("typer"))

VERSION = "0.1.0"
DEFAULT_MODE = "default"
LOGGER = logging.getLogger("mkm")

ModifierName: TypeAlias = Literal["cmd", "ctrl", "alt", "shift"]
ActionKind: TypeAlias = Literal["command", "mode", "key", "text", "none"]
JsonValue: TypeAlias = (
    None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
)
JsonObject: TypeAlias = dict[str, JsonValue]


class ConfigError(ValueError):
    pass


class RuntimeDependencyError(RuntimeError):
    pass


def _casefold_set(values: Sequence[str], *, label: str) -> frozenset[str]:
    result: set[str] = set()
    for value in values:
        if not value.strip():
            raise ConfigError(f"{label} must contain non-empty strings")
        result.add(value.casefold())
    return frozenset(result)


def _require_object(value: JsonValue, *, label: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{label} must be an object")
    return cast(JsonObject, value)


def _optional_object(value: JsonObject, key: str, *, label: str) -> JsonObject | None:
    raw = value.get(key)
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ConfigError(f"{label}.{key} must be an object")
    return cast(JsonObject, raw)


def _optional_sequence(value: JsonObject, key: str, *, label: str) -> list[JsonValue]:
    raw = value.get(key)
    if raw is None:
        return []
    if isinstance(raw, list):
        return cast(list[JsonValue], raw)
    raise ConfigError(f"{label}.{key} must be an array")


def _optional_string(value: JsonObject, key: str, *, label: str) -> str | None:
    raw = value.get(key)
    if raw is None:
        return None
    if isinstance(raw, str):
        return raw
    raise ConfigError(f"{label}.{key} must be a string")


def _optional_bool(
    value: JsonObject,
    key: str,
    *,
    label: str,
    default: bool,
) -> bool:
    raw = value.get(key)
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    raise ConfigError(f"{label}.{key} must be a boolean")


def _choose_first_object(
    value: JsonObject,
    keys: Sequence[str],
    *,
    label: str,
) -> tuple[str, JsonObject] | None:
    for key in keys:
        if (raw := value.get(key)) is None:
            continue
        if not isinstance(raw, dict):
            raise ConfigError(f"{label}.{key} must be an object")
        return key, cast(JsonObject, raw)
    return None


def _choose_first_string(
    value: JsonObject,
    keys: Sequence[str],
    *,
    label: str,
) -> tuple[str, str] | None:
    for key in keys:
        if (raw := value.get(key)) is None:
            continue
        if not isinstance(raw, str):
            raise ConfigError(f"{label}.{key} must be a string")
        return key, raw
    return None


def _normalise_name(value: str) -> str:
    return value.strip().casefold().replace(" ", "_")


def _json_string_list(values: Sequence[str]) -> list[JsonValue]:
    return [cast(JsonValue, value) for value in values]


@dataclass(frozen=True, kw_only=True)
class KeyChord:
    """A parsed key chord.

    >>> str(KeyChord.parse("cmd + shift - return"))
    'cmd+shift-enter'
    >>> str(KeyChord.parse("<ctrl>+<alt>+h"))
    'ctrl+alt-h'
    >>> str(KeyChord.parse(["cmd", "space"]))
    'cmd-space'
    """

    modifiers: tuple[ModifierName, ...]
    key: str

    _TOKEN_RE: ClassVar[re.Pattern[str]] = re.compile(r"\s*(?:\+|-)\s*")
    _MODIFIER_ORDER: ClassVar[dict[ModifierName, int]] = {
        "cmd": 0,
        "ctrl": 1,
        "alt": 2,
        "shift": 3,
    }
    _MODIFIER_ALIASES: ClassVar[dict[str, ModifierName]] = {
        "cmd": "cmd",
        "command": "cmd",
        "super": "cmd",
        "win": "cmd",
        "meta": "cmd",
        "control": "ctrl",
        "ctrl": "ctrl",
        "option": "alt",
        "opt": "alt",
        "alt": "alt",
        "shift": "shift",
        "cmd_l": "cmd",
        "cmd_r": "cmd",
        "ctrl_l": "ctrl",
        "ctrl_r": "ctrl",
        "alt_l": "alt",
        "alt_r": "alt",
        "shift_l": "shift",
        "shift_r": "shift",
    }
    _KEY_ALIASES: ClassVar[dict[str, str]] = {
        "return": "enter",
        "ret": "enter",
        "escape": "esc",
        "esc": "esc",
        "spacebar": "space",
        "space": "space",
        "backspace": "backspace",
        "delete": "delete",
        "del": "delete",
        "tab": "tab",
        "left": "left",
        "right": "right",
        "up": "up",
        "down": "down",
        "home": "home",
        "end": "end",
        "pageup": "page_up",
        "page_up": "page_up",
        "pgup": "page_up",
        "pagedown": "page_down",
        "page_down": "page_down",
        "pgdn": "page_down",
        "play": "media_play_pause",
        "play_pause": "media_play_pause",
        "media_play": "media_play_pause",
        "media_play_pause": "media_play_pause",
        "mute": "media_volume_mute",
        "volume_mute": "media_volume_mute",
        "volmute": "media_volume_mute",
        "volume_up": "media_volume_up",
        "volup": "media_volume_up",
        "volume_down": "media_volume_down",
        "voldown": "media_volume_down",
        "next": "media_next",
        "media_next": "media_next",
        "previous": "media_previous",
        "prev": "media_previous",
        "media_previous": "media_previous",
        "eject": "media_eject",
        "media_eject": "media_eject",
        "minus": "-",
        "dash": "-",
        "hyphen": "-",
        "equal": "=",
        "equals": "=",
        "plus": "+",
        "comma": ",",
        "period": ".",
        "dot": ".",
        "slash": "/",
        "forward_slash": "/",
        "backslash": "\\",
        "semicolon": ";",
        "quote": "'",
        "apostrophe": "'",
        "grave": "`",
        "backtick": "`",
        "left_bracket": "[",
        "right_bracket": "]",
        "lbracket": "[",
        "rbracket": "]",
    }

    def __post_init__(self) -> None:
        if not self.key:
            raise ConfigError("hotkey key must not be empty")
        seen: set[ModifierName] = set()
        for modifier in self.modifiers:
            if modifier in seen:
                raise ConfigError(f"duplicate modifier {modifier!r}")
            seen.add(modifier)

    def __str__(self) -> str:
        mods = "+".join(self.modifiers)
        return f"{mods}-{self.key}" if mods else self.key

    @classmethod
    def parse(cls, value: str | Sequence[str]) -> KeyChord:
        tokens = cls._tokens(value)
        if not tokens:
            raise ConfigError("hotkey must not be empty")

        key = cls.normalise_key(tokens[-1])
        modifiers: list[ModifierName] = []
        for raw in tokens[:-1]:
            if (modifier := cls.normalise_modifier(raw)) is None:
                raise ConfigError(
                    f"{raw!r} is not a modifier in hotkey {cls._display(value)!r}",
                )
            modifiers.append(modifier)

        ordered = tuple(
            sorted(set(modifiers), key=lambda item: cls._MODIFIER_ORDER[item]),
        )
        return cls(modifiers=ordered, key=key)

    @classmethod
    def from_event_key(cls, key: object) -> str | None:
        name = getattr(key, "name", None)
        if isinstance(name, str):
            return cls._KEY_ALIASES.get(name, cls._MODIFIER_ALIASES.get(name, name))

        char = getattr(key, "char", None)
        if isinstance(char, str) and char:
            return cls.normalise_key(char)

        vk = getattr(key, "vk", None)
        if isinstance(vk, int):
            return f"vk:{vk}"

        return None

    @classmethod
    def normalise_modifier(cls, value: str) -> ModifierName | None:
        token = cls._clean_token(value)
        return cls._MODIFIER_ALIASES.get(token)

    @classmethod
    def modifier_from_event_name(cls, value: str) -> ModifierName | None:
        return cls._MODIFIER_ALIASES.get(value)

    @classmethod
    def normalise_key(cls, value: str) -> str:
        token = cls._clean_token(value)
        if token.startswith("vk:"):
            return cls._normalise_virtual_key(token[3:])
        if token.startswith("0x"):
            return cls._normalise_virtual_key(token)
        if re.fullmatch(r"f(?:[1-9]|1[0-9]|20)", token):
            return token
        if alias := cls._KEY_ALIASES.get(token):
            return alias
        if len(token) == 1:
            return token
        raise ConfigError(f"unknown key name {value!r}")

    @classmethod
    def matches(
        cls, chord: KeyChord, *, key: str, modifiers: set[ModifierName]
    ) -> bool:
        return chord.key == key and set(chord.modifiers) == modifiers

    @classmethod
    def order_modifiers(cls, modifiers: set[ModifierName]) -> tuple[ModifierName, ...]:
        return tuple(sorted(modifiers, key=lambda item: cls._MODIFIER_ORDER[item]))

    @classmethod
    def _tokens(cls, value: str | Sequence[str]) -> list[str]:
        if isinstance(value, str):
            normalised = value.strip()
            return [token for token in cls._TOKEN_RE.split(normalised) if token]
        return [token for token in value if token]

    @staticmethod
    def _display(value: str | Sequence[str]) -> str:
        return value if isinstance(value, str) else "+".join(value)

    @staticmethod
    def _clean_token(value: str) -> str:
        token = _normalise_name(value)
        if token.startswith("<") and token.endswith(">"):
            token = token[1:-1]
        return token

    @staticmethod
    def _normalise_virtual_key(value: str) -> str:
        try:
            return f"vk:{int(value, 0)}"
        except ValueError as error:
            raise ConfigError(f"invalid virtual key code {value!r}") from error


@dataclass(frozen=True, kw_only=True)
class Action:
    kind: ActionKind
    value: str = ""
    passthrough: bool = False

    @classmethod
    def none(cls, *, passthrough: bool = True) -> Action:
        return cls(kind="none", passthrough=passthrough)

    @classmethod
    def from_raw(
        cls,
        raw: JsonValue,
        *,
        label: str,
        default_passthrough: bool = False,
    ) -> Action:
        if raw is None or raw is False:
            return cls.none(passthrough=True)
        if isinstance(raw, str):
            if raw.strip() == "~":
                return cls.none(passthrough=True)
            return cls(kind="command", value=raw, passthrough=default_passthrough)
        if not isinstance(raw, dict):
            raise ConfigError(f"{label} action must be an object, string, null or '~'")
        return cls.from_object(
            cast(JsonObject, raw),
            label=label,
            default_passthrough=default_passthrough,
        )

    @classmethod
    def from_object(
        cls,
        raw: JsonObject,
        *,
        label: str,
        default_passthrough: bool = False,
    ) -> Action:
        passthrough = cls._passthrough(raw, label=label, default=default_passthrough)

        if _optional_bool(raw, "unbound", label=label, default=False):
            return cls.none(passthrough=True)

        if command := _choose_first_string(
            raw, ("command", "cmd", "shell"), label=label
        ):
            return cls(kind="command", value=command[1], passthrough=passthrough)

        if mode := _choose_first_string(raw, ("set_mode", "to_mode"), label=label):
            return cls(kind="mode", value=mode[1], passthrough=passthrough)

        if key := _choose_first_string(raw, ("key", "send", "send_key"), label=label):
            return cls(kind="key", value=key[1], passthrough=passthrough)

        if text := _choose_first_string(raw, ("text", "type_text"), label=label):
            return cls(kind="text", value=text[1], passthrough=passthrough)

        if action := _choose_first_string(raw, ("action", "type"), label=label):
            kind = action[1].casefold()
            if kind == "none":
                return cls.none(passthrough=True)
            value = _optional_string(raw, "value", label=label) or ""
            return cls._from_kind(
                kind, value=value, passthrough=passthrough, label=label
            )

        return cls.none(passthrough=True)

    def to_json(self) -> JsonObject:
        return {
            "type": self.kind,
            "value": self.value,
            "passthrough": self.passthrough,
        }

    @classmethod
    def _from_kind(
        cls,
        kind: str,
        *,
        value: str,
        passthrough: bool,
        label: str,
    ) -> Action:
        match kind:
            case "command" | "mode" | "key" | "text":
                if not value:
                    raise ConfigError(f"{label}.value must be set for {kind!r} action")
                return cls(
                    kind=cast(ActionKind, kind), value=value, passthrough=passthrough
                )
            case "none":
                return cls.none(passthrough=True)
            case _:
                raise ConfigError(f"{label}.action has unknown kind {kind!r}")

    @staticmethod
    def _passthrough(raw: JsonObject, *, label: str, default: bool) -> bool:
        if "passthrough" in raw:
            return _optional_bool(raw, "passthrough", label=label, default=default)
        if "consume" in raw:
            return not _optional_bool(raw, "consume", label=label, default=not default)
        return default


@dataclass(frozen=True, kw_only=True)
class Mode:
    name: str
    capture: bool = False
    on_enter: Action = field(default_factory=lambda: Action.none(passthrough=True))

    @classmethod
    def from_raw(cls, name: str, raw: JsonValue, *, label: str) -> Mode:
        if raw is None:
            return cls(name=name)
        mode = _require_object(raw, label=label)
        capture = _optional_bool(mode, "capture", label=label, default=False)
        if command := _choose_first_string(mode, ("on_enter", "command"), label=label):
            on_enter = Action(kind="command", value=command[1], passthrough=True)
        else:
            on_enter = Action.none(passthrough=True)
        return cls(name=name, capture=capture, on_enter=on_enter)

    def to_json(self) -> JsonObject:
        return {
            "capture": self.capture,
            "on_enter": self.on_enter.to_json(),
        }


@dataclass(frozen=True, kw_only=True)
class Binding:
    chord: KeyChord
    modes: frozenset[str]
    action: Action
    applications: Mapping[str, Action]
    repeat: bool = False
    description: str = ""

    @classmethod
    def from_raw(cls, raw: JsonValue, *, index: int) -> Binding:
        label = f"bindings[{index}]"
        binding = _require_object(raw, label=label)

        keys_raw = binding.get("keys", binding.get("hotkey"))
        if not isinstance(keys_raw, str | list):
            raise ConfigError(f"{label}.keys must be a string or string array")
        if isinstance(keys_raw, list) and not all(
            isinstance(item, str) for item in keys_raw
        ):
            raise ConfigError(f"{label}.keys array must contain only strings")
        chord = KeyChord.parse(cast(str | Sequence[str], keys_raw))

        modes = cls._parse_modes(binding, label=label)
        repeat = _optional_bool(binding, "repeat", label=label, default=False)
        description = _optional_string(binding, "description", label=label) or ""

        default_passthrough = _optional_bool(
            binding,
            "passthrough",
            label=label,
            default=False,
        )
        action = Action.from_object(
            binding,
            label=label,
            default_passthrough=default_passthrough,
        )
        applications = cls._parse_applications(binding, label=label)
        if action.kind == "none" and not applications:
            raise ConfigError(f"{label} does not define an action")

        return cls(
            chord=chord,
            modes=modes,
            action=action,
            applications=applications,
            repeat=repeat,
            description=description,
        )

    def resolve(self, front_app: FrontApp) -> Action | None:
        if not self.applications:
            return self.action

        for candidate in front_app.match_keys():
            if action := self.applications.get(candidate):
                return action

        if action := self.applications.get("*"):
            return action

        return self.action if self.action.kind != "none" else None

    def to_json(self) -> JsonObject:
        modes = _json_string_list(sorted(self.modes))
        applications: JsonObject = {
            key: action.to_json() for key, action in sorted(self.applications.items())
        }
        return {
            "keys": str(self.chord),
            "modes": modes,
            "action": self.action.to_json(),
            "applications": applications,
            "repeat": self.repeat,
            "description": self.description,
        }

    @staticmethod
    def _parse_modes(binding: JsonObject, *, label: str) -> frozenset[str]:
        raw = binding.get("modes", binding.get("mode"))
        if raw is None:
            return frozenset({DEFAULT_MODE})
        if isinstance(raw, str):
            if not raw.strip():
                raise ConfigError(f"{label}.mode must not be empty")
            return frozenset({raw.strip()})
        if isinstance(raw, list):
            if not all(isinstance(item, str) for item in raw):
                raise ConfigError(f"{label}.modes array must contain only strings")
            raw_modes = cast(list[str], raw)
            modes = frozenset(item.strip() for item in raw_modes if item.strip())
            if not modes:
                raise ConfigError(f"{label}.modes must not be empty")
            return modes
        raise ConfigError(f"{label}.mode must be a string or string array")

    @staticmethod
    def _parse_applications(binding: JsonObject, *, label: str) -> Mapping[str, Action]:
        chosen = _choose_first_object(
            binding,
            ("applications", "apps", "proc_map"),
            label=label,
        )
        if chosen is None:
            return {}

        app_label, raw_apps = chosen
        result: dict[str, Action] = {}
        for app_name, app_action in raw_apps.items():
            if not app_name.strip():
                raise ConfigError(
                    f"{label}.{app_label} contains an empty application name"
                )
            result[app_name.casefold()] = Action.from_raw(
                app_action,
                label=f"{label}.{app_label}.{app_name}",
            )
        return result


@dataclass(frozen=True, kw_only=True)
class FrontApp:
    name: str = ""
    bundle: str = ""

    def match_keys(self) -> tuple[str, ...]:
        values = [
            self.name.casefold(),
            self.bundle.casefold(),
            Path(self.name).stem.casefold() if self.name else "",
        ]
        return tuple(value for value in dict.fromkeys(values) if value)

    def display(self) -> str:
        if self.name and self.bundle:
            return f"{self.name} ({self.bundle})"
        return self.name or self.bundle or "unknown"


@dataclass(frozen=True, kw_only=True)
class Config:
    modes: Mapping[str, Mode]
    bindings: tuple[Binding, ...]
    blacklist: frozenset[str]
    shell: str | None
    hotload: bool
    source_files: tuple[Path, ...]

    @property
    def uses_app_state(self) -> bool:
        return bool(self.blacklist) or any(
            binding.applications for binding in self.bindings
        )

    def mode(self, name: str) -> Mode:
        if mode := self.modes.get(name):
            return mode
        raise ConfigError(f"unknown mode {name!r}")

    def find_binding(
        self,
        *,
        mode_name: str,
        key: str,
        modifiers: set[ModifierName],
    ) -> Binding | None:
        for binding in self.bindings:
            if mode_name in binding.modes and KeyChord.matches(
                binding.chord,
                key=key,
                modifiers=modifiers,
            ):
                return binding
        return None

    def to_json(self) -> JsonObject:
        blacklist = _json_string_list(sorted(self.blacklist))
        modes: JsonObject = {
            name: mode.to_json() for name, mode in sorted(self.modes.items())
        }
        bindings: list[JsonValue] = [binding.to_json() for binding in self.bindings]
        source_files = _json_string_list([str(path) for path in self.source_files])
        return {
            "hotload": self.hotload,
            "shell": self.shell,
            "blacklist": blacklist,
            "modes": modes,
            "bindings": bindings,
            "source_files": source_files,
        }


@dataclass(frozen=True, kw_only=True)
class RawConfig:
    data: JsonObject
    files: tuple[Path, ...]


class ConfigLoader:
    DEFAULT_PATHS: ClassVar[tuple[Path, ...]] = (
        Path(os.environ.get("XDG_CONFIG_HOME", "~/.config")).expanduser()
        / "mkm"
        / "config.json",
        Path("~/.config/mkm/config.json").expanduser(),
        Path("~/.mkm.json").expanduser(),
    )

    @classmethod
    def default_path(cls) -> Path:
        for path in cls.DEFAULT_PATHS:
            if path.exists():
                return path
        return cls.DEFAULT_PATHS[0]

    @classmethod
    def load(cls, path: Path) -> Config:
        loaded = cls._load_raw(path.expanduser(), seen=frozenset())
        return cls._parse(loaded)

    @classmethod
    def _load_raw(cls, path: Path, *, seen: frozenset[Path]) -> RawConfig:
        resolved = path.resolve()
        if resolved in seen:
            chain = " -> ".join(str(item) for item in (*seen, resolved))
            raise ConfigError(f"circular include detected: {chain}")
        if not resolved.exists():
            raise ConfigError(f"config file does not exist: {resolved}")

        try:
            raw = cast(JsonValue, json.loads(resolved.read_text(encoding="utf-8")))
        except JSONDecodeError as error:
            raise ConfigError(
                f"{resolved}:{error.lineno}:{error.colno}: invalid JSON: {error.msg}",
            ) from error

        data = _require_object(raw, label=str(resolved))
        files: list[Path] = [resolved]
        merged: JsonObject = {}

        for include in cls._includes(data, base=resolved.parent):
            loaded = cls._load_raw(include, seen=seen | {resolved})
            merged = cls._merge(merged, loaded.data)
            files.extend(loaded.files)

        merged = cls._merge(merged, data)
        return RawConfig(data=merged, files=tuple(dict.fromkeys(files)))

    @classmethod
    def _parse(cls, loaded: RawConfig) -> Config:
        data = loaded.data
        modes = cls._parse_modes(_optional_object(data, "modes", label="config"))
        bindings = tuple(
            Binding.from_raw(raw, index=index)
            for index, raw in enumerate(
                _optional_sequence(data, "bindings", label="config")
            )
        )
        cls._validate_modes(modes, bindings)
        blacklist = cls._parse_blacklist(data)
        shell = _optional_string(data, "shell", label="config")
        hotload = _optional_bool(data, "hotload", label="config", default=True)
        return Config(
            modes=modes,
            bindings=bindings,
            blacklist=blacklist,
            shell=shell,
            hotload=hotload,
            source_files=loaded.files,
        )

    @classmethod
    def _parse_modes(cls, raw_modes: JsonObject | None) -> Mapping[str, Mode]:
        modes: dict[str, Mode] = {DEFAULT_MODE: Mode(name=DEFAULT_MODE)}
        if raw_modes is None:
            return modes
        for mode_name, raw_mode in raw_modes.items():
            if not mode_name.strip():
                raise ConfigError("mode names must not be empty")
            modes[mode_name] = Mode.from_raw(
                mode_name,
                raw_mode,
                label=f"modes.{mode_name}",
            )
        return modes

    @staticmethod
    def _parse_blacklist(data: JsonObject) -> frozenset[str]:
        raw = data.get("blacklist")
        if raw is None:
            return frozenset()
        if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
            raise ConfigError("config.blacklist must be an array of strings")
        return _casefold_set(cast(list[str], raw), label="config.blacklist")

    @staticmethod
    def _validate_modes(
        modes: Mapping[str, Mode], bindings: tuple[Binding, ...]
    ) -> None:
        for binding in bindings:
            for mode_name in binding.modes:
                if mode_name not in modes:
                    raise ConfigError(
                        f"binding {binding.chord} references unknown mode {mode_name!r}",
                    )
            if binding.action.kind == "mode" and binding.action.value not in modes:
                raise ConfigError(
                    f"binding {binding.chord} switches to unknown mode "
                    f"{binding.action.value!r}",
                )
            for app_action in binding.applications.values():
                if app_action.kind == "mode" and app_action.value not in modes:
                    raise ConfigError(
                        f"binding {binding.chord} switches to unknown mode "
                        f"{app_action.value!r}",
                    )

    @classmethod
    def _includes(cls, data: JsonObject, *, base: Path) -> tuple[Path, ...]:
        raw = data.get("include", data.get("load"))
        if raw is None:
            return ()
        if isinstance(raw, str):
            values = [raw]
        elif isinstance(raw, list) and all(isinstance(item, str) for item in raw):
            values = cast(list[str], raw)
        else:
            raise ConfigError("config.include must be a string or string array")
        return tuple(cls._resolve_include(value, base=base) for value in values)

    @staticmethod
    def _resolve_include(value: str, *, base: Path) -> Path:
        path = Path(value).expanduser()
        return path if path.is_absolute() else base / path

    @classmethod
    def _merge(cls, base: JsonObject, overlay: JsonObject) -> JsonObject:
        merged: JsonObject = dict(base)
        for key, value in overlay.items():
            if key in {"include", "load"}:
                continue
            match key:
                case "modes":
                    merged[key] = cls._merge_dicts(
                        merged.get(key), value, label="modes"
                    )
                case "bindings" | "blacklist":
                    merged[key] = cls._append_lists(merged.get(key), value, label=key)
                case _:
                    merged[key] = value
        return merged

    @staticmethod
    def _merge_dicts(base: JsonValue, overlay: JsonValue, *, label: str) -> JsonObject:
        result: JsonObject = {}
        if base is not None:
            result.update(_require_object(base, label=label))
        result.update(_require_object(overlay, label=label))
        return result

    @staticmethod
    def _append_lists(
        base: JsonValue, overlay: JsonValue, *, label: str
    ) -> list[JsonValue]:
        result: list[JsonValue] = []
        if base is not None:
            if not isinstance(base, list):
                raise ConfigError(f"{label} must be an array")
            result.extend(cast(list[JsonValue], base))
        if not isinstance(overlay, list):
            raise ConfigError(f"{label} must be an array")
        result.extend(cast(list[JsonValue], overlay))
        return result


@dataclass(frozen=True, kw_only=True)
class TriggerContext:
    chord: str
    mode: str
    app: FrontApp

    def environment(self) -> dict[str, str]:
        return {
            "MKM_CHORD": self.chord,
            "MKM_MODE": self.mode,
            "MKM_APP": self.app.name,
            "MKM_APP_BUNDLE": self.app.bundle,
        }


@dataclass(frozen=True, kw_only=True)
class ActionRequest:
    action: Action
    context: TriggerContext
    shell: str | None


class PynputSynthesizer:
    def __init__(self) -> None:
        keyboard = _import_keyboard()
        self._keyboard = keyboard
        self._controller = keyboard.Controller()

    def type_text(self, text: str) -> None:
        self._controller.type(text)

    def tap_chord(self, chord_text: str) -> None:
        chord = KeyChord.parse(chord_text)
        modifiers = [self._to_key(modifier) for modifier in chord.modifiers]
        key = self._to_key(chord.key)
        for modifier in modifiers:
            self._controller.press(modifier)
        try:
            self._controller.press(key)
            self._controller.release(key)
        finally:
            for modifier in reversed(modifiers):
                self._controller.release(modifier)

    def _to_key(self, value: str) -> object:
        if value.startswith("vk:"):
            return self._keyboard.KeyCode.from_vk(int(value[3:]))
        if len(value) == 1:
            return value
        try:
            return getattr(self._keyboard.Key, value)
        except AttributeError as error:
            raise RuntimeDependencyError(
                f"pynput does not expose key {value!r}"
            ) from error


class ActionDispatcher:
    def __init__(self) -> None:
        self._queue: queue.Queue[ActionRequest | None] = queue.Queue()
        self._thread = threading.Thread(
            target=self._run, name="mkm-actions", daemon=True
        )
        self._synthesizer: PynputSynthesizer | None = None
        self._started = False

    def start(self) -> None:
        if not self._started:
            self._started = True
            self._thread.start()

    def stop(self) -> None:
        if self._started:
            self._queue.put(None)
            self._thread.join(timeout=2)

    def enqueue(
        self, action: Action, *, context: TriggerContext, shell: str | None
    ) -> None:
        self._queue.put(ActionRequest(action=action, context=context, shell=shell))

    def _run(self) -> None:
        while True:
            request = self._queue.get()
            if request is None:
                return
            try:
                self._execute(request)
            except (ConfigError, RuntimeDependencyError, OSError, ValueError):
                LOGGER.exception("failed to execute %s action", request.action.kind)

    def _execute(self, request: ActionRequest) -> None:
        action = request.action
        match action.kind:
            case "command":
                self._execute_command(request)
            case "key":
                self._synth().tap_chord(action.value)
            case "text":
                self._synth().type_text(action.value)
            case "mode" | "none":
                return
            case _ as unreachable:  # pyright: ignore[reportUnnecessaryComparison]
                assert_never(unreachable)

    def _execute_command(self, request: ActionRequest) -> None:
        shell = request.shell or os.environ.get("SHELL") or "/bin/bash"
        env = os.environ.copy()
        env.update(request.context.environment())
        subprocess.Popen(  # noqa: S602 - executes user-configured shell commands.
            request.action.value,
            executable=shell,
            shell=True,
            env=env,
            start_new_session=True,
        )

    def _synth(self) -> PynputSynthesizer:
        if self._synthesizer is None:
            self._synthesizer = PynputSynthesizer()
        return self._synthesizer


class ActiveApplicationProvider:
    POLL_SECONDS: ClassVar[float] = 0.25

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._current = FrontApp()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self, *, enabled: bool) -> None:
        if not enabled:
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        with self._lock:
            self._current = self._resolve_once()
        self._thread = threading.Thread(
            target=self._run, name="mkm-front-app", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1)

    def current(self) -> FrontApp:
        with self._lock:
            return self._current

    def _run(self) -> None:
        while not self._stop.is_set():
            app = self._resolve_once()
            with self._lock:
                self._current = app
            self._stop.wait(self.POLL_SECONDS)

    def _resolve_once(self) -> FrontApp:
        if app := self._resolve_with_appkit():
            return app
        if app := self._resolve_with_osascript():
            return app
        return FrontApp()

    @staticmethod
    def _resolve_with_appkit() -> FrontApp | None:
        try:
            appkit = importlib.import_module("AppKit")
            workspace = cast(Any, appkit).NSWorkspace.sharedWorkspace()
            front = workspace.frontmostApplication()
        except (ImportError, AttributeError):
            return None
        if front is None:
            return None
        name = str(front.localizedName() or "")
        bundle = str(front.bundleIdentifier() or "")
        return FrontApp(name=name, bundle=bundle)

    @staticmethod
    def _resolve_with_osascript() -> FrontApp | None:
        try:
            completed = subprocess.run(
                [
                    "osascript",
                    "-e",
                    'tell application "System Events" to get name of first '
                    "application process whose frontmost is true",
                ],
                check=False,
                capture_output=True,
                text=True,
                timeout=1,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        name = completed.stdout.strip()
        return FrontApp(name=name) if completed.returncode == 0 and name else None


@dataclass(frozen=True, kw_only=True)
class FileSnapshot:
    mtimes: Mapping[Path, int | None]

    @classmethod
    def capture(cls, paths: Sequence[Path]) -> FileSnapshot:
        return cls(mtimes={path: cls._mtime(path) for path in paths})

    def changed(self) -> bool:
        return any(self._mtime(path) != mtime for path, mtime in self.mtimes.items())

    @staticmethod
    def _mtime(path: Path) -> int | None:
        try:
            return path.stat().st_mtime_ns
        except OSError:
            return None


@dataclass(frozen=True, kw_only=True)
class PidFile:
    path: Path

    @classmethod
    def default(cls) -> PidFile:
        user = os.environ.get("USER") or str(os.getuid())
        return cls(path=Path(f"/tmp/mkm_{user}.pid"))  # noqa: S108

    def read(self) -> int | None:
        try:
            raw = self.path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        try:
            return int(raw)
        except ValueError:
            return None

    def ensure_available(self) -> None:
        if (pid := self.read()) is not None and self.is_alive(pid):
            raise RuntimeError(f"mkm is already running with pid {pid}")

    def write(self) -> None:
        self.path.write_text(f"{os.getpid()}\n", encoding="utf-8")

    def remove_if_current(self) -> None:
        if self.read() == os.getpid():
            try:
                self.path.unlink()
            except OSError:
                LOGGER.debug("failed to remove pid file %s", self.path, exc_info=True)

    @staticmethod
    def is_alive(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    def signal_reload(self) -> None:
        pid = self.read()
        if pid is None:
            raise RuntimeError(f"no pid found in {self.path}")
        if not self.is_alive(pid):
            raise RuntimeError(f"process {pid} from {self.path} is not running")
        os.kill(pid, signal.SIGHUP)


class MkmDaemon:
    LOOP_SECONDS: ClassVar[float] = 0.2

    def __init__(self, *, config_path: Path, no_hotload: bool) -> None:
        self._config_path = config_path
        self._no_hotload = no_hotload
        self._lock = threading.RLock()
        self._config = ConfigLoader.load(config_path)
        self._current_mode = DEFAULT_MODE
        self._pressed_modifiers: set[ModifierName] = set()
        self._pressed_keys: set[str] = set()
        self._suppressed_releases: set[str] = set()
        self._consume_current_event = False
        self._reload_requested = threading.Event()
        self._stop_requested = threading.Event()
        self._dispatcher = ActionDispatcher()
        self._apps = ActiveApplicationProvider()
        self._snapshot = FileSnapshot.capture(self._config.source_files)

    def run(self) -> int:
        keyboard = _import_keyboard()
        self._dispatcher.start()
        self._apps.start(enabled=self._config.uses_app_state)
        self._install_signal_handlers()
        self._enter_mode(DEFAULT_MODE, app=self._apps.current())
        listener = keyboard.Listener(
            on_press=self._on_press,
            on_release=self._on_release,
            suppress=False,
            darwin_intercept=self._intercept,
        )
        listener.start()
        listener.wait()
        LOGGER.info("mkm listening with %d bindings", len(self._config.bindings))
        try:
            while not self._stop_requested.is_set() and listener.running:
                self._maybe_reload()
                self._stop_requested.wait(self.LOOP_SECONDS)
        except KeyboardInterrupt:
            LOGGER.info("stopping after keyboard interrupt")
        finally:
            listener.stop()
            listener.join(timeout=2)
            self._apps.stop()
            self._dispatcher.stop()
        return 0

    def _on_press(self, key: object, injected: object = None) -> None:
        with self._lock:
            self._consume_current_event = False
            if injected is True:
                return
            key_name = KeyChord.from_event_key(key)
            if key_name is None:
                return
            if modifier := KeyChord.modifier_from_event_name(key_name):
                self._pressed_modifiers.add(modifier)
                return

            repeated = key_name in self._pressed_keys
            self._pressed_keys.add(key_name)
            consume = self._handle_key_press(key_name, repeated=repeated)
            self._consume_current_event = consume
            if consume:
                self._suppressed_releases.add(key_name)

    def _on_release(self, key: object, injected: object = None) -> None:
        with self._lock:
            self._consume_current_event = False
            if injected is True:
                return
            key_name = KeyChord.from_event_key(key)
            if key_name is None:
                return
            if modifier := KeyChord.modifier_from_event_name(key_name):
                self._pressed_modifiers.discard(modifier)
                return

            self._pressed_keys.discard(key_name)
            if key_name in self._suppressed_releases:
                self._suppressed_releases.remove(key_name)
                self._consume_current_event = True

    def _intercept(self, _event_type: object, event: object) -> object | None:
        with self._lock:
            consume = self._consume_current_event
            self._consume_current_event = False
        return None if consume else event

    def _handle_key_press(self, key_name: str, *, repeated: bool) -> bool:
        config = self._config
        mode = config.mode(self._current_mode)
        front_app = self._apps.current() if config.uses_app_state else FrontApp()

        if self._is_blacklisted(config, front_app):
            return False

        binding = config.find_binding(
            mode_name=self._current_mode,
            key=key_name,
            modifiers=self._pressed_modifiers,
        )
        if binding is None:
            return mode.capture

        action = binding.resolve(front_app)
        if action is None:
            return mode.capture
        if repeated and not binding.repeat:
            return not action.passthrough

        context = TriggerContext(
            chord=str(binding.chord),
            mode=self._current_mode,
            app=front_app,
        )
        self._perform(action, context=context)
        return not action.passthrough

    def _perform(self, action: Action, *, context: TriggerContext) -> None:
        match action.kind:
            case "mode":
                self._enter_mode(action.value, app=context.app)
            case "command" | "key" | "text":
                self._dispatcher.enqueue(
                    action, context=context, shell=self._config.shell
                )
            case "none":
                return
            case _ as unreachable:  # pyright: ignore[reportUnnecessaryComparison]
                assert_never(unreachable)

    def _enter_mode(self, mode_name: str, *, app: FrontApp) -> None:
        self._config.mode(mode_name)
        self._current_mode = mode_name
        mode = self._config.mode(mode_name)
        LOGGER.debug("entered mode %s", mode_name)
        if mode.on_enter.kind == "command":
            self._dispatcher.enqueue(
                mode.on_enter,
                context=TriggerContext(chord="", mode=mode_name, app=app),
                shell=self._config.shell,
            )

    def _maybe_reload(self) -> None:
        if self._reload_requested.is_set():
            self._reload_requested.clear()
            self._reload_config(reason="signal")
            return

        hotload = self._config.hotload and not self._no_hotload
        if hotload and self._snapshot.changed():
            self._reload_config(reason="file change")

    def _reload_config(self, *, reason: str) -> None:
        try:
            config = ConfigLoader.load(self._config_path)
        except ConfigError:
            LOGGER.exception("keeping old config after failed reload")
            self._snapshot = FileSnapshot.capture(self._config.source_files)
            return

        with self._lock:
            self._config = config
            if self._current_mode not in self._config.modes:
                self._current_mode = DEFAULT_MODE
            self._snapshot = FileSnapshot.capture(config.source_files)
        self._apps.start(enabled=config.uses_app_state)
        LOGGER.info(
            "reloaded config after %s: %d bindings", reason, len(config.bindings)
        )

    def _install_signal_handlers(self) -> None:
        def reload_handler(_signum: int, _frame: FrameType | None) -> None:
            self._reload_requested.set()

        def stop_handler(_signum: int, _frame: FrameType | None) -> None:
            self._stop_requested.set()

        signal.signal(signal.SIGHUP, reload_handler)
        signal.signal(signal.SIGTERM, stop_handler)
        signal.signal(signal.SIGINT, stop_handler)

    @staticmethod
    def _is_blacklisted(config: Config, front_app: FrontApp) -> bool:
        return any(
            candidate in config.blacklist for candidate in front_app.match_keys()
        )


class Observer:
    def __init__(self) -> None:
        self._modifiers: set[ModifierName] = set()

    def run(self) -> int:
        keyboard = _import_keyboard()
        listener = keyboard.Listener(
            on_press=self._on_press,
            on_release=self._on_release,
            suppress=False,
        )
        listener.start()
        listener.wait()
        try:
            listener.join()
        except KeyboardInterrupt:
            listener.stop()
        return 0

    def _on_press(self, key: object, injected: object = None) -> None:
        key_name = KeyChord.from_event_key(key) or "unknown"
        if modifier := KeyChord.modifier_from_event_name(key_name):
            self._modifiers.add(modifier)
        self._print("down", key_name, injected=injected is True)

    def _on_release(self, key: object, injected: object = None) -> None:
        key_name = KeyChord.from_event_key(key) or "unknown"
        self._print("up", key_name, injected=injected is True)
        if modifier := KeyChord.modifier_from_event_name(key_name):
            self._modifiers.discard(modifier)

    def _print(self, direction: str, key_name: str, *, injected: bool) -> None:
        chord = KeyChord(
            modifiers=KeyChord.order_modifiers(self._modifiers),
            key=key_name,
        )
        injected_text = " injected" if injected else ""
        print(f"{direction:4} {chord}{injected_text}", flush=True)


def _import_keyboard() -> ModuleType:
    try:
        return importlib.import_module("pynput.keyboard")
    except ImportError as first_error:
        local_lib = Path(__file__).resolve().parent / "pynput" / "lib"
        if local_lib.exists() and str(local_lib) not in sys.path:
            sys.path.insert(0, str(local_lib))
            try:
                return importlib.import_module("pynput.keyboard")
            except ImportError as second_error:
                raise RuntimeDependencyError(
                    "pynput was found locally, but one of its platform runtime "
                    "dependencies is missing.",
                ) from second_error
        raise RuntimeDependencyError(
            "pynput is required at runtime. Install it in the Python environment "
            "used to run mkm.",
        ) from first_error


def _configure_logging(*, verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _print_config_summary(config: Config, *, config_path: Path) -> None:
    source_count = len(config.source_files)
    app_state = "yes" if config.uses_app_state else "no"
    print(f"config: {config_path}")
    print(f"sources: {source_count}")
    print(f"modes: {len(config.modes)}")
    print(f"bindings: {len(config.bindings)}")
    print(f"blacklist entries: {len(config.blacklist)}")
    print(f"uses active app: {app_state}")


def _default_config_path(config: Path | None) -> Path:
    return config.expanduser() if config is not None else ConfigLoader.default_path()


@dataclass(frozen=True, kw_only=True)
class Args:
    config: Path | None = None
    observe: bool = False
    reload: bool = False
    no_hotload: bool = False
    key: str | None = None
    text: str | None = None
    validate: bool = False
    dump_config: bool = False
    pid_file: Path | None = None
    verbose: bool = False
    version: bool = False

    def main(self) -> int:
        _configure_logging(verbose=self.verbose)
        try:
            return self._main()
        except (ConfigError, RuntimeDependencyError, RuntimeError) as error:
            print(f"mkm: {error}", file=sys.stderr)
            return 1

    def _main(self) -> int:
        if self.version:
            print(VERSION)
            return 0

        if self.observe:
            return Observer().run()

        if self.key is not None:
            PynputSynthesizer().tap_chord(self.key)
            return 0

        if self.text is not None:
            PynputSynthesizer().type_text(self.text)
            return 0

        config_path = _default_config_path(self.config)

        if self.reload:
            self._pid_file().signal_reload()
            return 0

        config = ConfigLoader.load(config_path)
        if self.dump_config:
            print(json.dumps(config.to_json(), indent=2, sort_keys=True))
            return 0
        if self.validate:
            _print_config_summary(config, config_path=config_path)
            return 0

        pid_file = self._pid_file()
        pid_file.ensure_available()
        pid_file.write()
        try:
            return MkmDaemon(config_path=config_path, no_hotload=self.no_hotload).run()
        finally:
            pid_file.remove_if_current()

    def _pid_file(self) -> PidFile:
        return (
            PidFile(path=self.pid_file.expanduser())
            if self.pid_file
            else PidFile.default()
        )


def cli(
    *,
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Path to mkm JSON config."),
    ] = None,
    observe: Annotated[
        bool,
        typer.Option(
            "--observe", "-o", help="Print incoming key events and exit on Ctrl+C."
        ),
    ] = False,
    reload: Annotated[
        bool,
        typer.Option(
            "--reload", "-r", help="Signal the running daemon to reload config."
        ),
    ] = False,
    no_hotload: Annotated[
        bool,
        typer.Option("--no-hotload", "-h", help="Disable config file hotloading."),
    ] = False,
    key: Annotated[
        str | None,
        typer.Option("--key", "-k", help="Synthesize one key chord and exit."),
    ] = None,
    text: Annotated[
        str | None,
        typer.Option("--text", "-t", help="Synthesize text and exit."),
    ] = None,
    validate: Annotated[
        bool,
        typer.Option("--validate", help="Validate config and exit."),
    ] = False,
    dump_config: Annotated[
        bool,
        typer.Option("--dump-config", help="Print normalized config JSON and exit."),
    ] = False,
    pid_file: Annotated[
        Path | None,
        typer.Option("--pid-file", help="Override pid file path."),
    ] = None,
    verbose: Annotated[
        bool,
        typer.Option("--verbose", "-V", help="Enable debug logging."),
    ] = False,
    version: Annotated[
        bool,
        typer.Option("--version", "-v", help="Print version and exit."),
    ] = False,
) -> None:
    args = Args(
        config=config,
        observe=observe,
        reload=reload,
        no_hotload=no_hotload,
        key=key,
        text=text,
        validate=validate,
        dump_config=dump_config,
        pid_file=pid_file,
        verbose=verbose,
        version=version,
    )
    raise typer.Exit(args.main())


if __name__ == "__main__":
    typer.run(cli)
