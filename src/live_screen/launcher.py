"""Start installed apps from their desktop entries. Never runs arbitrary commands."""

import configparser
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class App:
    id: str
    name: str
    generic: str
    command: tuple[str, ...]
    cwd: str | None = None


def _folders() -> list[Path]:
    home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    shared = os.environ.get("XDG_DATA_DIRS")
    if not shared:  # desktops normally list the snap and flatpak folders themselves
        shared = "/usr/local/share:/usr/share:/var/lib/snapd/desktop:/var/lib/flatpak/exports/share"
    roots = [home, *map(Path, shared.split(":"))]
    return [root / "applications" for root in roots]


def installed() -> list[App]:
    found: dict[str, App] = {}
    seen: set[str] = set()  # includes hidden entries, which must still hide later ones
    for folder in _folders():
        for path in sorted(folder.glob("**/*.desktop")):
            app_id = path.relative_to(folder).as_posix().replace("/", "-")[:-8]
            if app_id in seen:
                continue  # an earlier folder wins, as in the desktop spec
            seen.add(app_id)
            app = _read(path, app_id, path)
            if app:
                found[app_id] = app
    return list(found.values())


def _read(path: Path, app_id: str, entry_path: Path | None = None) -> App | None:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read(path, encoding="utf-8")
        entry = parser["Desktop Entry"]
    except (configparser.Error, OSError, UnicodeDecodeError, KeyError):
        return None
    hidden = "true" in (entry.get("NoDisplay", "").lower(), entry.get("Hidden", "").lower())
    if entry.get("Type") != "Application" or hidden or "Terminal" in entry and (
        entry["Terminal"].lower() == "true"
    ):
        return None
    try:
        words = shlex.split(entry.get("Exec", ""))
    except ValueError:
        return None
    command = _expand(words, entry, entry_path)
    if not command or not entry.get("Name"):
        return None
    desktops = set(filter(None, os.environ.get("XDG_CURRENT_DESKTOP", "").split(":")))
    if desktops and (
        "OnlyShowIn" in entry and not desktops & set(entry["OnlyShowIn"].split(";"))
        or desktops & set(entry.get("NotShowIn", "").split(";"))
    ):
        return None
    folder = entry.get("Path")
    cwd = folder if folder and Path(folder).is_dir() else None
    program = command[0]
    if "/" in program:
        program = os.path.join(cwd or "", program)
    # Removed programs can leave their entry behind.
    if not all(shutil.which(c) for c in (program, entry.get("TryExec") or program)):
        return None
    return App(app_id, entry["Name"], entry.get("GenericName", ""), tuple(command), cwd)


FILE_CODES = set("fFuUdDnNvm")  # files and URLs: we start the app without any


def _expand(words: list[str], entry, entry_path: Path | None) -> list[str]:
    """Fill in Exec field codes: %c name, %k file, %i icon; drop file arguments."""
    out = []
    for word in words:
        if word == "%i":
            if entry.get("Icon"):
                out += ["--icon", entry["Icon"]]
            continue

        def code(match: re.Match) -> str:
            c = match.group(1)
            return {"%": "%", "c": entry.get("Name", ""), "k": str(entry_path or "")}.get(c, "")

        text = re.sub(r"%(.)", code, word)  # one pass, so %% stays a literal %
        only_a_dropped_code = re.fullmatch(r"%[a-zA-Z]", word) and word[1] in FILE_CODES
        if text or not only_a_dropped_code:
            out.append(text)
    return out


def _names(apps: list[App]) -> list[str]:
    """Names to choose from, with the id where the name alone is not enough."""
    names = [a.name for a in apps]
    return sorted(a.name if names.count(a.name) == 1 else f"{a.name} ({a.id})" for a in apps)


def find(apps: list[App], query: str, tell: bool = True) -> App:
    """The one app that is meant. If none is, the error lists them, unless not to `tell`."""
    query = query.strip().lower()
    if not query:
        raise ValueError("Say which app, for example Brave or gedit.")
    exact = [a for a in apps if query in (a.name.lower(), a.id.lower())]
    loose = [
        a for a in apps if query in a.name.lower() or query in a.id.lower()
        or query in a.generic.lower()
    ]  # fmt: skip
    matches = exact or loose
    if not matches:
        there_is = f" There is: {', '.join(_names(apps))}." if tell else ""
        raise ValueError(f"No installed app matches {query!r}.{there_is}")
    if len(matches) > 1:
        names = ", ".join(_names(matches)[:10])
        raise ValueError(f"More than one app matches {query!r}: {names}. Use the exact name or id.")
    return matches[0]


def launch(app: App) -> None:
    subprocess.Popen(
        app.command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=app.cwd,
        start_new_session=True,  # keep running if live-screen stops
    )
