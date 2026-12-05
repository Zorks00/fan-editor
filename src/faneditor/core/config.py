"""Load and save the config file (TOML).

The daemon owns the system config at ``/etc/fan-editor/config.toml``. Files are written
atomically (write to a temp file, then rename), so a crash or power cut never leaves a
half-written config behind.

Python's standard library can read TOML (``tomllib``) but not write it, so this module has a
small writer for the shapes our config uses. That keeps the root daemon free of
third-party dependencies.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from faneditor.core.models import Config, ConfigError, config_from_dict, config_to_dict
from faneditor.core.presets import default_config

SYSTEM_CONFIG_PATH = Path("/etc/fan-editor/config.toml")
HEADER = (
    "# Fan Editor configuration.\n"
    "# Managed by faneditord. You can edit it by hand; restart the daemon afterwards.\n"
    "# Fan curves are [temperature °C, fan %] pairs, 8 per fan.\n"
)
_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")


def load(path: Path = SYSTEM_CONFIG_PATH) -> Config:
    """Read the config. A missing file gives the default config; a broken one raises."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return default_config()
    except OSError as e:
        raise ConfigError(f"can't read {path}: {e.strerror}") from e
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise ConfigError(f"{path} is not valid TOML: {e}") from e
    return config_from_dict(data)


def save(config: Config, path: Path = SYSTEM_CONFIG_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = HEADER + "\n" + dumps(config_to_dict(config))
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# --------------------------------------------------------------------------- TOML writer


def _key(k: str) -> str:
    return k if _BARE_KEY.match(k) else json.dumps(k, ensure_ascii=False)


def _value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int | float):
        return repr(v)
    if isinstance(v, str):
        # JSON string escapes (\" \\ \n \uXXXX ...) are all valid TOML basic-string escapes.
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list | tuple):
        return "[" + ", ".join(_value(x) for x in v) + "]"
    raise TypeError(f"can't write {type(v).__name__} to TOML")


def _is_table_array(v: Any) -> bool:
    return isinstance(v, list) and bool(v) and all(isinstance(x, Mapping) for x in v)


def _emit(table: Mapping[str, Any], prefix: str, out: list[str]) -> None:
    scalars = {
        k: v for k, v in table.items() if not isinstance(v, Mapping) and not _is_table_array(v)
    }
    for k, v in scalars.items():
        out.append(f"{_key(k)} = {_value(v)}")
    for k, v in table.items():
        name = f"{prefix}.{_key(k)}" if prefix else _key(k)
        if isinstance(v, Mapping):
            out.append("")
            out.append(f"[{name}]")
            _emit(v, name, out)
        elif _is_table_array(v):
            for item in v:
                out.append("")
                out.append(f"[[{name}]]")
                _emit(item, name, out)


def dumps(data: Mapping[str, Any]) -> str:
    out: list[str] = []
    _emit(data, "", out)
    return "\n".join(out).lstrip("\n") + "\n"
