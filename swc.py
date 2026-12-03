import argparse
import json
import os
import tempfile
import time
import urllib.parse
from collections import namedtuple
from datetime import datetime, timezone
from pathlib import Path

import requests
from ics import Calendar, Event


_GET_ITEMS_BATCH_SIZE = 200
_UTC = timezone.utc

# Steam EStoreItemType enum (integers) for the types we surface.
_STEAM_TYPE_NAMES = {0: 'game', 4: 'dlc', 10: 'hardware'}
_DLC_TYPE = 4


def classify_release(display, ts_date, today):
    """Classify a wishlist game's release date from Steam's own signals.

    Args:
        display: Steam's ``release.coming_soon_display`` enum string
            (``date_full``, ``date_year``/``date_quarter``/``date_month``,
            ``text_tba``/``text_comingsoon``, or ``''`` for released games).
        ts_date: ``datetime.date`` from ``release.steam_release_date``, or
            ``None``. For vague windows this is Steam's period-end placeholder.
        today: ``datetime.date`` to compare against.

    Returns:
        ``(kind, date_or_None)`` where kind is one of:
          - ``concrete``    — a specific announced day, today or later
          - ``released``    — a specific day in the past
          - ``estimated``   — a year/quarter/month window (placeholder date)
          - ``unannounced`` — TBA / "coming soon" / no date
    """
    d = display or ''
    if d.startswith('text_'):
        return 'unannounced', None
    if d.startswith('date_') and d != 'date_full':
        # date_year / date_quarter / date_month — a window, not a real day.
        return ('estimated', ts_date) if ts_date is not None else ('unannounced', None)
    # date_full, or an empty display with a real timestamp (already-released games).
    if ts_date is None:
        return 'unannounced', None
    return ('released' if ts_date < today else 'concrete'), ts_date


def _atomic_write(path, text):
    """Write ``text`` to ``path`` atomically (temp file + os.replace), world-readable."""
    directory = os.path.dirname(path) or '.'
    fd, tmp = tempfile.mkstemp(dir=directory, suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(text)
        # mkstemp creates 0600; make world-readable so a different-UID static
        # file server (nginx) can serve the artifacts.
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


GameDetails = namedtuple('GameDetails', ['name', 'type', 'display', 'ts_date'])


WishlistRead = namedtuple('WishlistRead', ['ok', 'appids', 'error'])


def _failed_read(error):
    return WishlistRead(False, [], error)


def get_wishlist_appids(steamid, get=requests.get):
    """Read a wishlist's app ids. ``ok`` is true only for an HTTP 200 whose body
    is a JSON object with a ``response`` object, so an empty wishlist (``ok``,
    no ids) can be told from a failed read (``error`` names the class of failure)."""
    url = f'https://api.steampowered.com/IWishlistService/GetWishlist/v1/?steamid={steamid}'

    try:
        response = get(url, timeout=30)
    except Exception as e:
        print(f'Wishlist fetch error: {e}')
        return _failed_read('RequestError')

    if response.status_code != 200:
        print(f'Wishlist fetch returned HTTP {response.status_code}')
        return _failed_read('HTTPError')

    try:
        response_data = response.json()
    except requests.exceptions.JSONDecodeError:
        return _failed_read('NotJSON')

    if not isinstance(response_data, dict) or not isinstance(response_data.get('response'), dict):
        return _failed_read('UnexpectedShape')

    items = response_data['response'].get('items', [])
    if not isinstance(items, list):
        return _failed_read('UnexpectedShape')

    appids = set()
    for item in items:
        appid = item.get('appid') if isinstance(item, dict) else None
        if not isinstance(appid, int) or isinstance(appid, bool):
            return _failed_read('UnexpectedShape')
        appids.add(appid)
    return WishlistRead(True, sorted(appids), None)


def _generation_in_place(output_folder):
    """The ``generated_at`` of the wishlist.json already published, or None."""
    try:
        generation = json.loads((output_folder / 'wishlist.json').read_text(encoding='utf-8'))['generated_at']
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return generation if isinstance(generation, str) else None


def _write_status(output_folder, now, outcome, error, generation):
    status = {'attempt_at': now.isoformat(), 'outcome': outcome, 'error': error, 'generation': generation}
    _atomic_write(str(output_folder / 'status.json'), json.dumps(status) + '\n')


def get_game_details(appids, get=requests.get):
    """Fetch details for a batch of appids via the IStoreBrowseService GetItems
    API. Returns a ``{appid: GameDetails}`` dict on success, or ``None`` on a
    fetch error (so the caller can tell a failed batch from an empty one). An
    item without a non-empty name is left out: it counts as not fetched."""
    request_json = {
        'ids': [{'appid': appid} for appid in appids],
        'context': {'language': 'english', 'country_code': 'US', 'steam_realm': 1},
        'data_request': {'include_release': True, 'include_basic_info': True},
    }
    url = ('https://api.steampowered.com/IStoreBrowseService/GetItems/v1?input_json='
           + urllib.parse.quote(json.dumps(request_json)))

    try:
        response = get(url, timeout=30)
    except Exception as e:
        print(f'GetItems fetch error: {e}')
        return None

    if response.status_code != 200:
        print(f'GetItems returned HTTP {response.status_code}')
        return None

    try:
        data = response.json()
    except requests.exceptions.JSONDecodeError:
        print('GetItems returned a non-JSON body')
        return None

    store_items = data.get('response', {}).get('store_items', [])
    details = {}
    for item in store_items:
        appid = item.get('appid')
        if not appid:
            continue
        name = item.get('name')
        if not isinstance(name, str) or not name.strip():
            continue  # no name: not fetched, so main lists the id in `unfetched` rather than as a game
        release = item.get('release', {})
        ts = release.get('steam_release_date', 0)
        ts_date = datetime.fromtimestamp(ts, tz=_UTC).date() if ts and ts > 0 else None
        details[appid] = GameDetails(
            name=name,
            type=item.get('type', ''),
            display=release.get('coming_soon_display', '') or '',
            ts_date=ts_date,
        )
    return details


def main(argv=None, *, get=requests.get, now=None, sleep=time.sleep, out=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('-i', '--id', type=str, required=True)
    parser.add_argument('-d', '--include-dlc', action='store_true')
    parser.add_argument('-f', '--from-date', type=str, default=None)
    args = parser.parse_args(argv)

    if not args.id.isnumeric():
        print('Steam ID should be numeric.')
        return 0

    if now is None:
        now = datetime.now(_UTC)
    minimum_date = None
    if args.from_date is not None:
        if args.from_date.lower() == 'now':
            minimum_date = now.date()
        else:
            try:
                minimum_date = datetime.strptime(args.from_date, '%Y-%m-%d').date()
            except ValueError:
                print(f'Invalid minimum date: "{args.from_date}" (expected YYYY-MM-DD)')
                return 0

    wishlist = get_wishlist_appids(args.id, get)
    appids = wishlist.appids

    # Fetch details in batches. fetch_complete stays True only if every batch
    # succeeded — a partial fetch must not overwrite the outputs.
    fetch_complete = True
    wishlist_data = {}
    for i in range(0, len(appids), _GET_ITEMS_BATCH_SIZE):
        result = get_game_details(appids[i:i + _GET_ITEMS_BATCH_SIZE], get)
        if result is None:
            fetch_complete = False
            continue
        wishlist_data.update(result)
        sleep(3)

    # Classify every game and build the calendar.
    records = []
    cal = Calendar(creator='SteamWishlistCalendar')
    for appid, value in wishlist_data.items():
        kind, release_date = classify_release(value.display, value.ts_date, now.date())

        if minimum_date is not None and release_date is not None and release_date < minimum_date:
            continue

        records.append({
            'appid': int(appid),
            'name': value.name,
            'type': _STEAM_TYPE_NAMES.get(value.type, 'other'),
            'kind': kind,
            'date': release_date.isoformat() if release_date else None,
            'display': value.display,
        })

        if release_date is not None and (value.type != _DLC_TYPE or args.include_dlc):
            event = Event(uid=str(appid), summary=value.name,
                          description=f'https://store.steampowered.com/app/{appid}',
                          begin=datetime(release_date.year, release_date.month, release_date.day, tzinfo=_UTC),
                          categories=['game_release'])
            event.make_all_day()
            cal.events.append(event)

    records.sort(key=lambda r: r['appid'])

    # File outputs — atomic, and only when the fetch was complete.
    output_folder = Path('output') if out is None else out
    output_folder.mkdir(exist_ok=True)

    if not wishlist.ok or not fetch_complete:
        print(f'Incomplete fetch (wishlist_ok={wishlist.ok}, complete={fetch_complete}, '
              f'wishlisted={len(appids)}); keeping previous outputs.')
        _write_status(output_folder, now, 'failed', wishlist.error or 'DetailsFetchError',
                      _generation_in_place(output_folder))
        return 0

    unfetched = sorted(set(appids) - set(wishlist_data))
    dated = [r for r in records if r['date']]
    payload = {
        'generated_at': now.isoformat(),
        'steam_id': args.id,
        'counts': {
            'wishlisted': len(appids),
            'fetched': len(wishlist_data),
            'unfetched': len(unfetched),
            'dated': len(dated),
            'concrete': sum(1 for r in records if r['kind'] == 'concrete'),
        },
        'unfetched': unfetched,
        'games': records,
    }
    _atomic_write(str(output_folder / 'wishlist.json'),
                  json.dumps(payload, indent=2, ensure_ascii=False) + '\n')

    # successful.txt: human-readable, name-sorted, dated games only, trailing newline.
    lines = sorted((f"{r['name']}\t\t{r['date']}" for r in dated), key=str.lower)
    _atomic_write(str(output_folder / 'successful.txt'), '\n'.join(lines) + ('\n' if lines else ''))

    # concrete.txt: only games with a specific announced upcoming date — the
    # change-detection surface for "a game gained/changed a concrete release date".
    concrete = sorted((f"{r['name']}\t\t{r['date']}" for r in records if r['kind'] == 'concrete'),
                      key=str.lower)
    _atomic_write(str(output_folder / 'concrete.txt'), '\n'.join(concrete) + ('\n' if concrete else ''))

    _atomic_write(str(output_folder / 'wishlist.ics'), cal.serialize())
    _write_status(output_folder, now, 'ok', None, payload['generated_at'])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
