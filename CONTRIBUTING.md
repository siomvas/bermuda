# Contributing to Bermuda

Thank you for your help with Bermuda.

## Report a problem

1. Look at the open issues. Make sure that nobody reported the problem before.
2. Open a new issue with the **Problem report** template.
3. Give the command or the GUI settings, the output, and the versions.

If Bermuda cannot read a Google page, it keeps the page in `~/.cache/bermuda/unreadable/`.
You can attach this file to the issue.

> **CAUTION:** The file contains the Google page for your search. Examine the file before you
> attach it. Remove the data that you do not want to show.

## Prepare your computer

1. Install [uv](https://docs.astral.sh/uv/).
2. Clone the repository:

   ```bash
   git clone https://github.com/siomvas/bermuda.git
   cd bermuda
   ```

3. Install the dependencies:

   ```bash
   uv sync
   ```

## Make a change

1. Make a branch from `main`.
2. Make your change.
3. Add tests for your change in `tests/`.
4. Run the tests:

   ```bash
   uv run pytest
   ```

5. Run the lint checks:

   ```bash
   uv run ruff check src tests
   uv run ruff format --check src tests
   ```

6. Open a pull request. Give a description of the change and the reason for it.

The tests do not connect to Google. They use a fake backend and recorded data.
Do not add tests that connect to the network.

## Rules for text

Write all text for persons in [ASD-STE100 Simplified Technical English](https://www.asd-ste100.org/).
This rule applies to the documentation, comments, docstrings, help text, GUI text and messages.
Some important rules are:

- Write only one instruction in each sentence.
- Write instructions with 20 words or fewer.
- Write descriptions with 25 words or fewer.
- Use the active voice.
- Use the approved words of the STE dictionary.
- Use each technical name with one meaning only. Examples: "hub", "leg", "query", "option".
- Do not use contractions such as "don't".

## Rules for requests to Google

Bermuda sends requests to Google Flights. Keep the load on Google low:

- Do not decrease the default interval between requests (0.7 seconds).
- Do not increase the default number of workers (3).
- Use the cache. Do not add a function that ignores the cache by default.

## License

Bermuda uses the GNU General Public License v3.0 or later.
When you send a contribution, you agree to give it under the same license.
