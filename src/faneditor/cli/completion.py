"""Shell tab-completion for fanedit.

The shell scripts are tiny: they call the hidden ``fanedit __complete <words…>`` command,
which walks the real argparse parser. Completion therefore always matches the commands that
exist, and profile names come live from the running service.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable

FILES = "__files__"  # tells the shell script to fall back to file-name completion

# Arguments (by dest) whose values are profile names.
PROFILE_ARGS = {"name", "old", "profile", "ac", "battery", "copy_from"}
# Commands whose positional "name" is not a profile.
NOT_PROFILE_NAME = {("service",), ("profile", "new"), ("profile", "rename_new")}
FILE_ARGS = {"file", "json"}


def _subparsers(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    return {}


def _profiles(client_factory: Callable) -> list[str]:
    client = client_factory()
    if client is None:
        return []
    try:
        return [p["name"] for p in client.config().get("profiles", [])]
    except Exception:
        return []


def _values(action: argparse.Action, path: tuple[str, ...], client_factory) -> list[str]:
    if action.choices:
        return [str(c) for c in action.choices]
    if action.dest == "mode" and path == ("power", "set"):
        return ["quiet", "balanced", "performance", "default"]
    if action.dest in FILE_ARGS:
        return [FILES]
    if action.dest in PROFILE_ARGS and path[:1] != ("service",) and path != ("profile", "new"):
        return _profiles(client_factory)
    return []


def complete(
    parser: argparse.ArgumentParser, words: list[str], client_factory: Callable
) -> list[str]:
    """Candidates for the last word in ``words`` (the one being typed, possibly empty)."""
    if not words:
        words = [""]
    *done, current = words
    path: tuple[str, ...] = ()
    positional_index = 0
    expecting: argparse.Action | None = None

    for word in done:
        subs = _subparsers(parser)
        if expecting is not None:
            expecting = None
            continue
        if word.startswith("-"):
            opt = parser._option_string_actions.get(word)
            if opt is not None and opt.nargs != 0:
                expecting = opt
            continue
        if word in subs:
            parser = subs[word]
            path = (*path, word)
            positional_index = 0
            continue
        positional_index += 1

    if expecting is not None:
        values = _values(expecting, path, client_factory)
        return _filter(values, current)

    if current.startswith("-"):
        options = [
            s for a in parser._actions for s in a.option_strings if a.help != argparse.SUPPRESS
        ]
        return _filter(options, current)

    subs = _subparsers(parser)
    if subs:
        return _filter([s for s in subs if not s.startswith("_")], current)

    positionals = [a for a in parser._actions if not a.option_strings]
    if positional_index < len(positionals):
        action = positionals[positional_index]
        if path == ("profile", "rename") and action.dest == "new":
            return []
        return _filter(_values(action, path, client_factory), current)
    return []


def _filter(values: list[str], prefix: str) -> list[str]:
    if values == [FILES]:
        return values
    return [v for v in values if v.startswith(prefix)]


BASH = r"""# fanedit bash completion
_fanedit() {
    local cur="${COMP_WORDS[COMP_CWORD]}"
    local IFS=$'\n'
    local out
    out=$(fanedit __complete "${COMP_WORDS[@]:1:COMP_CWORD}" 2>/dev/null)
    if [[ "$out" == "__files__" ]]; then
        COMPREPLY=($(compgen -f -- "$cur"))
    else
        COMPREPLY=($(compgen -W "$out" -- "$cur"))
        # Profile names may contain spaces: quote them.
        local i
        for i in "${!COMPREPLY[@]}"; do
            COMPREPLY[$i]=$(printf '%q' "${COMPREPLY[$i]}")
        done
    fi
}
complete -F _fanedit fanedit
"""

ZSH = r"""#compdef fanedit
# fanedit zsh completion
_fanedit() {
    local -a candidates
    candidates=("${(@f)$(fanedit __complete ${words[2,CURRENT]} 2>/dev/null)}")
    if [[ "${candidates[1]}" == "__files__" ]]; then
        _files
    else
        compadd -- ${candidates}
    fi
}
_fanedit "$@"
"""

FISH = r"""# fanedit fish completion
function __fanedit_complete
    set -l words (commandline -opc)[2..-1] (commandline -ct)
    set -l out (fanedit __complete $words 2>/dev/null)
    if test "$out" = "__files__"
        __fish_complete_path (commandline -ct)
    else
        printf '%s\n' $out
    end
end
complete -c fanedit -f -a '(__fanedit_complete)'
"""

SCRIPTS = {"bash": BASH, "zsh": ZSH, "fish": FISH}
