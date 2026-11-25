import pytest

from triangle_fares.airports import (
    SCHENGEN_AIRPORTS,
    city_key,
    expand_airports,
    place_label,
    resolve_hubs,
    same_city_airports,
)


def test_expand_metro_codes():
    assert expand_airports("LON") == ["LHR", "LGW", "STN", "LTN", "LCY", "SEN"]
    assert expand_airports("lhr, stn,LHR") == ["LHR", "STN"]
    assert expand_airports("MIL") == ["MXP", "LIN", "BGY"]


def test_default_hubs_exclude_destination_country():
    hubs = resolve_hubs(None, {"GR"}, {"SKG"})
    assert "ATH" not in hubs and "SKG" not in hubs
    assert {"MUC", "VIE", "BGY", "SOF", "OTP", "ZAG"} <= set(hubs)
    assert len(hubs) == len([a for a, (_, c) in SCHENGEN_AIRPORTS.items() if c != "GR"])


def test_hub_spec_mixes_countries_and_airports():
    hubs = resolve_hubs("AT, MIL, ATH", {"GR"}, set())
    assert hubs[:5] == ["VIE", "SZG", "INN", "GRZ", "LNZ"]
    assert {"MXP", "LIN", "BGY"} <= set(hubs)
    assert "ATH" not in hubs
    with pytest.raises(ValueError):
        resolve_hubs("GB", set(), set())


def test_no_non_schengen_airports_in_table():
    countries = {c for _, c in SCHENGEN_AIRPORTS.values()}
    assert not countries & {"GB", "IE", "CY", "TR", "AL", "RS", "MK"}


def test_city_groups():
    assert city_key("BGY") == city_key("MXP") == "Milan"
    assert city_key("VIE") == "VIE"
    assert same_city_airports("CIA") == ("FCO", "CIA")
    assert same_city_airports("VIE") == ("VIE",)
    assert place_label("Milan") == "Milan (MXP/LIN/BGY)"
    assert place_label("VIE") == "VIE Vienna"
