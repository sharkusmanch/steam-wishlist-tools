# steam-wishlist-tools

Tooling for working with a Steam wishlist. Today it turns a wishlist into
release-date artifacts (a structured JSON, a flat text list, and an ICS calendar)
suitable for change-detection and calendar subscriptions.

Originally derived from
[icue/SteamWishlistCalendar](https://github.com/icue/SteamWishlistCalendar)
(BSD-3-Clause); since rewritten to classify dates from Steam's own
`coming_soon_display` signal and emit a change-detection-friendly artifact.

## Usage

```
python swc.py -i <steam_id> [-d] [-f <YYYY-MM-DD|now>]
```

| Flag | Meaning |
|------|---------|
| `-i`, `--id` | Steam ID (numeric, required) |
| `-d`, `--include-dlc` | include DLC in `wishlist.ics` |
| `-f`, `--from-date` | only include games releasing on/after this date (`now` = today) |

With `--from-date`, the games it filters out are in neither `games` nor `unfetched`,
so a collector cannot prove the inventory complete: don't use it for a feed that the
game library collects.

Only `ics` and `requests` are required (`pip install -r requirements.txt`).
Your Steam profile (and wishlist) must be public.

## Outputs (`output/`)

- **`wishlist.json`** — every wishlist game with its classified release `kind`,
  resolved `date`, and Steam's raw `display` token. Sorted by appid. Top-level key
  order: `generated_at`, `steam_id`, `counts`, `unfetched`, `games`. `counts` is
  `wishlisted`, `fetched`, `unfetched`, `dated`, `concrete`. `unfetched` lists the
  wishlisted app ids Steam returned no details, or no name, for (`[]` when none), and
  `counts.unfetched` is its length. A wishlist Steam reports as empty is real: it
  publishes a feed with `games: []`.
- **`successful.txt`** — name-sorted `Game<TAB>date` for every dated game.
- **`concrete.txt`** — name-sorted `Game<TAB>date` for games with a **concrete** date
  only (a clean surface for "a game gained/changed a concrete release date").
- **`wishlist.ics`** — calendar of releases (subscribe to it from any calendar app).
- **`status.json`** — the latest run, written last on every run that reaches the
  output directory: `{"attempt_at", "outcome", "error", "generation"}`. `outcome` is
  `ok` or `failed`; `error` is `null` or one of `RequestError`, `HTTPError`, `NotJSON`,
  `UnexpectedShape` (the wishlist read) or `DetailsFetchError` (a details batch);
  `generation` is the `generated_at` of the `wishlist.json` in place (`null` if none).

Each game's `kind` comes from Steam's `release.coming_soon_display`:

| `kind` | meaning | source |
|--------|---------|--------|
| `concrete` | a specific announced day, today or later | `date_full` |
| `released` | a specific day already in the past | `date_full` / released |
| `estimated` | a year / quarter / month window (placeholder date) | `date_year` · `date_quarter` · `date_month` |
| `unannounced` | TBA / "coming soon" / no date | `text_tba` · `text_comingsoon` |

Outputs are written atomically and **only when the Steam fetch completes**, so a
transient API failure leaves the previous artifacts intact (only `status.json`
changes, to say the run failed).

## Tests

```
python -m pytest test_classify.py
```
