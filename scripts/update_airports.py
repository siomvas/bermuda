"""Make the airport tables in ``src/bermuda/data/`` from the OurAirports data.

OurAirports (https://ourairports.com/data/) gives its data to the public domain.
Bermuda keeps only the airports that have an IATA code and scheduled flights, and all large airports.
The MCP tool ``find_airports`` uses these tables. They also let Bermuda find unknown airport codes.

Usage:
    python scripts/update_airports.py                 # Download the data, then write the tables.
    python scripts/update_airports.py --from-dir DIR  # Use airports.csv and countries.csv in DIR.
"""

from __future__ import annotations

import argparse
import csv
import io
import urllib.request
from datetime import date
from pathlib import Path

SOURCE = "https://davidmegginson.github.io/ourairports-data"
DATA = Path(__file__).resolve().parent.parent / "src" / "bermuda" / "data"
SIZES = {"large_airport": "L", "medium_airport": "M", "small_airport": "S"}


def _clean(text: str) -> str:
    return " ".join(text.replace("\t", " ").split())


def _coordinate(text: str) -> str:
    """Return a latitude or a longitude with 3 decimals (approximately 100 m). An empty text stays empty."""
    return f"{float(text):.3f}" if text.strip() else ""


def _read(name: str, from_dir: Path | None) -> list[dict[str, str]]:
    if from_dir is not None:
        text = (from_dir / name).read_text(encoding="utf-8")
    else:
        with urllib.request.urlopen(f"{SOURCE}/{name}", timeout=60) as response:
            text = response.read().decode("utf-8")
    return list(csv.DictReader(io.StringIO(text)))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--from-dir", type=Path, help="use the CSV files in this directory, not the network")
    args = parser.parse_args()

    airports = []
    for row in _read("airports.csv", args.from_dir):
        code = row["iata_code"].strip().upper()
        if len(code) != 3 or not code.isalpha() or row["type"] == "closed":
            continue
        if row["scheduled_service"] != "yes" and row["type"] != "large_airport":
            continue
        airports.append(
            (
                code,
                SIZES.get(row["type"], "O"),
                _clean(row["name"]),
                _clean(row["municipality"]),
                row["iso_country"].strip().upper(),
                _clean(row["keywords"]),
                _coordinate(row["latitude_deg"]),
                _coordinate(row["longitude_deg"]),
            )
        )
    airports.sort()
    countries = sorted(
        (row["code"].strip().upper(), _clean(row["name"])) for row in _read("countries.csv", args.from_dir)
    )

    header = f"# Source: OurAirports ({SOURCE}), public domain. Made by scripts/update_airports.py on {date.today()}.\n"
    with (DATA / "airports.tsv").open("w", encoding="utf-8", newline="\n") as f:
        f.write(header)
        f.write("# code\tsize (L, M, S or O)\tname\tcity\tcountry\tkeywords\tlatitude\tlongitude\n")
        for row in airports:
            f.write("\t".join(row).rstrip("\t") + "\n")  # No empty fields at the end of a line.
    with (DATA / "countries.tsv").open("w", encoding="utf-8", newline="\n") as f:
        f.write(header)
        f.write("# code\tname\n")
        for row in countries:
            f.write("\t".join(row) + "\n")
    print(f"{len(airports)} airports and {len(countries)} countries in {DATA}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
