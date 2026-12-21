"""Grouping of profiles for the server list.

build_groups() returns a tree of ProfileGroup nodes:
- source nodes, one per subscription (kind "source"). Title is the host of the
  subscription URL, so a token in the URL path is never shown;
- a manual node for profiles that came without a subscription (kind "manual");
- name nodes: profiles grouped by a repeated part of their names (kind "name");
- an "other" node for the leftovers (kind "other", key "").

Name grouping runs in two passes:
1. Group by the head of the name: the text before the first separator
   ("|", "[", "(", ":", "/" or a spaced dash). Emoji, flags and symbols are
   dropped, and a leading 2-letter Latin country code ("SE", "kz") is ignored.
2. Profiles still alone after pass 1 are grouped by their first word
   ("Netherlands 01", "Netherlands 02" -> "Netherlands"), but only when that
   word is shared with another profile or matches a group from pass 1.

Keys are unique across the whole tree: a nested name group's key is prefixed
with its parent's key. Name keys never contain ":" or "/", so they cannot
collide with source keys ("src:...") or with the nested prefixes.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

from .profile_parser import Profile

KIND_SOURCE = "source"
KIND_MANUAL = "manual"
KIND_NAME = "name"
KIND_OTHER = "other"

CATCH_ALL_KEY = ""
MANUAL_KEY = "src:manual"
_SOURCE_KEY_PREFIX = "src:"

# A separator ends the head of a name. A dash only counts when it is spaced,
# so "Wi-Fi" or "Germany-01" are not cut in two.
_SEPARATOR_RE = re.compile(r"\||\[|\(|:|/|\s[-\u2013\u2014]\s")
_WORD_RE = re.compile(r"[^\W_]+(?:-[^\W_]+)*")


@dataclass
class ProfileGroup:
    key: str
    kind: str
    title: str = ""
    profiles: list[Profile] = field(default_factory=list)
    children: list["ProfileGroup"] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.profiles) + sum(child.total for child in self.children)

    def all_profiles(self) -> list[Profile]:
        """Every profile under this node, nested groups included."""
        result = list(self.profiles)
        for child in self.children:
            result.extend(child.all_profiles())
        return result


# --- name grouping -----------------------------------------------------------


def _words(text: str) -> list[str]:
    """Words of letters and digits. Emoji, flags, punctuation and symbols are
    skipped; a hyphen inside a word ("Wi-Fi") stays part of that word."""
    return _WORD_RE.findall(text)


def _drop_country_code(words: list[str]) -> list[str]:
    if len(words) > 1 and len(words[0]) == 2 and words[0].isascii() and words[0].isalpha():
        return words[1:]
    return words


def _drop_trailing_numbers(words: list[str]) -> list[str]:
    """'Германия #2' and 'Netherlands 01' are the same region as 'Германия' and
    'Netherlands' - a number at the end is a server index, not part of the group."""
    while len(words) > 1 and words[-1].isdigit():
        words = words[:-1]
    return words


def _head_words(name: str) -> list[str]:
    head = _SEPARATOR_RE.split(name, maxsplit=1)[0]
    return _drop_trailing_numbers(_drop_country_code(_words(head)))


def _first_word(name: str) -> list[str]:
    words = _drop_country_code(_words(name))
    return words[:1]


def group_profiles(profiles: list[Profile]) -> list[ProfileGroup]:
    """Group profiles by a repeated part of their names. Groups come in order of
    first appearance; the catch-all group, if any, comes last. If nothing
    repeats, the result is a single catch-all group."""
    assigned: list[str | None] = [None] * len(profiles)
    titles: dict[str, str] = {}

    def run_pass(key_words_for) -> None:
        buckets: dict[str, list[int]] = {}
        for index, profile in enumerate(profiles):
            if assigned[index] is not None:
                continue
            words = key_words_for(profile.name)
            if not words:
                continue
            key = " ".join(words).casefold()
            buckets.setdefault(key, []).append(index)
            titles.setdefault(key, " ".join(words))

        # A key needs two members, unless a group with that key already exists
        # (then a lone profile joins it instead of staying in the catch-all).
        existing_keys = {key for key in assigned if key is not None}
        for key, indexes in buckets.items():
            if len(indexes) >= 2 or key in existing_keys:
                for index in indexes:
                    assigned[index] = key

    run_pass(_head_words)
    run_pass(_first_word)

    groups: dict[str, ProfileGroup] = {}
    catch_all = ProfileGroup(key=CATCH_ALL_KEY, kind=KIND_OTHER)
    for index, profile in enumerate(profiles):
        key = assigned[index]
        if key is None:
            catch_all.profiles.append(profile)
            continue
        if key not in groups:
            groups[key] = ProfileGroup(key=key, kind=KIND_NAME, title=titles[key])
        groups[key].profiles.append(profile)

    result = list(groups.values())
    if catch_all.profiles:
        result.append(catch_all)
    return result


def _by_name(profiles: list[Profile], parent_key: str) -> list[ProfileGroup]:
    groups = group_profiles(profiles)
    if parent_key:
        for group in groups:
            group.key = f"{parent_key}/{group.key}"
    return groups


# --- subscription (source) grouping -----------------------------------------


def source_key(url: str) -> str:
    return _SOURCE_KEY_PREFIX + hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]


def source_title(url: str) -> str:
    return urlparse(url).hostname or "subscription"


def _source_node(node: ProfileGroup, members: list[Profile], by_name: bool) -> ProfileGroup:
    if not by_name:
        node.profiles = list(members)
        return node
    children = _by_name(members, parent_key=node.key)
    if len(children) == 1 and children[0].kind == KIND_OTHER:
        # Nothing repeats inside this source: its servers go straight under it.
        node.profiles = list(members)
    else:
        node.children = children
    return node


def _by_source(profiles: list[Profile], by_name: bool) -> list[ProfileGroup]:
    members_by_url: dict[str, list[Profile]] = {}
    manual: list[Profile] = []
    for profile in profiles:
        if profile.source_url:
            members_by_url.setdefault(profile.source_url, []).append(profile)
        else:
            manual.append(profile)

    nodes = [
        _source_node(
            ProfileGroup(key=source_key(url), kind=KIND_SOURCE, title=source_title(url)),
            members,
            by_name,
        )
        for url, members in members_by_url.items()
    ]
    if manual:
        nodes.append(_source_node(ProfileGroup(key=MANUAL_KEY, kind=KIND_MANUAL), manual, by_name))
    return nodes


# --- public API --------------------------------------------------------------


def build_groups(
    profiles: list[Profile], by_name: bool = True, by_source: bool = True
) -> list[ProfileGroup]:
    """Top-level nodes of the server list.

    When neither grouping applies (or nothing repeats), the result is a single
    "other" node holding every profile; the UI shows that as a flat list."""
    if by_source and any(p.source_url for p in profiles):
        return _by_source(profiles, by_name)
    if by_name:
        return _by_name(profiles, parent_key="")
    return [ProfileGroup(key=CATCH_ALL_KEY, kind=KIND_OTHER, profiles=list(profiles))]


def ancestor_keys(nodes: list[ProfileGroup], profile_name: str) -> tuple[str, ...] | None:
    """Keys of the group headers above the named profile, outermost first,
    or None if no such profile is in the tree."""
    for node in nodes:
        if any(p.name == profile_name for p in node.profiles):
            return (node.key,)
        if node.children:
            found = ancestor_keys(node.children, profile_name)
            if found is not None:
                return (node.key,) + found
    return None
