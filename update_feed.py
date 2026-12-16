"""Build an unofficial, rolling RSS feed from BR's public Do Re Mikro homepage."""
import argparse
import html
import hashlib
import logging
import os
import sys
import time
import re
from datetime import datetime
from email.utils import format_datetime, parsedate_to_datetime
from email.message import Message
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup, UnicodeDammit
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

LOG = logging.getLogger("doremikro")
DEFAULT_EPISODE_COUNT = 3
SOURCE = 'https://www.br.de/kinder/hoeren/doremikro/index.html'
ARCHIVE = 'https://www.br.de/kinder/hoeren/doremikro/doremikro-zum-nachhoeren-archiv-100.html'
DATE = re.compile(r'Do\s+Re\s+Mikro\s+am\s+(\d{1,2}\.\d{1,2}\.\d{2,4})\s*[:–-]?\s*(.*)', re.I)
MP3 = re.compile(r'https?://[^\s<>"\'\\]+?\.mp3(?:\?[^\s<>"\'\\]*)?', re.I)
ITUNES = 'http://www.itunes.com/dtds/podcast-1.0.dtd'
ATOM = 'http://www.w3.org/2005/Atom'
ET.register_namespace('itunes', ITUNES)
ET.register_namespace('atom', ATOM)

def session():
    s = requests.Session()
    s.headers.update({'User-Agent': 'DoReMikroRSS/1.0 (unofficial personal podcast feed)', 'Accept-Encoding': 'identity'})
    s.mount('https://', HTTPAdapter(max_retries=Retry(total=2, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504], allowed_methods=['GET', 'HEAD'])))
    return s

def safe_url(url):
    """Log the public host/path, never URL credentials, queries or fragments."""
    parts = urlsplit(str(url))
    return f'{parts.scheme}://{parts.hostname or "?"}{parts.path}'


def response_details(r):
    return 'status=%s final=%s type=%r length=%r range=%r' % (
        r.status_code, safe_url(r.url), r.headers.get('Content-Type', ''),
        r.headers.get('Content-Length', ''), r.headers.get('Content-Range', ''))


def page(s, url):
    started = time.monotonic()
    LOG.info('GET HTML %s', safe_url(url))
    r = s.get(url, timeout=(15, 40))
    LOG.info('GET HTML response %s elapsed=%.2fs', response_details(r), time.monotonic() - started)
    r.raise_for_status()
    # BR sometimes serves UTF-8 HTML without an HTTP charset. requests then
    # defaults to ISO-8859-1, corrupting German titles. Respect an explicit
    # charset, otherwise detect the encoding from the HTML bytes/meta tags.
    headers = Message()
    headers['Content-Type'] = r.headers.get('Content-Type', 'text/html')
    charset = headers.get_content_charset()
    decoded = UnicodeDammit(r.content, known_definite_encodings=[charset] if charset else [], is_html=True)
    if decoded.unicode_markup is None:
        raise RuntimeError(f'Unable to decode HTML from {safe_url(url)}')
    LOG.debug('HTML body received: %d bytes; HTTP charset=%s requests encoding=%s decoded=%s',
              len(r.content), charset, r.encoding, decoded.original_encoding)
    return decoded.unicode_markup, r.url

def clean(t):
    return ' '.join(t.split())

def positive_int(value):
    try:
        count = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError('episode count must be a positive integer')
    if isinstance(value, bool) or not isinstance(value, (str, int)) or count < 1:
        raise argparse.ArgumentTypeError('episode count must be a positive integer')
    return count

def episode_links(raw, base=SOURCE, count=DEFAULT_EPISODE_COUNT, *, strict=True):
    count = positive_int(count)
    LOG.info('Discovering episodes: requested=%d source=%s', count, safe_url(base))
    soup = BeautifulSoup(raw, 'html.parser')
    found = {}
    anchors = soup.find_all('a', href=True)
    eligible = 0
    unmatched = 0
    for a in anchors:
        url = urljoin(base, a['href']).split('#')[0].split('?')[0]
        p = urlsplit(url)
        if p.hostname not in ('www.br.de', 'br.de') or '/kinder/hoeren/doremikro/' not in p.path or not p.path.endswith('.html'):
            continue
        eligible += 1
        heading = a.find_parent(['h1', 'h2', 'h3', 'h4', 'h5'])
        candidates = [a.get_text(' ', strip=True), a.get('title', ''), a.get('aria-label', ''), heading.get_text(' ', strip=True) if heading else '']
        matched = False
        for text in candidates:
            m = DATE.search(clean(text))
            if not m:
                continue
            date, title = m.groups()
            # Broadcast date is shown by BR; use midnight Berlin time.
            try:
                dt = datetime.strptime(date, '%d.%m.%Y' if len(date.split('.')[-1]) == 4 else '%d.%m.%y').replace(tzinfo=ZoneInfo('Europe/Berlin'))
            except ValueError:
                LOG.debug('Invalid broadcast date %r at %s', date, safe_url(url))
                continue
            title = title.strip(' :-–')
            if not title:
                # The accessible title or parent heading may contain the rest.
                continue
            matched = True
            if url not in found or len(title) < len(found[url][1]):
                found[url] = (dt, title, url)
            break
        if not matched:
            unmatched += 1
            if unmatched <= 20:
                LOG.debug('No usable date/title for %s; anchor text/title/aria/heading=%r', safe_url(url), [clean(t)[:180] for t in candidates])
    ordered = sorted(found.values(), key=lambda x: x[0], reverse=True)
    LOG.info('Episode discovery: HTML anchors=%d BR episode-path anchors=%d unmatched=%d distinct dated episodes=%d requested=%d', len(anchors), eligible, unmatched, len(ordered), count)
    for i, (dt, title, url) in enumerate(ordered, 1):
        LOG.info('Discovered [%d/%d] %s %r %s%s', i, len(ordered), dt.date(), title, safe_url(url), ' [selected]' if i <= count else '')
    if strict and len(ordered) < count:
        raise RuntimeError(f'Requested {count} dated Do Re Mikro episode links, found {len(ordered)}; lower EPISODE_COUNT/--episodes or check BR page layout. Existing feed is unchanged.')
    return ordered[:count] if strict else ordered

def latest_episode_links(s, count):
    raw, base = page(s, SOURCE)
    links = episode_links(raw, base, count, strict=False)
    if len(links) < count:
        LOG.info('Homepage has %d/%d requested episodes; checking official BR archive %s', len(links), count, ARCHIVE)
        raw, base = page(s, ARCHIVE)
        archived = episode_links(raw, base, count, strict=False)
        # Prefer the homepage's metadata for duplicate episode URLs.
        combined = {link[2]: link for link in archived}
        combined.update({link[2]: link for link in links})
        links = sorted(combined.values(), key=lambda x: x[0], reverse=True)
        LOG.info('Combined homepage/archive: %d distinct dated episodes; requested=%d', len(combined), count)
    if len(links) < count:
        raise RuntimeError(f'Requested {count} dated Do Re Mikro episode links, found {len(links)} across BR homepage and archive; lower EPISODE_COUNT/--episodes or check BR page layout. Existing feed is unchanged.')
    links = links[:count]
    LOG.info('Final selection: %d episodes', len(links))
    for i, (dt, title, url) in enumerate(links, 1):
        LOG.info('Selected [%d/%d] %s %r %s', i, len(links), dt.date(), title, safe_url(url))
    return links


def is_br_mp3(url):
    p = urlsplit(url)
    host = p.hostname or ''
    return p.scheme == 'https' and p.path.lower().endswith('.mp3') and (host == 'br.de' or host.endswith('.br.de') or host == 'br-online.de' or host.endswith('.br-online.de'))

def audio_candidates(raw, base):
    soup = BeautifulSoup(raw, 'html.parser')
    preferred, other = [], []
    for tag in soup.find_all(['a', 'audio', 'source', 'meta']):
        for attr in ('href', 'src', 'content', 'data-src'):
            value = tag.get(attr)
            if not isinstance(value, str):
                continue
            url = urljoin(base, value)
            if is_br_mp3(url):
                label = (tag.get_text(' ', strip=True) + ' ' + str(tag.get('title', ''))).lower()
                target = preferred if tag.has_attr('download') or 'download' in label or 'herunterladen' in label else other
                target.append(url)
    # BR players may put MP3 URLs inside JSON rather than HTML links.
    decoded = html.unescape(raw).replace(r'\/', '/').replace(r'\u002F', '/').replace(r'\u002f', '/').replace(r'\u0026', '&')
    other.extend(u for u in MP3.findall(decoded) if is_br_mp3(u))
    return list(dict.fromkeys(preferred + other))

def audio_length(s, url):
    # HEAD or a one-byte Range request: never download or rehost the full file.
    LOG.info('HEAD MP3 %s', safe_url(url))
    try:
        with s.head(url, allow_redirects=True, timeout=(15, 30)) as r:
            LOG.info('HEAD response %s', response_details(r))
            size = r.headers.get('Content-Length', '')
            mime = r.headers.get('Content-Type', '').lower()
            if r.status_code == 200 and size.isdigit() and int(size) > 0 and ('audio/' in mime or 'octet-stream' in mime):
                LOG.info('Verified MP3 length via HEAD: %s bytes', size)
                return int(size)
            LOG.warning('HEAD did not provide a usable total audio length; trying a one-byte Range request')
    except requests.RequestException as exc:
        LOG.warning('HEAD failed (%s: %s); trying Range', type(exc).__name__, exc)
    LOG.info('GET Range bytes=0-0 %s', safe_url(url))
    with s.get(url, headers={'Range': 'bytes=0-0'}, stream=True, timeout=(15, 30)) as r:
        LOG.info('Range response %s', response_details(r))
        r.raise_for_status()
        mime = r.headers.get('Content-Type', '').lower()
        if 'audio/' not in mime and 'octet-stream' not in mime:
            raise ValueError(f'Unexpected media type: {mime}')
        if r.status_code == 206:
            m = re.fullmatch(r'bytes\s+\d+-\d+/(\d+)', r.headers.get('Content-Range', ''))
            if m and int(m.group(1)) > 0:
                LOG.info('Verified MP3 length via Content-Range: %s bytes', m.group(1))
                return int(m.group(1))
        elif r.status_code == 200:
            size = r.headers.get('Content-Length', '')
            if size.isdigit() and int(size) > 0:
                LOG.info('Verified MP3 length via full-response headers: %s bytes', size)
                return int(size)
    raise ValueError('No reliable audio size in response headers')


def fetch_episode(s, dt, title, url):
    raw, base = page(s, url)
    candidates = audio_candidates(raw, base)
    LOG.info('Episode %r: %d distinct BR MP3 candidate(s)', title, len(candidates))
    for i, audio in enumerate(candidates, 1):
        LOG.info('Trying audio [%d/%d] %s', i, len(candidates), safe_url(audio))
        try:
            size = audio_length(s, audio)
            LOG.info('Selected audio for %r: %s (%d bytes)', title, safe_url(audio), size)
            return dt, title, url, audio, size
        except (requests.RequestException, ValueError) as exc:
            LOG.warning('Could not validate audio %s: %s: %s', safe_url(audio), type(exc).__name__, exc)
    if not candidates:
        LOG.error('No direct BR HTTPS MP3 URLs found on the episode page; BR may have changed its player or download links')
    raise RuntimeError(f'No accessible BR MP3 with exact byte length for {safe_url(url)} ({len(candidates)} candidates tried). Existing feed is unchanged.')

def build(episodes, feed_url):
    root = ET.Element('rss', version='2.0')
    channel = ET.SubElement(root, 'channel')
    def field(parent, name, value, **attrs):
        ET.SubElement(parent, name, attrs).text = str(value)
    field(channel, 'title', 'Do Re Mikro – Klassik für Kinder (inoffizieller Feed)')
    field(channel, 'link', SOURCE)
    field(channel, 'description', f'Inoffizielle Übersicht der neuesten auf BR Kinder verfügbaren Do Re Mikro-Sendungen ({len(episodes)}). Audios: Bayerischer Rundfunk.')
    field(channel, 'language', 'de-DE')
    field(channel, 'copyright', 'Audios: Bayerischer Rundfunk')
    field(channel, f'{{{ITUNES}}}author', 'Bayerischer Rundfunk / BR-KLASSIK')
    field(channel, f'{{{ITUNES}}}explicit', 'false')
    ET.SubElement(channel, f'{{{ITUNES}}}category', {'text': 'Kids & Family'})
    ET.SubElement(channel, f'{{{ATOM}}}link', {'href': feed_url, 'rel': 'self', 'type': 'application/rss+xml'})
    # Stable until episode metadata changes; prevents pointless commits.
    field(channel, 'lastBuildDate', format_datetime(max(x[0] for x in episodes)))
    for dt, title, url, audio, size in episodes:
        item = ET.SubElement(channel, 'item')
        field(item, 'title', title)
        field(item, 'link', url)
        field(item, 'description', f'Do Re Mikro – {title}. Sendung vom {dt:%d.%m.%Y}. Informationen und Originalaudio beim BR.')
        field(item, 'guid', url, isPermaLink='true')
        field(item, 'pubDate', format_datetime(dt))
        ET.SubElement(item, 'enclosure', {'url': audio, 'length': str(size), 'type': 'audio/mpeg'})
    ET.indent(root, space='  ')
    return ET.tostring(root, encoding='utf-8', xml_declaration=True) + b'\n'

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--feed-url', required=True)
    parser.add_argument('--output', default='site/feed.xml')
    parser.add_argument('--episodes', type=positive_int, default=DEFAULT_EPISODE_COUNT,
                        help='Number of latest episodes to include (default: %(default)s)')
    parser.add_argument('--debug', action='store_true', help='Show detailed parser and HTTP retry diagnostics')
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format='%(asctime)s %(levelname)s %(name)s: %(message)s', stream=sys.stderr)
    # Respect --debug even when invoked by code with an existing root handler.
    LOG.setLevel(logging.DEBUG if args.debug else logging.INFO)
    if args.debug:
        logging.getLogger('urllib3.util.retry').setLevel(logging.DEBUG)
    LOG.info('Configuration: episodes=%d output=%s feed_url=%s debug=%s Python=%s requests=%s',
             args.episodes, args.output, safe_url(args.feed_url), args.debug, sys.version.split()[0], requests.__version__)
    if urlsplit(args.feed_url).scheme != 'https' or not urlsplit(args.feed_url).netloc:
        parser.error('--feed-url must be a public HTTPS URL (verify GitHub Pages base_url)')
    started = time.monotonic()
    LOG.info('Phase 1/4: Fetch homepage (and archive if needed) and identify latest episodes')
    with session() as s:
        links = latest_episode_links(s, args.episodes)
        LOG.info('Phase 2/4: Resolve and validate %d audio enclosures', len(links))
        episodes = []
        for i, link in enumerate(links, 1):
            LOG.info('Processing episode %d/%d: %s %r', i, len(links), link[0].date(), link[1])
            episodes.append(fetch_episode(s, *link))
    LOG.info('Phase 3/4: Build and validate RSS XML')
    if len({x[3] for x in episodes}) != args.episodes:
        raise RuntimeError(f'Duplicate MP3 URLs (expected {args.episodes} distinct audio URLs); refusing to replace the feed')
    content = build(episodes, args.feed_url)
    root = ET.fromstring(content)
    items = root.findall('./channel/item')
    if len(items) != args.episodes or len({i.findtext('guid') for i in items}) != args.episodes:
        raise RuntimeError('RSS validation failed: incorrect item count or duplicate GUIDs')
    for item in items:
        enclosure = item.find('enclosure')
        if enclosure is None or not enclosure.get('length', '').isdigit() or int(enclosure.get('length')) <= 0 or not is_br_mp3(enclosure.get('url', '')):
            raise RuntimeError(f'RSS validation failed: invalid enclosure for {item.findtext("title")!r}')
    LOG.info('RSS validation passed: %d items, %d bytes', len(items), len(content))
    LOG.info('Phase 4/4: Check and atomically write feed')
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    # Do not let a stale upstream page roll the feed back to older episodes.
    if output.exists():
        old = ET.parse(output).getroot().findall('./channel/item/pubDate')
        newest_old = max((parsedate_to_datetime(x.text) for x in old), default=None)
        newest_new = max(x[0] for x in episodes)
        LOG.info('Existing feed: %d dated items, latest=%s; proposed latest=%s', len(old), newest_old, newest_new)
        if newest_old is not None and newest_old > newest_new:
            raise RuntimeError('Upstream page appears older than the existing feed; keeping the existing feed')
        if output.read_bytes() == content:
            LOG.info('Feed already up to date; no file changes needed')
            return
    else:
        LOG.info('No existing feed; creating a new one')
    temp = output.with_suffix('.tmp')
    temp.write_bytes(content)
    temp.replace(output)
    LOG.info('Wrote %s: %d items, SHA256=%s, elapsed=%.2fs', output, len(items), hashlib.sha256(content).hexdigest(), time.monotonic() - started)


def cli():
    try:
        main()
    except Exception as exc:
        LOG.exception('Feed update failed (%s): %s', type(exc).__name__, exc)
        if os.environ.get('GITHUB_ACTIONS') == 'true':
            message = f'{type(exc).__name__}: {exc}'.replace('%', '%25').replace('\r', '%0D').replace('\n', '%0A')
            print(f'::error title=Do Re Mikro RSS update failed::{message}', flush=True)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(cli())
