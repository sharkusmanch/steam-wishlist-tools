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


# --- pinned bytes, `-f now`, and the gaps between the writes -------------------------

PINNED_JSON = (
    '{\n'
    '  "generated_at": "2026-06-06T12:00:00+00:00",\n'
    '  "steam_id": "1",\n'
    '  "counts": {\n'
    '    "wishlisted": 2,\n'
    '    "fetched": 2,\n'
    '    "unfetched": 0,\n'
    '    "dated": 2,\n'
    '    "concrete": 1\n'
    '  },\n'
    '  "unfetched": [],\n'
    '  "games": [\n'
    '    {\n'
    '      "appid": 1001,\n'
    '      "name": "Example Game 1001",\n'
    '      "type": "game",\n'
    '      "kind": "concrete",\n'
    '      "date": "2026-08-03",\n'
    '      "display": "date_full"\n'
    '    },\n'
    '    {\n'
    '      "appid": 1002,\n'
    '      "name": "Example Game 1002",\n'
    '      "type": "game",\n'
    '      "kind": "released",\n'
    '      "date": "2026-05-05",\n'
    '      "display": ""\n'
    '    }\n'
    '  ]\n'
    '}\n'
)
# The calendar has no trailing line break: the library's serialize() ends at END:VCALENDAR.
PINNED_ICS = (
    'BEGIN:VCALENDAR\r\n'
    'VERSION:2.0\r\n'
    'PRODID:SteamWishlistCalendar\r\n'
    'BEGIN:VEVENT\r\n'
    'DTSTART;VALUE=DATE:20260803\r\n'
    'DTEND;VALUE=DATE:20260804\r\n'
    'SUMMARY:Example Game 1001\r\n'
    'UID:1001\r\n'
    'DESCRIPTION:https://store.steampowered.com/app/1001\r\n'
    'DTSTAMP:20260606T120000Z\r\n'
    'CATEGORIES:game_release\r\n'
    'END:VEVENT\r\n'
    'BEGIN:VEVENT\r\n'
    'DTSTART;VALUE=DATE:20260505\r\n'
    'DTEND;VALUE=DATE:20260506\r\n'
    'SUMMARY:Example Game 1002\r\n'
    'UID:1002\r\n'
    'DESCRIPTION:https://store.steampowered.com/app/1002\r\n'
    'DTSTAMP:20260606T120000Z\r\n'
    'CATEGORIES:game_release\r\n'
    'END:VEVENT\r\n'
    'END:VCALENDAR'
)


@pytest.fixture
def fixed_dtstamp():
    """The ics library stamps each event with the wall clock, not with ``now``; fix it at NOW."""
    from ics.event import default_dtstamp_factory
    token = default_dtstamp_factory.set(lambda: NOW)
    yield
    default_dtstamp_factory.reset(token)


def test_the_bytes_of_all_four_files_are_pinned(tmp_path, fixed_dtstamp):
    assert run(tmp_path, make_get([1001, 1002])) == 0

    assert (tmp_path / 'wishlist.json').read_bytes() == PINNED_JSON.encode('utf-8')
    assert (tmp_path / 'successful.txt').read_bytes() == (
        b'Example Game 1001\t\t2026-08-03\nExample Game 1002\t\t2026-05-05\n')
    assert (tmp_path / 'concrete.txt').read_bytes() == b'Example Game 1001\t\t2026-08-03\n'
    assert (tmp_path / 'wishlist.ics').read_bytes() == PINNED_ICS.encode('utf-8')
    assert (tmp_path / 'status.json').read_bytes() == (
        b'{"attempt_at": "2026-06-06T12:00:00+00:00", "outcome": "ok", "error": null, '
        b'"generation": "2026-06-06T12:00:00+00:00"}\n')


def test_from_date_now_drops_what_was_released_before_today(tmp_path):
    assert run(tmp_path, make_get([1001, 1002]), argv=('-i', '1', '-f', 'now')) == 0

    feed = feed_of(tmp_path)
    assert [g['appid'] for g in feed['games']] == [1001]  # 1002 came out 2026-05-05, before NOW
    assert feed['counts']['wishlisted'] == 2  # the wishlist itself is not filtered
    assert feed['counts']['fetched'] == 2
    assert feed['counts']['dated'] == 1
    assert (tmp_path / 'successful.txt').read_text(encoding='utf-8') == 'Example Game 1001\t\t2026-08-03\n'
    assert 'UID:1002' not in (tmp_path / 'wishlist.ics').read_text(encoding='utf-8')


def test_from_date_now_is_case_insensitive_and_keeps_a_game_released_today(tmp_path):
    release_day = datetime(2026, 8, 3, 23, 59, 0, tzinfo=timezone.utc)  # 1001 comes out this day

    assert swc.main(['-i', '1', '-f', 'NOW'], get=make_get([1001]), now=release_day,
                    sleep=lambda s: None, out=tmp_path) == 0

    assert [g['appid'] for g in feed_of(tmp_path)['games']] == [1001]


def refuse_writing(monkeypatch, name, failure):
    """Make ``_atomic_write`` raise ``failure`` for the file called ``name``; the rest are written."""
    real = swc._atomic_write

    def refusing(path, text):
        if os.path.basename(path) == name:
            raise failure
        real(path, text)

    monkeypatch.setattr(swc, '_atomic_write', refusing)


def test_an_error_after_the_feed_is_written_leaves_a_new_feed_beside_the_old_status(
        tmp_path, monkeypatch):
    run(tmp_path, make_get([1001]))  # an earlier run, 15 minutes before
    old_status = (tmp_path / 'status.json').read_bytes()
    old_text = (tmp_path / 'successful.txt').read_bytes()
    later = datetime(2026, 6, 6, 12, 15, 0, tzinfo=timezone.utc)
    refuse_writing(monkeypatch, 'successful.txt', RuntimeError('boom'))

    with pytest.raises(RuntimeError):  # uncaught: the process exits non-zero with a traceback
        swc.main(['-i', '1'], get=make_get([1001, 1002]), now=later, sleep=lambda s: None,
                 out=tmp_path)

    assert feed_of(tmp_path)['generated_at'] == later.isoformat()  # the new feed is in place
    assert feed_of(tmp_path)['counts']['wishlisted'] == 2
    assert (tmp_path / 'status.json').read_bytes() == old_status  # the status is the earlier run's
    assert status_of(tmp_path)['generation'] == NOW.isoformat()
    assert (tmp_path / 'successful.txt').read_bytes() == old_text  # and the rest are still old
    assert not [p for p in tmp_path.iterdir() if p.suffix == '.tmp']


def test_a_status_that_cannot_be_written_after_the_data_leaves_the_old_status_beside_new_data(
        tmp_path, monkeypatch):
    run(tmp_path, make_get([1001]))
    old_status = (tmp_path / 'status.json').read_bytes()
    later = datetime(2026, 6, 6, 12, 15, 0, tzinfo=timezone.utc)
    refuse_writing(monkeypatch, 'status.json', OSError('disk full'))

    with pytest.raises(OSError):  # not caught: the run exits non-zero
        swc.main(['-i', '1'], get=make_get([1001, 1002]), now=later, sleep=lambda s: None,
                 out=tmp_path)

    assert feed_of(tmp_path)['generated_at'] == later.isoformat()
    assert feed_of(tmp_path)['counts']['wishlisted'] == 2
    assert (tmp_path / 'successful.txt').read_text(encoding='utf-8') == (
        'Example Game 1001\t\t2026-08-03\nExample Game 1002\t\t2026-05-05\n')
    assert (tmp_path / 'status.json').read_bytes() == old_status


def test_an_unhandled_error_before_any_write_leaves_the_previous_ok_status(tmp_path):
    run(tmp_path, make_get([1001]))
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}

    def exploding_sleep(seconds):
        raise RuntimeError('boom')

    with pytest.raises(RuntimeError):
        run(tmp_path, make_get([1001, 1002]), sleep=exploding_sleep)

    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before  # no failed status
    assert status_of(tmp_path)['outcome'] == 'ok'


@pytest.mark.parametrize('previous', [
    '{"generated_at": null}',
    '{"generated_at": 5}',
    '{"generated_at": true}',
    '{"generated_at": ["2026-06-06T12:00:00+00:00"]}',
    '{"generated_at": {"at": "x"}}',
    '{"steam_id": "1"}',
    '[1, 2]',
    '"a string"',
    'null',
    '5',
], ids=['null', 'int', 'bool', 'list', 'dict', 'no-key', 'top-list', 'top-string', 'top-null', 'top-int'])
def test_a_previous_feed_without_a_string_generated_at_gives_a_null_generation(tmp_path, previous):
    (tmp_path / 'wishlist.json').write_text(previous, encoding='utf-8')

    assert run(tmp_path, make_get([1001], wishlist_status=500)) == 0

    assert status_of(tmp_path) == {'attempt_at': NOW.isoformat(), 'outcome': 'failed',
                                   'error': 'HTTPError', 'generation': None}
    assert (tmp_path / 'wishlist.json').read_text(encoding='utf-8') == previous  # left alone
