import pytest

from bermuda.airports import (
    COUNTRY_NAMES,
    HUB_AIRPORTS,
    NON_SCHENGEN_HUBS,
    SCHENGEN_AIRPORTS,
    SCHENGEN_COUNTRIES,
    city_key,
    city_name,
    country_of,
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


def test_schengen_table_is_current():
    # Bulgaria and Romania: full members from 1 January 2025. Cyprus and Ireland: not in the Schengen area.
    for code in ("SOF", "VAR", "BOJ", "OTP", "CLJ"):
        assert SCHENGEN_AIRPORTS[code][1] in SCHENGEN_COUNTRIES
    assert {"BG", "RO", "HR"} <= SCHENGEN_COUNTRIES
    assert not {"CY", "IE", "GB"} & SCHENGEN_COUNTRIES


def test_non_schengen_hub_table():
    assert not set(NON_SCHENGEN_HUBS) & set(SCHENGEN_AIRPORTS)
    assert not {cc for _, cc in NON_SCHENGEN_HUBS.values()} & SCHENGEN_COUNTRIES
    wanted = {"IST", "SAW", "BEG", "TIA", "SKP", "TGD", "TIV", "SJJ", "PRN", "LCA", "PFO", "DUB", "RMO"}
    assert wanted <= set(NON_SCHENGEN_HUBS)
    assert list(HUB_AIRPORTS) == [*SCHENGEN_AIRPORTS, *NON_SCHENGEN_HUBS]
    assert {cc for _, cc in HUB_AIRPORTS.values()} <= set(COUNTRY_NAMES)
    assert country_of("IST") == "TR" and city_name("BEG") == "Belgrade" and country_of("XYZ") is None
    assert city_key("SAW") == city_key("IST") == "Istanbul"


def test_any_hub_mode_adds_non_schengen_hubs():
    schengen = resolve_hubs(None, {"GR"}, {"SKG"})
    everything = resolve_hubs(None, {"GR"}, {"SKG"}, any_hub=True)
    assert everything[: len(schengen)] == schengen
    assert set(everything) - set(schengen) == set(NON_SCHENGEN_HUBS)
    assert "ATH" not in everything
    picked = resolve_hubs("TR, BEG, AT", {"GR"}, set(), any_hub=True)
    assert picked == ["IST", "SAW", "BEG", "VIE", "SZG", "INN", "GRZ", "LNZ"]
    # --exclude applies after --via, with countries and airports, in the two modes.
    assert resolve_hubs("TR, BEG, CY", {"GR", "CY"}, {"SAW"}, any_hub=True) == ["IST", "BEG"]
    assert "DUB" not in resolve_hubs(None, {"IE"}, set(), any_hub=True)


def test_country_codes_need_the_right_mode():
    with pytest.raises(ValueError, match="not a country in the zone schengen"):
        resolve_hubs("TR", set(), set())
    with pytest.raises(ValueError, match="knows no hub airports in GB"):
        resolve_hubs("GB", set(), set(), any_hub=True)
    # In the two modes, Bermuda uses the airport codes as you give them.
    assert resolve_hubs("IST", set(), set()) == ["IST"]
    assert resolve_hubs("XYZ", set(), set(), any_hub=True) == ["XYZ"]
