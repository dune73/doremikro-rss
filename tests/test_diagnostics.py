"""Integration tests: exercise the real parser, HTTP request flow and RSS writer.

All HTTP is intercepted by a requests adapter. No BR/network calls are made.
"""
import argparse
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO, BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import requests
from requests.adapters import BaseAdapter

from update_feed import SOURCE, ARCHIVE, cli, main, episode_links, positive_int, safe_url, page

BASE = SOURCE.rsplit('/', 1)[0] + '/'
CDN = 'https://cdn-storage.br.de/'
FEED = 'https://example.github.io/doremikro-rss/feed.xml'


def homepage(dates=(6, 5, 4, 3)):
    return ''.join(f'<h3><a href="{BASE}episode-{i}.html">Do Re Mikro am {day:02d}.12.26 Episode {i}</a></h3>' for i, day in enumerate(dates, 1))


class FixtureAdapter(BaseAdapter):
    def __init__(self, home=None, archive="", status=200, omit_audio=(), duplicate=False, bad_audio=False):
        self.home = homepage() if home is None else home
        self.archive = archive
        self.status = status
        self.omit_audio = omit_audio
        self.duplicate = duplicate
        self.bad_audio = bad_audio
        self.calls = []

    def send(self, request, **kwargs):
        self.calls.append((request.method, request.url, request.headers.get('Range'), kwargs.get('stream')))
        response = requests.Response()
        response.request = request
        response.url = request.url
        response.status_code = 200
        response.encoding = 'utf-8'
        response.headers['Content-Type'] = 'text/html; charset=utf-8'
        body = b''
        if request.url == SOURCE:
            response.status_code = self.status
            response.headers['Content-Type'] = 'text/html'
            response.encoding = 'ISO-8859-1'
            body = self.home.encode('utf-8')
        elif request.url == ARCHIVE:
            body = self.archive.encode()
        elif request.url.startswith(BASE + 'episode-'):
            i = int(request.url.rsplit('-', 1)[1].split('.')[0])
            audio = f'{CDN}{1 if self.duplicate else i}.mp3'
            if i not in self.omit_audio:
                body = f'<a href="{audio}" download>Download</a>'.encode()
        elif request.url.startswith(CDN):
            i = int(request.url.rsplit('/', 1)[1].split('.')[0])
            response.headers['Content-Type'] = 'audio/mpeg'
            if self.bad_audio:
                response.status_code = 404
            elif request.method == 'HEAD' and i == 2:
                response.status_code = 405
            elif request.method == 'HEAD':
                response.headers['Content-Length'] = '123456'
            else:
                if request.headers.get('Range') != 'bytes=0-0' or not kwargs.get('stream'):
                    raise AssertionError('Expected streamed one-byte Range request')
                response.status_code = 206
                response.headers['Content-Range'] = 'bytes 0-0/7654321'
                response.headers['Content-Length'] = '1'
                body = b'x'
        else:
            raise AssertionError(f'Unexpected network URL: {request.url}')
        response._content = body
        response.raw = BytesIO(body)
        return response

    def close(self):
        pass


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name) / 'feed.xml'

    def run_fixture(self, adapter, count=3, entry=main):
        s = requests.Session()
        s.mount('https://', adapter)
        s.mount('http://', adapter)
        args = ['update_feed.py', '--feed-url', FEED, '--episodes', str(count), '--output', str(self.output), '--debug']
        with patch('sys.argv', args), patch('update_feed.session', return_value=s):
            return entry()

    def test_complete_http_and_xml_pipeline(self):
        fixture = FixtureAdapter()
        with self.assertLogs('doremikro', level='DEBUG') as logs:
            self.run_fixture(fixture, count=4)
        root = ET.parse(self.output)
        items = root.findall('./channel/item')
        self.assertEqual(len(items), 4)
        self.assertEqual([i.findtext('title') for i in items], ['Episode 1','Episode 2','Episode 3','Episode 4'])
        self.assertEqual([i.find('enclosure').get('length') for i in items], ['123456','7654321','123456','123456'])
        self.assertIn(('GET', CDN+'2.mp3', 'bytes=0-0', True), fixture.calls)
        self.assertNotIn(('GET', CDN+'1.mp3', None, False), fixture.calls)
        message = '\n'.join(logs.output)
        for fragment in ('Phase 1/4', 'distinct dated episodes=4 requested=4', 'status=405', 'Content-Range: 7654321', 'RSS validation passed: 4 items', 'SHA256='):
            self.assertIn(fragment, message)
        before = self.output.read_bytes()
        mtime = self.output.stat().st_mtime_ns
        with self.assertLogs('doremikro', level='INFO') as repeated:
            self.run_fixture(FixtureAdapter(), count=4)
        self.assertIn('already up to date', '\n'.join(repeated.output))
        self.assertEqual(self.output.read_bytes(), before)
        self.assertEqual(self.output.stat().st_mtime_ns, mtime)

    def test_archive_fallback_deduplicates_and_sorts(self):
        fixture = FixtureAdapter(home=homepage((6,5,4)), archive=homepage((6,5,4,3,2,1)))
        with self.assertLogs('doremikro', level='INFO') as logs:
            self.run_fixture(fixture, count=5)
        items = ET.parse(self.output).findall('./channel/item')
        self.assertEqual([i.findtext('title') for i in items], [f'Episode {i}' for i in range(1,6)])
        self.assertIn(('GET', ARCHIVE, None, False), fixture.calls)
        self.assertIn('Combined homepage/archive: 6 distinct dated episodes; requested=5', '\n'.join(logs.output))

    def test_count_too_high_logs_available_and_preserves_feed(self):
        with self.assertLogs('doremikro'):
            self.run_fixture(FixtureAdapter())
        old = self.output.read_bytes()
        with self.assertLogs('doremikro', level='DEBUG') as logs, self.assertRaisesRegex(RuntimeError, 'Requested 7.*found 4'):
            self.run_fixture(FixtureAdapter(), count=7)
        self.assertIn('distinct dated episodes=4 requested=7', '\n'.join(logs.output))
        self.assertEqual(self.output.read_bytes(), old)

    def test_missing_audio_preserves_feed_and_reports_episode(self):
        with self.assertLogs('doremikro'):
            self.run_fixture(FixtureAdapter())
        old = self.output.read_bytes()
        with self.assertLogs('doremikro', level='INFO') as logs, self.assertRaisesRegex(RuntimeError, '0 candidates tried'):
            self.run_fixture(FixtureAdapter(omit_audio=(2,)))
        self.assertIn("Episode 'Episode 2': 0 distinct BR MP3", '\n'.join(logs.output))
        self.assertEqual(self.output.read_bytes(), old)

    def test_duplicate_audio_does_not_overwrite(self):
        with self.assertLogs('doremikro'):
            self.run_fixture(FixtureAdapter())
        old = self.output.read_bytes()
        with self.assertLogs('doremikro'), self.assertRaisesRegex(RuntimeError, 'Duplicate MP3 URLs'):
            self.run_fixture(FixtureAdapter(duplicate=True))
        self.assertEqual(self.output.read_bytes(), old)

    def test_stale_homepage_does_not_overwrite(self):
        with self.assertLogs('doremikro'):
            self.run_fixture(FixtureAdapter())
        old = self.output.read_bytes()
        with self.assertLogs('doremikro'), self.assertRaisesRegex(RuntimeError, 'older than the existing feed'):
            self.run_fixture(FixtureAdapter(home=homepage((5,4,3,2))))
        self.assertEqual(self.output.read_bytes(), old)

    def test_http_failure_annotation_and_nonzero_exit(self):
        out = StringIO()
        with patch.dict('os.environ', {'GITHUB_ACTIONS':'true'}), redirect_stdout(out), self.assertLogs('doremikro', level='DEBUG') as logs:
            code = self.run_fixture(FixtureAdapter(status=403), entry=cli)
        self.assertEqual(code, 1)
        message = '\n'.join(logs.output)
        self.assertIn('status=403', message)
        self.assertIn('Traceback', message)
        self.assertIn('HTTPError', message)
        self.assertIn('::error title=Do Re Mikro RSS update failed::HTTPError', out.getvalue())
        self.assertFalse(self.output.exists())

    def test_bad_audio_status(self):
        with self.assertLogs('doremikro', level='INFO') as logs, self.assertRaisesRegex(RuntimeError, '1 candidates tried'):
            self.run_fixture(FixtureAdapter(bad_audio=True), count=1)
        self.assertIn('status=404', '\n'.join(logs.output))
        self.assertFalse(self.output.exists())

    def test_invalid_cli_count_and_missing_https(self):
        for args in (['--episodes','0','--feed-url',FEED], ['--episodes','1','--feed-url','http://localhost/feed.xml']):
            with patch('sys.argv', ['update_feed.py']+args), redirect_stderr(StringIO()) as err, self.assertRaises(SystemExit) as exc:
                main()
            self.assertEqual(exc.exception.code, 2)
            self.assertIn('error:', err.getvalue())

    def test_date_only_anchor_can_use_accessible_title(self):
        raw = '<a href="episode-1.html" title="Do Re Mikro am 06.12.26 Actual title">Do Re Mikro am 06.12.26</a>'
        with self.assertLogs('doremikro'):
            links = episode_links(raw, count=1)
        self.assertEqual(links[0][1], 'Actual title')

    def test_debug_logs_unmatched_anchor(self):
        raw = '<a href="episode-1.html">New layout</a>'
        with self.assertLogs('doremikro', level='DEBUG') as logs, self.assertRaises(RuntimeError):
            episode_links(raw, count=1)
        self.assertIn('No usable date/title', '\n'.join(logs.output))
        self.assertIn('New layout', '\n'.join(logs.output))

    def test_utf8_html_without_http_charset(self):
        home = '<meta charset="UTF-8"><a href="episode-1.html">Do Re Mikro am 06.12.26 Träume und Wünsche</a>'
        with self.assertLogs('doremikro', level='DEBUG') as logs:
            self.run_fixture(FixtureAdapter(home=home), count=1)
        self.assertEqual(ET.parse(self.output).findtext('./channel/item/title'), 'Träume und Wünsche')
        self.assertIn('decoded=utf-8', '\n'.join(logs.output).lower())

    def test_safe_url_and_positive_count(self):
        self.assertEqual(safe_url('https://abc:secret@example.org/path?token=secret#x'), 'https://example.org/path')
        for value in (True, 1.5, 0, 'not-a-number'):
            with self.assertRaises(argparse.ArgumentTypeError):
                positive_int(value)


if __name__ == '__main__':
    unittest.main()
