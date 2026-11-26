from bermuda.airports import HUB_AIRPORTS, METRO_CODES
from bermuda.places import airports, city_of, find_places, is_known, metro_names, normalize


def codes(query, limit=10):
    return [p.code for p in find_places(query, limit)]


def test_table_has_the_airports_that_bermuda_uses():
    table = airports()
    assert len(table) > 3000
    assert table["SKG"].country == "GR" and "Thessaloniki" in table["SKG"].name
    for group in METRO_CODES.values():
        assert all(code in table for code in group)
    missing = [code for code in HUB_AIRPORTS if code not in table]
    assert not missing, f"hubs without a row in data/airports.tsv: {missing}"


def test_names_become_codes():
    assert codes("Thessaloniki")[0] == "SKG"
    assert codes("thessa")[0] == "SKG"  # The start of a city name.
    assert codes("Salonica")[0] == "SKG"  # A keyword.
    assert codes("Thesaloniki")[0] == "SKG"  # A spelling mistake.
    assert codes("Zürich")[0] == "ZRH" and codes("zurich")[0] == "ZRH"
    assert codes("Gatwick")[0] == "LGW"
    assert codes("skg") == ["SKG"]


def test_cities_with_more_than_one_airport_come_first():
    london = find_places("London")
    assert london[0].code == "LON" and london[0].kind == "metro" and london[0].city == "London"
    assert set(METRO_CODES["LON"]) <= set(codes("London", 20))
    assert codes("Milan", 4) == ["MIL", "BGY", "LIN", "MXP"]
    assert metro_names()["ROM"] == "Rome"


def test_countries():
    greece = find_places("Greece")
    assert greece[0].kind == "country" and greece[0].code == "GR" and greece[0].hub
    assert {"ATH", "SKG"} <= set(greece[0].airports)
    assert codes("UK")[0] == "GB" and codes("DE")[0] == "DE"
    assert codes("GR", 3)[1:] == ["ATH", "CFU"]  # Large airports first. A short query does not find words.


def test_whole_words_only_in_names():
    assert "SAL" not in codes("Rome")  # "Romero" is not "Rome".
    assert codes("Xyzzyq") == []


def test_helpers():
    assert normalize("  Zürich-Kloten ") == "zurich kloten"
    assert is_known("lhr") and is_known("LON") and not is_known("XQZ")
    assert city_of("MXP") == "Milan Malpensa" and city_of("MAN") == "Manchester" and city_of("XQZ") == "XQZ"
