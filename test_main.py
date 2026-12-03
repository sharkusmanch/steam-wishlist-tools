import json
import urllib.parse
from datetime import datetime, timezone

import swc

NOW = datetime(2026, 6, 6, 12, 0, 0, tzinfo=timezone.utc)
FUTURE_TS = int(datetime(2026, 8, 3, tzinfo=timezone.utc).timestamp())
PAST_TS = int(datetime(2026, 5, 5, tzinfo=timezone.utc).timestamp())
OUTPUT_FILES = ('wishlist.json', 'successful.txt', 'concrete.txt', 'wishlist.ics')


class FakeResponse:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self._body = body

    def json(self):
        return self._body


def store_item(appid):
    if appid % 2:
        release = {'steam_release_date': FUTURE_TS, 'coming_soon_display': 'date_full'}
    else:
        release = {'steam_release_date': PAST_TS, 'coming_soon_display': ''}
    return {'appid': appid, 'name': f'Example Game {appid}', 'type': 0, 'release': release}


def make_get(appids, wishlist_status=200, items_status=200):
    def get(url, **kwargs):
        if 'GetWishlist' in url:
            body = {'response': {'items': [{'appid': a} for a in appids]}}
            return FakeResponse(wishlist_status, body)
        assert 'GetItems' in url
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        wanted = [i['appid'] for i in json.loads(query['input_json'][0])['ids']]
        return FakeResponse(items_status, {'response': {'store_items': [store_item(a) for a in wanted]}})
    return get


def run(tmp_path, get, sleep=lambda seconds: None, argv=('-i', '1')):
    return swc.main(list(argv), get=get, now=NOW, sleep=sleep, out=tmp_path)


def seed(tmp_path):
    contents = {}
    for name in OUTPUT_FILES:
        (tmp_path / name).write_bytes(f'previous {name}\n'.encode())
        contents[name] = (tmp_path / name).read_bytes()
    return contents


def test_writes_the_four_files(tmp_path):
    assert run(tmp_path, make_get([1001, 1002])) == 0

    for name in OUTPUT_FILES:
        assert (tmp_path / name).exists()
    payload = json.loads((tmp_path / 'wishlist.json').read_text(encoding='utf-8'))
    assert payload['counts'] == {'wishlisted': 2, 'fetched': 2, 'dated': 2, 'concrete': 1}
    assert payload['generated_at'] == NOW.isoformat()
    assert payload['steam_id'] == '1'
    assert [g['appid'] for g in payload['games']] == [1001, 1002]


def test_failed_batch_keeps_the_previous_outputs(tmp_path):
    before = seed(tmp_path)
    assert run(tmp_path, make_get([1001, 1002], items_status=500)) == 0
    assert {n: (tmp_path / n).read_bytes() for n in OUTPUT_FILES} == before


def test_failed_wishlist_read_keeps_the_previous_outputs(tmp_path):
    before = seed(tmp_path)
    assert run(tmp_path, make_get([1001, 1002], wishlist_status=500)) == 0
    assert {n: (tmp_path / n).read_bytes() for n in OUTPUT_FILES} == before


def test_sleeps_between_batches(tmp_path):
    sleeps = []
    assert run(tmp_path, make_get(list(range(1001, 1202))), sleep=sleeps.append) == 0
    assert sleeps == [3, 3]


def test_invalid_id_exits_zero_and_writes_nothing(tmp_path):
    assert run(tmp_path, make_get([1001]), argv=('-i', 'abc')) == 0
    assert list(tmp_path.iterdir()) == []


def test_invalid_from_date_exits_zero_and_writes_nothing(tmp_path):
    assert run(tmp_path, make_get([1001]), argv=('-i', '1', '-f', 'soon')) == 0
    assert list(tmp_path.iterdir()) == []


def test_existing_feed_shape_is_pinned(tmp_path):
    assert run(tmp_path, make_get([1001, 1002])) == 0

    payload = json.loads((tmp_path / 'wishlist.json').read_text(encoding='utf-8'))
    assert list(payload) == ['generated_at', 'steam_id', 'counts', 'games']
    assert list(payload['counts']) == ['wishlisted', 'fetched', 'dated', 'concrete']
    assert list(payload['games'][0]) == ['appid', 'name', 'type', 'kind', 'date', 'display']
    assert (tmp_path / 'successful.txt').read_text(encoding='utf-8') == (
        'Example Game 1001\t\t2026-08-03\nExample Game 1002\t\t2026-05-05\n')
    assert (tmp_path / 'concrete.txt').read_text(encoding='utf-8') == 'Example Game 1001\t\t2026-08-03\n'
