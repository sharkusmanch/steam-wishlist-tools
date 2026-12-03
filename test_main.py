import json
import os
import urllib.parse

import pytest
import requests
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


class NotJSON(FakeResponse):
    def json(self):
        raise requests.exceptions.JSONDecodeError('x', '', 0)


def make_get(appids, wishlist_status=200, items_status=200, wishlist_body=None,
             wishlist_raises=False, wishlist_response=None, missing=(), names=None):
    def get(url, **kwargs):
        if 'GetWishlist' in url:
            if wishlist_raises:
                raise RuntimeError('boom')
            if wishlist_response is not None:
                return wishlist_response
            body = wishlist_body
            if body is None:
                body = {'response': {'items': [{'appid': a} for a in appids]}}
            return FakeResponse(wishlist_status, body)
        assert 'GetItems' in url
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        wanted = [i['appid'] for i in json.loads(query['input_json'][0])['ids'] if i['appid'] not in missing]
        items = [store_item(a) for a in wanted]
        for item in items:  # names: {appid: the name answered, or NO_NAME to leave the field out}
            if names and item['appid'] in names:
                if names[item['appid']] is NO_NAME:
                    del item['name']
                else:
                    item['name'] = names[item['appid']]
        return FakeResponse(items_status, {'response': {'store_items': items}})
    return get


NO_NAME = object()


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
    assert payload['counts'] == {'wishlisted': 2, 'fetched': 2, 'unfetched': 0, 'dated': 2, 'concrete': 1}
    assert payload['generated_at'] == NOW.isoformat()
    assert payload['steam_id'] == '1'
    assert [g['appid'] for g in payload['games']] == [1001, 1002]


def test_failed_batch_keeps_the_previous_outputs(tmp_path):
    before = seed(tmp_path)
    assert run(tmp_path, make_get([1001, 1002], items_status=500)) == 0
    assert {n: (tmp_path / n).read_bytes() for n in OUTPUT_FILES} == before
    assert (tmp_path / 'status.json').exists()


def test_failed_wishlist_read_keeps_the_previous_outputs(tmp_path):
    before = seed(tmp_path)
    assert run(tmp_path, make_get([1001, 1002], wishlist_status=500)) == 0
    assert {n: (tmp_path / n).read_bytes() for n in OUTPUT_FILES} == before
    assert (tmp_path / 'status.json').exists()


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
    assert list(payload) == ['generated_at', 'steam_id', 'counts', 'unfetched', 'games']
    assert list(payload['counts']) == ['wishlisted', 'fetched', 'unfetched', 'dated', 'concrete']
    assert list(payload['games'][0]) == ['appid', 'name', 'type', 'kind', 'date', 'display']
    assert (tmp_path / 'successful.txt').read_text(encoding='utf-8') == (
        'Example Game 1001\t\t2026-08-03\nExample Game 1002\t\t2026-05-05\n')
    assert (tmp_path / 'concrete.txt').read_text(encoding='utf-8') == 'Example Game 1001\t\t2026-08-03\n'


def status_of(tmp_path):
    return json.loads((tmp_path / 'status.json').read_text(encoding='utf-8'))


def feed_of(tmp_path):
    return json.loads((tmp_path / 'wishlist.json').read_text(encoding='utf-8'))


def test_details_missing_for_one_id_are_named(tmp_path):
    assert run(tmp_path, make_get([1001, 1002, 1003], missing={1002})) == 0
    feed = feed_of(tmp_path)
    assert feed['unfetched'] == [1002]
    assert feed['counts']['unfetched'] == 1
    assert feed['counts']['fetched'] == 2
    assert status_of(tmp_path) == {'attempt_at': NOW.isoformat(), 'outcome': 'ok', 'error': None,
                                   'generation': feed['generated_at']}


def test_everything_fetched_has_an_empty_unfetched_list(tmp_path):
    assert run(tmp_path, make_get([1001, 1002])) == 0
    assert feed_of(tmp_path)['unfetched'] == []


def test_a_validated_empty_wishlist_publishes_a_zero_entry_feed(tmp_path):
    run(tmp_path, make_get([1001, 1002]))
    assert run(tmp_path, make_get([], wishlist_body={'response': {}})) == 0
    feed = feed_of(tmp_path)
    assert feed['games'] == []
    assert feed['unfetched'] == []
    assert feed['counts']['wishlisted'] == 0
    assert status_of(tmp_path)['outcome'] == 'ok'


FAILED_READS = [
    ('RequestError', dict(wishlist_raises=True)),
    ('HTTPError', dict(wishlist_status=500)),
    ('NotJSON', dict(wishlist_response=NotJSON(200))),
    ('UnexpectedShape', dict(wishlist_body=[])),
    ('UnexpectedShape', dict(wishlist_body={'response': []})),
    ('UnexpectedShape', dict(wishlist_body={'response': {'items': [{'id': 5}, 'x']}})),
    ('UnexpectedShape', dict(wishlist_body={'response': {'items': [{'appid': 1001}, {'name': 'no id'}]}})),
    ('UnexpectedShape', dict(wishlist_body={'response': {'items': [{'appid': True}]}})),
]


@pytest.mark.parametrize('error,kwargs', FAILED_READS)
def test_failed_reads_are_told_apart_and_keep_the_feed(tmp_path, error, kwargs):
    run(tmp_path, make_get([1001, 1002]))
    generation = feed_of(tmp_path)['generated_at']
    before = {n: (tmp_path / n).read_bytes() for n in OUTPUT_FILES}
    later = datetime(2026, 6, 6, 12, 15, 0, tzinfo=timezone.utc)

    assert swc.main(['-i', '1'], get=make_get([1001], **kwargs), now=later,
                    sleep=lambda s: None, out=tmp_path) == 0

    assert {n: (tmp_path / n).read_bytes() for n in OUTPUT_FILES} == before
    assert status_of(tmp_path) == {'attempt_at': later.isoformat(), 'outcome': 'failed',
                                   'error': error, 'generation': generation}


def test_failed_batch_reports_details_fetch_error(tmp_path):
    run(tmp_path, make_get([1001, 1002]))
    generation = feed_of(tmp_path)['generated_at']
    assert run(tmp_path, make_get([1001, 1002], items_status=500)) == 0
    status = status_of(tmp_path)
    assert (status['outcome'], status['error'], status['generation']) == (
        'failed', 'DetailsFetchError', generation)


def test_status_without_any_previous_feed(tmp_path):
    assert run(tmp_path, make_get([1001], wishlist_status=500)) == 0
    assert status_of(tmp_path)['generation'] is None


def test_status_with_a_corrupt_previous_feed(tmp_path):
    (tmp_path / 'wishlist.json').write_text('{not json')
    assert run(tmp_path, make_get([1001], wishlist_status=500)) == 0
    assert status_of(tmp_path)['generation'] is None


def test_duplicate_ids_are_counted_once(tmp_path):
    assert run(tmp_path, make_get([1001, 1001, 1002])) == 0
    assert feed_of(tmp_path)['counts']['wishlisted'] == 2


def test_status_is_the_last_file_written(tmp_path, monkeypatch):
    targets = []
    real = os.replace
    monkeypatch.setattr(os, 'replace', lambda src, dst: (targets.append(str(dst)), real(src, dst))[1])
    assert run(tmp_path, make_get([1001, 1002])) == 0
    assert targets[-1].endswith('status.json')


@pytest.mark.parametrize('name', [NO_NAME, None, '', '   '])
def test_an_item_without_a_name_is_unfetched_not_a_game(tmp_path, name):
    assert run(tmp_path, make_get([1001, 1002, 1003], names={1002: name})) == 0
    feed = feed_of(tmp_path)
    assert [g['appid'] for g in feed['games']] == [1001, 1003]
    assert feed['unfetched'] == [1002]
    assert feed['counts'] == {'wishlisted': 3, 'fetched': 2, 'unfetched': 1, 'dated': 2, 'concrete': 2}
    assert status_of(tmp_path)['outcome'] == 'ok'
