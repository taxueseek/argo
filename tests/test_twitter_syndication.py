"""单条推文读取：FxTwitter 主通道 + Guest GraphQL 降级、失败归因与补读次数。"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from engines_base import pop_failure_note
from engines_builders_intl import _build_twitter_syndication_engine, extract_tweet_id
import twitter_single_read as single
import x_guest_gql as gql

ID = '1585841080431321088'
FX_PRIMARY = {
    'code': 200,
    'status': {
        'id': ID,
        'text': 'the bird is freed',
        'author': {'screen_name': 'elonmusk', 'name': 'Elon Musk'},
        'media': {'all': [{}, {}]},
    },
}
GQL_FALLBACK = {
    'raw': {},
    'status': {
        'id': ID,
        'text': 'the bird is freed',
        'author': {'screen_name': 'elonmusk', 'name': 'Elon Musk'},
        'media': {'all': []},
    },
    'author': {'screen_name': 'elonmusk', 'name': 'Elon Musk'},
    'thread': [],
}


@pytest.mark.parametrize('query,expected', [
    (ID, ID), ('123456789', None), ('https://x.com/a/status/20', '20'),
    ('https://twitter.com/a/statuses/20?s=1', '20'), ('https://x.com/i/web/status/20', '20'),
    ('https://x.com/i/web/status?tweet_id=20', '20'), ('https://example.org/?id=20', None),
    ('https://notx.com/a/status/20', None), ('https://x.com/a/status/123abc', None),
])
def test_extract(query, expected):
    assert extract_tweet_id(query) == expected


@pytest.fixture
def run(monkeypatch):
    def invoke(primary_payload, fallback_result=None, *, query=ID):
        calls = []

        def get(url, *, headers, timeout, max_retries):
            assert max_retries == 0 and 0 < timeout <= 8
            calls.append(url)
            if isinstance(primary_payload, Exception):
                raise primary_payload
            if isinstance(primary_payload, int):
                raise single.FxTwitterError('HTTP failure', code=primary_payload)
            return (primary_payload if isinstance(primary_payload, bytes) else json.dumps(primary_payload).encode()), 200

        def fake_gql(tid, *, timeout=15.0):
            calls.append(f'gql:{tid}')
            if isinstance(fallback_result, Exception):
                raise fallback_result
            return fallback_result if fallback_result is not None else GQL_FALLBACK

        monkeypatch.setattr(single, 'http_get', get)
        monkeypatch.setattr(gql, 'get_status', fake_gql)
        pop_failure_note(single.ENGINE)
        rows = _build_twitter_syndication_engine({})(query)
        return rows, calls, pop_failure_note(single.ENGINE)
    return invoke


def test_primary_fxtwitter(run):
    rows, calls, note = run(FX_PRIMARY)
    assert len(calls) == 1 and calls[0] == f'https://api.fxtwitter.com/2/status/{ID}' and note is None
    assert rows[0]['url'] == f'https://x.com/elonmusk/status/{ID}'
    assert rows[0]['source'] == single.FX_SOURCE and '2 项媒体' in rows[0]['snippet']


def test_primary_recovers_x_article(run):
    art_payload = {
        'code': 200,
        'status': {
            'id': ID,
            'text': '',
            'author': {'screen_name': 'Write', 'name': 'Write'},
            'article': {
                'title': 'Introducing Articles on X',
                'content': {'blocks': [{'type': 'unstyled', 'text': 'Article body text', 'entityRanges': []}], 'entityMap': []},
            },
        },
    }
    rows, calls, note = run(art_payload)
    assert len(calls) == 1 and note is None
    assert 'Introducing Articles on X' in rows[0]['snippet']


def test_keyword_does_not_dial(run):
    assert run(FX_PRIMARY, query='not a tweet') == ([], [], None)


@pytest.mark.parametrize('primary', [408, 429, 503, {}, b'', b'{'])
def test_temporary_recovers_via_guest_gql(run, primary):
    rows, calls, note = run(primary, GQL_FALLBACK)
    assert len(calls) == 2 and calls[1] == f'gql:{ID}'
    assert note is None and rows[0]['source'] == single.GQL_SOURCE
    assert rows[0]['url'].endswith('/' + ID) and 'the bird is freed' in rows[0]['snippet']


@pytest.mark.parametrize('primary', [
    401, 403, 404, 410,
    {'code': 404},
    {'code': 200, 'status': {'__typename': 'TweetTombstone'}},
    {'code': 200, 'status': {'errors': [{'message': 'not authorized'}]}},
    b'<html>Sign in</html>',
    {'code': 200, 'status': {'id': '21', 'text': 'wrong', 'author': {'screen_name': 'elonmusk'}}},
    {'code': 200, 'status': {'id': ID, 'text': 'secret', 'author': {'screen_name': 'elonmusk', 'protected': True}}},
])
def test_terminal_does_not_fallback(run, primary):
    rows, calls, note = run(primary)
    assert rows == [] and len(calls) == 1 and note['reason'] == 'tweet-read-failed'


def test_fallback_failure_is_not_empty_success(run):
    rows, calls, note = run(503, gql.XGuestGqlError('protected account', kind='protected'))
    assert rows == [] and len(calls) == 2
    assert 'HTTP 503' in note['detail'] and single.GQL_SOURCE in note['detail']


def test_network_failure_vs_policy_refusal(run):
    failed = single.FxTwitterError('network')
    failed.__cause__ = TimeoutError()
    assert run(failed, GQL_FALLBACK)[0][0]['source'] == single.GQL_SOURCE
    rows, calls, note = run(single.FxTwitterError('policy'))
    assert not rows and len(calls) == 1 and 'refused' in note['detail']
