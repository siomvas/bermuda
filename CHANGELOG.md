# Changelog

This file shows the important changes to Bermuda.
It uses the format of [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
The version numbers follow [Semantic Versioning](https://semver.org/).

## [1.2.0] - 2026-11-25

This is the first open-source version.

### Added

- The GNU General Public License v3.0 or later, in the file `LICENSE`.
- The package data: author, license, links and classifiers.
- A GitHub Actions workflow. It runs the lint checks, and it runs the tests on Python 3.10 to 3.14.
- The files `CONTRIBUTING.md`, `SECURITY.md` and `CHANGELOG.md`.
- Templates for problem reports and feature requests.

### Changed

- All text for persons is now in ASD-STE100 Simplified Technical English. This includes the
  documentation, comments, help text, GUI text and messages.
- A new screenshot of the GUI.

## [1.1.0] - 2026-11-25

### Added

- **Schengen hubs only**, selected by default. Clear it, or use `--any-hub`, to also use hubs
  out of the Schengen area, for example Istanbul, Belgrade, Tirana, Larnaca and Dublin.
  You can select these hubs from a list, by country.
- **Allow hubs in the destination's country** (`--allow-dest-country`).
- Limits for the flight times in each direction: `--out-leave-after`, `--out-land-by`,
  `--back-leave-after` and `--back-land-by`.
- Two filters in the results: the home airport and the airlines.
  `--exclude-airline` on the command line.
- **Cabin suitcase in the price** (`--cabin-bag`). It uses the bag filter of Google Flights.
- Explanations (ⓘ) for one-ticket connections and for **One row per date, hub and stay**.

### Changed

- A landing at the hub between 00:00 and 05:59 now counts as one more night at the hub.
- The project name is now Bermuda. The commands are `bermuda` and `bermuda-gui`.
  The cache is in `~/.cache/bermuda/`.

### Fixed

- Google sometimes sends a "Verifying…" page (a bot check) for a large query. Bermuda now
  sends the query again after a pause. If the bot check continues, Bermuda divides the query
  into smaller queries. Before this fix, Bermuda stopped the query with "page had no flight data".
- Bermuda now keeps each page that it cannot read in `~/.cache/bermuda/unreadable/`.
  The file name shows the type of problem.

## [1.0.0] - 2026-11-25

### Added

- The command `triangle-fares` and the local web GUI `triangle-fares-gui`.
- Searches with two tickets and 0 or more days at the hub.
- Searches with one ticket and one connection at the hub.
- A cache for the Google Flights pages. Each page stays in the cache for 6 hours.

[1.2.0]: https://github.com/siomvas/bermuda/compare/v1.1...v1.2
[1.1.0]: https://github.com/siomvas/bermuda/compare/v1.0...v1.1
[1.0.0]: https://github.com/siomvas/bermuda/releases/tag/v1.0
