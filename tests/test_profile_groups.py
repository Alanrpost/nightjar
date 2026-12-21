from app.profile_groups import (
    CATCH_ALL_KEY,
    KIND_MANUAL,
    KIND_OTHER,
    KIND_SOURCE,
    MANUAL_KEY,
    ancestor_keys,
    build_groups,
    group_profiles,
    source_title,
)
from app.profile_parser import Profile


def _profiles(*names: str) -> list[Profile]:
    return [Profile(name=name) for name in names]


def _summary(groups):
    return [(g.title, [p.name for p in g.profiles]) for g in groups]


def test_groups_by_head_before_separator():
    groups = group_profiles(
        _profiles(
            "LTE Авто - Германия",
            "LTE Авто - Швеция",
            "LTE Авто - Польша #3",
        )
    )
    assert _summary(groups) == [
        ("LTE Авто", ["LTE Авто - Германия", "LTE Авто - Швеция", "LTE Авто - Польша #3"]),
    ]
    assert groups[0].key == "lte авто"


def test_emoji_flags_and_country_code_are_ignored():
    groups = group_profiles(
        _profiles(
            "SE 🎮 ⚡ ⭐ LTE Авто - Швеция",
            "DE 🎮 ⚡ ⭐ LTE Авто - Германия",
            "EU ⚡ ⭐ Авто | Самый быстрый",
        )
    )
    assert _summary(groups) == [
        ("LTE Авто", ["SE 🎮 ⚡ ⭐ LTE Авто - Швеция", "DE 🎮 ⚡ ⭐ LTE Авто - Германия"]),
        ("", ["EU ⚡ ⭐ Авто | Самый быстрый"]),
    ]


def test_bracket_and_parenthesis_end_the_head():
    groups = group_profiles(
        _profiles(
            "kz Казахстан напрямую (MyPC) [VLESS - tcp]",
            "kz Казахстан напрямую (Phone) [VLESS - ws]",
        )
    )
    assert _summary(groups) == [
        (
            "Казахстан напрямую",
            [
                "kz Казахстан напрямую (MyPC) [VLESS - tcp]",
                "kz Казахстан напрямую (Phone) [VLESS - ws]",
            ],
        ),
    ]


def test_unspaced_dash_is_not_a_separator():
    # The trailing number is a server index, and "Wi-Fi" must stay whole.
    groups = group_profiles(_profiles("Wi-Fi Node 1", "Wi-Fi Node 2"))
    assert _summary(groups) == [("Wi-Fi Node", ["Wi-Fi Node 1", "Wi-Fi Node 2"])]


def test_second_pass_groups_by_first_word():
    groups = group_profiles(
        _profiles(
            "Netherlands 01",
            "Netherlands 02",
            "Germany 01",
        )
    )
    assert _summary(groups) == [
        ("Netherlands", ["Netherlands 01", "Netherlands 02"]),
        ("", ["Germany 01"]),
    ]


def test_lone_profile_joins_existing_group_by_first_word():
    groups = group_profiles(
        _profiles(
            "LTE Авто - Германия",
            "LTE Авто - Швеция",
            "LTE Авто Финляндия",  # no separator: head is "LTE Авто Финляндия"
        )
    )
    # Pass 1 makes "lte авто" from the first two. The third's head is
    # "LTE Авто Финляндия", and its first word "LTE" is not a group key, so it
    # stays in the catch-all.
    assert _summary(groups) == [
        ("LTE Авто", ["LTE Авто - Германия", "LTE Авто - Швеция"]),
        ("", ["LTE Авто Финляндия"]),
    ]


def test_nothing_repeats_gives_single_catch_all_group():
    groups = group_profiles(_profiles("Alpha", "Beta", "Gamma"))
    assert len(groups) == 1
    assert groups[0].key == CATCH_ALL_KEY
    assert groups[0].title == ""
    assert [p.name for p in groups[0].profiles] == ["Alpha", "Beta", "Gamma"]


def test_empty_name_does_not_crash_or_group():
    groups = group_profiles(_profiles("", "🎮", "[x]"))
    assert len(groups) == 1
    assert groups[0].key == CATCH_ALL_KEY


def test_group_order_is_first_appearance_and_catch_all_is_last():
    groups = group_profiles(
        _profiles(
            "Zeta Node A",
            "Alpha Node 1",
            "Solo",
            "Alpha Node 2",
            "Zeta Node B",
        )
    )
    # "Zeta Node A/B" differ in their last word, so pass 2 groups them by first
    # word; "Alpha Node 1/2" only differ in a trailing number.
    assert [g.title for g in groups] == ["Zeta", "Alpha Node", ""]
    assert [p.name for p in groups[2].profiles] == ["Solo"]


def test_keys_are_case_insensitive():
    groups = group_profiles(_profiles("LTE авто - A", "LTE Авто - B"))
    assert len(groups) == 1
    assert groups[0].title == "LTE авто"
    assert len(groups[0].profiles) == 2


# --- tree: subscriptions, flat mode, lookups ---------------------------------


SUB_A = "https://panel.example.com/sub/SECRET-TOKEN-A?format=base64"
SUB_B = "https://other.example.net/feed/SECRET-TOKEN-B"


def _sourced(source: str, *names: str) -> list[Profile]:
    return [Profile(name=name, source_url=source) for name in names]


def test_source_title_is_host_only_without_token():
    assert source_title(SUB_A) == "panel.example.com"
    assert "SECRET" not in source_title(SUB_A)


def test_flat_when_grouping_is_off():
    nodes = build_groups(
        _sourced(SUB_A, "LTE Авто - A", "LTE Авто - B"), by_name=False, by_source=False
    )
    assert len(nodes) == 1 and nodes[0].kind == KIND_OTHER
    assert len(nodes[0].profiles) == 2


def test_by_name_only_flat_when_nothing_repeats():
    nodes = build_groups(_profiles("Alpha", "Beta"), by_name=True, by_source=True)
    assert len(nodes) == 1 and nodes[0].kind == KIND_OTHER


def test_sources_become_top_level_nodes_with_manual_last():
    profiles = (
        _sourced(SUB_A, "LTE Авто - A", "LTE Авто - B", "Solo A")
        + _sourced(SUB_B, "Alpha", "Beta")
        + _profiles("Manual X")
    )
    nodes = build_groups(profiles, by_name=True, by_source=True)
    assert [n.kind for n in nodes] == [KIND_SOURCE, KIND_SOURCE, KIND_MANUAL]
    assert nodes[2].key == MANUAL_KEY
    assert nodes[0].title == "panel.example.com"
    assert nodes[0].total == 3
    # Inside source A the repeated "LTE Авто" is a child group; "Solo A" is left
    # in the catch-all child.
    assert [c.title for c in nodes[0].children] == ["LTE Авто", ""]
    # Source B has no repeated names, so its servers sit directly under it.
    assert nodes[1].children == []
    assert [p.name for p in nodes[1].profiles] == ["Alpha", "Beta"]


def test_child_keys_are_unique_across_sources():
    profiles = _sourced(SUB_A, "LTE Авто - A", "LTE Авто - B") + _sourced(
        SUB_B, "LTE Авто - C", "LTE Авто - D"
    )
    nodes = build_groups(profiles)
    keys = [child.key for node in nodes for child in node.children]
    assert len(keys) == len(set(keys)) == 2


def test_ancestor_keys_path_to_profile():
    profiles = _sourced(SUB_A, "LTE Авто - A", "LTE Авто - B", "Solo A")
    nodes = build_groups(profiles)
    source = nodes[0]
    lte = source.children[0]
    assert ancestor_keys(nodes, "LTE Авто - B") == (source.key, lte.key)
    assert ancestor_keys(nodes, "Solo A") == (source.key, source.children[1].key)
    assert ancestor_keys(nodes, "missing") is None


def test_ancestor_keys_for_top_level_profile_without_source():
    nodes = build_groups(_profiles("LTE Авто - A", "LTE Авто - B"))
    assert ancestor_keys(nodes, "LTE Авто - A") == ("lte авто",)


def test_numbered_servers_of_one_region_share_a_group():
    names = (
        "DE 🎮 ⚡ ⭐ Германия",
        "DE 🎮 ⚡ ⭐ Германия (Мост)",
        "DE 🎮 ⚡ ⭐ Германия | Hysteria2",
        "DE 🎮 ⚡ ⭐ Германия #2",
        "DE 🎮 ⚡ ⭐ Германия #2 | Hysteria2",
        "PL 🎮 ⚡ ⭐ Польша #3",
        "PL 🎮 ⚡ ⭐ Польша",
    )
    groups = group_profiles(_profiles(*names))
    assert [(g.title, len(g.profiles)) for g in groups] == [("Германия", 5), ("Польша", 2)]


def test_name_that_is_only_a_number_is_kept():
    groups = group_profiles(_profiles("2", "2"))
    assert groups[0].title == "2"


def test_all_profiles_collects_nested_groups():
    profiles = _sourced(SUB_A, "LTE Авто - A", "LTE Авто - B", "Solo A")
    node = build_groups(profiles)[0]
    assert sorted(p.name for p in node.all_profiles()) == ["LTE Авто - A", "LTE Авто - B", "Solo A"]
