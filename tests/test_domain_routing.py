from app.profile_parser import Profile
from app.singbox_config import _expand_known_domains, build_config, normalize_domain


def _domain_suffixes(config: dict) -> list[str]:
    out: list[str] = []
    for rule in config["route"]["rules"]:
        out.extend(rule.get("domain_suffix", []))
    return out


def test_normalize_domain_accepts_bare_host():
    assert normalize_domain("mortalkombat.fandom.com") == "mortalkombat.fandom.com"


def test_normalize_domain_strips_scheme_path_query_port_and_case():
    assert normalize_domain("https://Mortalkombat.Fandom.com/wiki/Scorpion?x=1") == (
        "mortalkombat.fandom.com"
    )
    assert normalize_domain("  http://user:pw@example.com:8080/a  ") == "example.com"


def test_normalize_domain_strips_wildcard_and_trailing_dot():
    assert normalize_domain("*.fandom.com.") == "fandom.com"


def test_normalize_domain_keeps_ip_addresses_and_subnets():
    assert normalize_domain("193.232.89.36") == "193.232.89.36"
    assert normalize_domain(" 10.0.0.0/8 ") == "10.0.0.0/8"
    assert normalize_domain("2001:db8::/32") == "2001:db8::/32"
    assert normalize_domain("2001:DB8::1") == "2001:db8::1"


def test_normalize_domain_extracts_ip_from_url():
    assert normalize_domain("http://1.2.3.4:8080/path") == "1.2.3.4"
    assert normalize_domain("http://[2001:db8::1]:8080/x") == "2001:db8::1"


def test_normalized_subnet_still_becomes_ip_cidr_rule():
    profile = Profile(name="t", host="1.2.3.4", port=443, uuid="00000000-0000-0000-0000-000000000000")
    entries = [normalize_domain(x) for x in ("10.0.0.0/8", "https://Fandom.com/wiki/X")]
    config = build_config(profile, None, "exclude", entries)
    rules = config["route"]["rules"]
    assert {"ip_cidr": ["10.0.0.0/8"], "action": "route", "outbound": "direct"} in rules
    assert "fandom.com" in _domain_suffixes(config)


def test_normalize_domain_empty_input_gives_empty_string():
    assert normalize_domain("   ") == ""
    assert normalize_domain("https://") == ""


def test_fandom_bundle_adds_cdn_domains_for_subdomain():
    expanded = _expand_known_domains(["mortalkombat.fandom.com"])
    assert expanded[0] == "mortalkombat.fandom.com"
    assert "wikia.nocookie.net" in expanded
    assert "wikia.com" in expanded


def test_fandom_bundle_applies_to_bare_site():
    expanded = _expand_known_domains(["fandom.com"])
    assert "wikia.nocookie.net" in expanded


def test_expansion_has_no_duplicates_when_several_wiki_domains_listed():
    expanded = _expand_known_domains(["fandom.com", "mortalkombat.fandom.com"])
    assert len(expanded) == len(set(expanded))


def test_generated_exclude_config_routes_fandom_and_its_cdn_direct():
    profile = Profile(name="t", host="1.2.3.4", port=443, uuid="00000000-0000-0000-0000-000000000000")
    config = build_config(profile, None, "exclude", ["mortalkombat.fandom.com"])
    suffixes = _domain_suffixes(config)
    assert "mortalkombat.fandom.com" in suffixes
    assert "wikia.nocookie.net" in suffixes
    direct_rules = [
        r for r in config["route"]["rules"] if "domain_suffix" in r and r["outbound"] == "direct"
    ]
    assert direct_rules, "domain rules must send traffic direct in exclude mode"
