"""Hub zones: named sets of hub airports, each with its rules for the search.

Bermuda reads the built-in zones from ``zones.json`` in the package. A user file can add zones,
or replace a built-in zone with a zone of the same name. Bermuda looks for the user file here:

1. the path in the environment variable ``BERMUDA_ZONES``;
2. else ``$XDG_CONFIG_HOME/bermuda/zones.json``;
3. else ``~/.config/bermuda/zones.json``.

The two files have the same JSON format. Example of a user file::

    {
      "zones": {
        "asia": {
          "title": "South-East Asia",
          "description": "Hubs for trips in Asia.",
          "include": ["gulf"],
          "rules": {"min_connection": 240, "long_haul": true},
          "hubs": [["BKK", "Bangkok", "TH"], ["KUL", "Kuala Lumpur", "MY"]]
        }
      },
      "countries": {"TH": "Thailand", "MY": "Malaysia"}
    }

The keys of a zone are:

* ``title`` and ``description``: text for persons.
* ``hubs``: the hub airports, each as ``[code, city, country]``. The order is the search order.
* ``include``: the names of other zones. Their hubs come after the hubs of this zone.
* ``countries``: the country codes that ``--via`` accepts. The default is the countries of the hubs.
* ``rules``: ``no_dest_country`` (default true), ``open_via`` (default false),
  ``min_connection`` in minutes (default 150) and ``long_haul`` (default false).
* ``notes``: text for persons. Bermuda ignores it.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any

DEFAULT_ZONE = "schengen"
DEFAULT_MIN_CONNECTION = 150  # Minutes. The value for a zone without the rule min_connection.

_NAME = re.compile(r"[a-z][a-z0-9-]{0,31}")
_CODE = re.compile(r"[A-Z]{3}")
_COUNTRY = re.compile(r"[A-Z]{2}")
_ZONE_KEYS = {"title", "description", "notes", "hubs", "include", "countries", "rules"}
_RULES: dict[str, type] = {"no_dest_country": bool, "open_via": bool, "min_connection": int, "long_haul": bool}


class ZoneError(ValueError):
    """The zone data is not valid, or Bermuda does not know the zone. Bermuda shows the message to the user."""


@dataclass(frozen=True, eq=False)
class Zone:
    name: str
    title: str
    description: str
    hubs: dict[str, tuple[str, str]]  # Airport code -> (city, country code), in the search order.
    sections: tuple[tuple[str, tuple[str, ...]], ...]  # (title, airport codes): the sections of the GUI hub list.
    countries: frozenset[str]  # The country codes that --via accepts, if open_via is false.
    no_dest_country: bool = True  # No hub in the country of the destination. --allow-dest-country removes this rule.
    open_via: bool = False  # --via accepts all airport codes and all country codes that Bermuda knows.
    min_connection: int = DEFAULT_MIN_CONNECTION  # The default minimum time between two separate tickets, in minutes.
    long_haul: bool = False  # Show the caution for long-haul self-transfers.
    source: str = "built-in"


@dataclass(frozen=True, eq=False)
class ZoneData:
    zones: dict[str, Zone]  # In the order of the files: the built-in zones first.
    countries: dict[str, str]  # Country names from the "countries" key of the files.
    hubs: dict[str, tuple[str, str]]  # All hub airports of all zones.
    user_file: Path | None  # The user file, if Bermuda used one.


def user_zones_path() -> Path:
    """Return the location of the user file. The file does not have to exist."""
    if env := os.environ.get("BERMUDA_ZONES"):
        return Path(env).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "bermuda" / "zones.json"


def load() -> ZoneData:
    """Return the built-in zones and the zones of the user file. Raise ZoneError if the user file is not valid.

    Bermuda reads the user file again when it changes. Thus a running GUI uses the new zones.
    """
    path = user_zones_path()
    try:
        stat = path.stat()
    except OSError:
        return builtin()
    return _with_user_file(str(path), stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=1)
def builtin() -> ZoneData:
    """Return only the built-in zones."""
    return _combine(None, None)


def get_zone(name: str) -> Zone:
    data = load()
    key = name.strip().lower()
    if key not in data.zones:
        raise ZoneError(f"Bermuda knows no zone {name!r}. The zones are: {', '.join(data.zones)}")
    return data.zones[key]


def known_hubs() -> dict[str, tuple[str, str]]:
    """Return all hub airports of all zones. If the user file is not valid, use only the built-in zones."""
    try:
        return load().hubs
    except ZoneError:
        return builtin().hubs


def caution(zone: Zone) -> str | None:
    """Return the caution for a zone that is not the default zone. Return None for the default zone."""
    if zone.name == DEFAULT_ZONE:
        return None
    text = (
        'With this zone, Google more often shows its limit of 100 results and the "Verifying…" bot check. '
        "The search is slower, and it can stop before the end. Use fewer dates or fewer hubs."
    )
    if zone.long_haul:
        text += (
            f" Long flights can have long delays. Thus the default minimum connection is {zone.min_connection} "
            "minutes. With separate tickets, you usually go through passport control at the hub. Make sure that "
            "you can enter that country."
        )
    return text


# --------------------------------------------------------------------------- read and check the files


@lru_cache(maxsize=1)
def _builtin_doc() -> dict[str, Any]:
    text = resources.files("bermuda").joinpath("zones.json").read_text(encoding="utf-8")
    return _parse(text, "the built-in zones.json")


@lru_cache(maxsize=4)
def _with_user_file(path: str, mtime_ns: int, size: int) -> ZoneData:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ZoneError(f"{path}: Bermuda cannot read the zone file ({exc})") from None
    return _combine(_parse(text, path), Path(path))


def _parse(text: str, where: str) -> dict[str, Any]:
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ZoneError(f"{where}: the zone file is not valid JSON ({exc})") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("zones"), dict):
        raise ZoneError(f'{where}: the zone file must contain a JSON object with the key "zones"')
    if unknown := set(doc) - {"format", "zones", "countries"}:
        raise ZoneError(f"{where}: unknown keys {', '.join(sorted(unknown))}")
    countries = doc.get("countries", {})
    if not isinstance(countries, dict) or not all(
        _COUNTRY.fullmatch(k) and isinstance(v, str) for k, v in countries.items()
    ):
        raise ZoneError(f'{where}: "countries" must give a name for each 2-letter country code')
    for name, raw in doc["zones"].items():
        _check_zone(name, raw, where)
    return doc


def _check_zone(name: str, raw: Any, where: str) -> None:
    at = f"{where}: zone {name!r}"
    if not _NAME.fullmatch(name):
        raise ZoneError(f"{at}: use lower-case letters, digits and hyphens in a zone name (a maximum of 32)")
    if not isinstance(raw, dict):
        raise ZoneError(f"{at}: a zone must be a JSON object")
    if unknown := set(raw) - _ZONE_KEYS:
        raise ZoneError(f"{at}: unknown keys {', '.join(sorted(unknown))}")
    for key in ("title", "description"):
        if not isinstance(raw.get(key, ""), str):
            raise ZoneError(f'{at}: "{key}" must be a text')
    hubs = raw.get("hubs", [])
    if not isinstance(hubs, list):
        raise ZoneError(f'{at}: "hubs" must be a list')
    for hub in hubs:
        ok = isinstance(hub, list) and len(hub) == 3 and all(isinstance(x, str) for x in hub)
        if not ok or not _CODE.fullmatch(hub[0]) or not hub[1].strip() or not _COUNTRY.fullmatch(hub[2]):
            raise ZoneError(
                f'{at}: write each hub as ["code", "city", "country"], for example ["VIE", "Vienna", "AT"], not {hub!r}'
            )
    include = raw.get("include", [])
    if not isinstance(include, list) or not all(isinstance(x, str) for x in include):
        raise ZoneError(f'{at}: "include" must be a list of zone names')
    countries = raw.get("countries", [])
    if not isinstance(countries, list) or not all(isinstance(c, str) and _COUNTRY.fullmatch(c) for c in countries):
        raise ZoneError(f'{at}: "countries" must be a list of 2-letter country codes')
    rules = raw.get("rules", {})
    if not isinstance(rules, dict):
        raise ZoneError(f'{at}: "rules" must be a JSON object')
    for key, value in rules.items():
        kind = _RULES.get(key)
        if kind is None:
            raise ZoneError(f"{at}: unknown rule {key!r}. The rules are: {', '.join(_RULES)}")
        if type(value) is not kind:  # Not isinstance: True is also an int.
            raise ZoneError(f"{at}: the rule {key!r} must be {'true or false' if kind is bool else 'a whole number'}")
    if not 0 <= rules.get("min_connection", 0) <= 24 * 60:
        raise ZoneError(f"{at}: the rule 'min_connection' must be between 0 and 1440 minutes")
    if not hubs and not include:
        raise ZoneError(f"{at}: the zone has no hubs")


def _combine(user: dict[str, Any] | None, path: Path | None) -> ZoneData:
    builtin_doc = _builtin_doc()
    raw: dict[str, tuple[dict[str, Any], str]] = {
        name: (zone, "built-in") for name, zone in builtin_doc["zones"].items()
    }
    countries = dict(builtin_doc.get("countries", {}))
    if user is not None:
        raw.update({name: (zone, str(path)) for name, zone in user["zones"].items()})
        countries.update(user.get("countries", {}))
    done: dict[str, Zone] = {}
    for name in raw:
        _build(name, raw, done, ())
    zones = {name: done[name] for name in raw}  # The order of the files, not the order of the includes.
    hubs: dict[str, tuple[str, str]] = {}
    for zone in zones.values():
        for code, entry in zone.hubs.items():
            hubs.setdefault(code, entry)
    return ZoneData(zones=zones, countries=countries, hubs=hubs, user_file=path)


def _build(
    name: str, raw: dict[str, tuple[dict[str, Any], str]], done: dict[str, Zone], chain: tuple[str, ...]
) -> Zone:
    if name in done:
        return done[name]
    data, source = raw[name]
    if name in chain:
        raise ZoneError(f"{source}: the zones include each other: {' -> '.join([*chain, name])}")
    title = data.get("title") or name
    own: dict[str, tuple[str, str]] = {}
    for code, city, country in data.get("hubs", []):
        own.setdefault(code, (city.strip(), country))
    hubs = dict(own)
    sections: list[tuple[str, tuple[str, ...]]] = [(title, tuple(own))] if own else []
    countries = {country for _, country in own.values()}
    for other in data.get("include", []):
        if other not in raw:
            raise ZoneError(f"{source}: zone {name!r} includes the zone {other!r}, but Bermuda does not know it")
        part = _build(other, raw, done, (*chain, name))
        for code, entry in part.hubs.items():
            hubs.setdefault(code, entry)
        sections += part.sections
        countries |= part.countries
    seen: set[str] = set()  # Each hub is only in its first section.
    unique = []
    for section_title, codes in sections:
        codes = tuple(c for c in codes if c not in seen)
        seen.update(codes)
        if codes:
            unique.append((section_title, codes))
    rules = data.get("rules", {})
    zone = Zone(
        name=name,
        title=title,
        description=data.get("description", ""),
        hubs=hubs,
        sections=tuple(unique),
        countries=frozenset(data["countries"]) if "countries" in data else frozenset(countries),
        no_dest_country=rules.get("no_dest_country", True),
        open_via=rules.get("open_via", False),
        min_connection=rules.get("min_connection", DEFAULT_MIN_CONNECTION),
        long_haul=rules.get("long_haul", False),
        source=source,
    )
    done[name] = zone
    return zone
