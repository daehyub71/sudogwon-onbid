[한국어](README_KO.md) · English

# sudogwon-onbid

Collects the public real-estate auction items (온비드, KAMCO) in the Seoul metropolitan area every weekday, attaches coordinates, and exports them as a static JSON feed. No database, no server.

- **No recommendations, no ratings.** The feed only states facts. The derived value is the minimum bid rate: `minimum bid price ÷ appraised value`.
- Runs on a Mac with launchd at 08:30 on weekdays. If the Mac is off, that day is skipped and the previous feed stays.

## Feed

The feed lives on the `data` branch, which is overwritten each run and keeps one commit:

- `https://raw.githubusercontent.com/daehyub71/sudogwon-onbid/data/items.json` — array of items
- `https://raw.githubusercontent.com/daehyub71/sudogwon-onbid/data/meta.json` — generated time, counts by region and coordinate level, sources

Columns of `items.json` (SPEC §6):

| Column | Meaning |
|---|---|
| `id` | Property management number + auction condition number (unique) |
| `nm` | Property name (ownership/share phrases at the end are removed) |
| `sd` · `sgg` · `emd` | Province/city · district · neighborhood |
| `lat` · `lng` | WGS84 coordinates, 5 decimal places |
| `geo` | Coordinate level: `building` / `approx` / `none` |
| `use` | Mid-level use category |
| `prpt` | Property type |
| `apr` | Appraised value (KRW), may be missing |
| `min` | Minimum bid price (KRW), may be missing |
| `mint` | Original text of the minimum bid, only when it is not a number (e.g. "비공개") |
| `rate` | Minimum bid rate = `min ÷ apr`, may be missing |
| `fail` | Number of failed auctions |
| `stat` | Bidding status name |
| `bs` · `be` | Bidding start · end, absent if not set |
| `pv` | Whether a negotiated (private) sale is possible |
| `url` | Original Onbid link, may be missing |
| `seen` | Date first seen |

### Coordinate levels

- `building` — the centre point of a building found by lot number or by road address + building number.
- `approx` — no building found; placed at the median centre of the legal-dong (or, failing that, the district) in the address database. Not a building location.
- `none` — no coordinates.

Current share (`docs/MEASURE.md` §8, 2026-12-03): building 86.2% of all items; 96.1% when land lots are excluded; none 0%.

## Data sources and attribution

- Auction data: Korea Asset Management Corporation (한국자산관리공사) Onbid, via the Public Data Portal (공공데이터포털).
- Address data: Ministry of the Interior and Safety, 주소정보 내비게이션용DB.
- The raw address database and the lot-to-coordinate index are **not** in this repository. Anyone who wants to rebuild them must apply for and download the address database themselves.
- Old names: Onbid may still show pre-reorganisation district names, so some matches can be off. When several buildings share one lot, the one with the smallest building management number is chosen (reproducible, but a large complex may map to an annex).
- This is not an official source. Check the original listing on Onbid before acting on anything.

## Run it yourself

Requires Python 3.11+.

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env        # fill in ONBID_SERVICE_KEY, ADDR_DB_DIR, and optionally the mail settings
python -m feed.addr_index build <address-db-folder> 2026-11   # YYYY-MM of the address database
python -m feed.run          # fetch, normalise, attach coordinates, export feed, update history
scripts/verify.sh           # ruff · mypy · pytest
```

Keep `.env` out of git. Mail alerts (size growth, failures) use the Gmail settings in `.env`.

## Scheduled run (launchd)

`scripts/launchd/com.sudogwon-onbid.daily.plist` runs `scripts/daily_update.sh` on weekdays at 08:30. The script:

1. takes a lock (`.daily.lock`), skips on weekends and when another run is active;
2. skips if `main` is not checked out or tracked files have uncommitted changes;
3. pulls `main` (fast-forward only), runs `feed.run`;
4. commits changed `history/` files to `main`;
5. rebuilds the `data` branch as one parentless commit with `items.json` and `meta.json`, and pushes both branches.

Logs go to `logs/daily-YYYY-MM-DD.log`.

To install the job, run the helper. It writes a copy of the plist with this repository's absolute path to `~/Library/LaunchAgents/com.sudogwon-onbid.daily.plist`, checks it with `plutil -lint`, and prints the registration command without running it:

```bash
scripts/install_launchd.sh          # make the copy, lint it, print the launchctl command
scripts/install_launchd.sh --load   # the same, then register it with launchctl
```

The plist in the repository keeps a `__ROOT__` placeholder, so no personal path is committed.

## Folder layout

```
feed/           pipeline code (fetch, normalise, coordinates, export, alerts)
scripts/        daily_update.sh, verify.sh, launchd plist
tests/          pytest (the daily script is tested with temporary git repositories)
history/        YYYY-MM.csv change log, sizes.csv (main branch)
data/           feed output and state, not committed on main (ignored)
docs/           SPEC, PLAN, TASKS, MEASURE
```

## Limits

- Coordinates are approximate, and some are wrong in the way described above. The feed is not authoritative.
- If the Mac is off on a weekday, that day is skipped.
- The lock directory stores the run's pid and start time. A lock is ignored (run skipped) only while that pid is alive and the lock is under 6 hours old; otherwise it is removed and the run continues.
- Item names and keys are never written to the README or logs; do not add them.

## License

The code is released under the [MIT License](LICENSE). The feed data (`data` branch) is not covered by it — it follows the terms of its sources (KAMCO Onbid via data.go.kr, and the Ministry of the Interior and Safety address data).
