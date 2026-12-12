"""Build an unofficial, rolling RSS feed from BR's public Do Re Mikro homepage."""
import argparse
import html
import re
from datetime import datetime
from email.utils import format_datetime, parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

DEFAULT_EPISODE_COUNT = 3
SOURCE = 'https://www.br.de/kinder/hoeren/doremikro/index.html'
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

def page(s, url):
    r = s.get(url, timeout=(15, 40))
    r.raise_for_status()
    return r.text, r.url

def clean(t):
    return ' '.join(t.split())

def positive_int(value):
    try:
        count = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError('episode count must be a positive integer')
    if count < 1:
        raise argparse.ArgumentTypeError('episode count must be a positive integer')
    return count

def episode_links(raw, base=SOURCE, count=DEFAULT_EPISODE_COUNT):
    count = positive_int(count)
    soup = BeautifulSoup(raw, 'html.parser')
    found = {}
    for a in soup.find_all('a', href=True):
        url = urljoin(base, a['href']).split('#')[0].split('?')[0]
        p = urlsplit(url)
        if p.hostname not in ('www.br.de', 'br.de') or '/kinder/hoeren/doremikro/' not in p.path or not p.path.endswith('.html'):
            continue
        heading = a.find_parent(['h1', 'h2', 'h3', 'h4', 'h5'])
        candidates = [a.get_text(' ', strip=True), a.get('title', ''), a.get('aria-label', ''), heading.get_text(' ', strip=True) if heading else '']
        for text in candidates:
            m = DATE.search(clean(text))
            if not m:
                continue
            date, title = m.groups()
            # Broadcast date is shown by BR; use midnight local time (not a guessed upload time).
            dt = datetime.strptime(date, '%d.%m.%Y' if len(date.split('.')[-1]) == 4 else '%d.%m.%y').replace(tzinfo=ZoneInfo('Europe/Berlin'))
            title = title.strip(' :-–')
            if title and (url not in found or len(title) < len(found[url][1])):
                found[url] = (dt, title, url)
            break
    result = sorted(found.values(), key=lambda x: x[0], reverse=True)[:count]
    if len(result) != count:
        raise RuntimeError(f'Requested {count} dated Do Re Mikro episode links, found {len(result)}; lower the episode count or check BR page layout')
    return result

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
    try:
        with s.head(url, allow_redirects=True, timeout=(15, 30)) as r:
            size = r.headers.get('Content-Length', '')
            mime = r.headers.get('Content-Type', '').lower()
            if r.ok and size.isdigit() and int(size) > 0 and ('audio/' in mime or 'octet-stream' in mime):
                return int(size)
    except requests.RequestException:
        pass
    with s.get(url, headers={'Range': 'bytes=0-0'}, stream=True, timeout=(15, 30)) as r:
        r.raise_for_status()
        mime = r.headers.get('Content-Type', '').lower()
        if 'audio/' not in mime and 'octet-stream' not in mime:
            raise ValueError(f'Unexpected media type: {mime}')
        if r.status_code == 206:
            m = re.fullmatch(r'bytes\s+\d+-\d+/(\d+)', r.headers.get('Content-Range', ''))
            if m and int(m.group(1)) > 0:
                return int(m.group(1))
        elif r.status_code == 200:
            size = r.headers.get('Content-Length', '')
            if size.isdigit() and int(size) > 0:
                return int(size)
    raise ValueError('No reliable audio size')

def fetch_episode(s, dt, title, url):
    raw, base = page(s, url)
    candidates = audio_candidates(raw, base)
    for audio in candidates:
        try:
            size = audio_length(s, audio)
            return dt, title, url, audio, size
        except (requests.RequestException, ValueError) as exc:
            print(f'Could not validate {audio}: {exc}')
    raise RuntimeError(f'No accessible BR MP3 with exact byte length for {url}')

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
    args = parser.parse_args()
    if urlsplit(args.feed_url).scheme != 'https' or not urlsplit(args.feed_url).netloc:
        parser.error('--feed-url must be a public HTTPS URL')
    with session() as s:
        raw, base = page(s, SOURCE)
        links = episode_links(raw, base, count=args.episodes)
        episodes = [fetch_episode(s, *link) for link in links]
    if len({x[3] for x in episodes}) != args.episodes:
        raise RuntimeError('Duplicate MP3 URLs; refusing to replace the feed')
    content = build(episodes, args.feed_url)
    ET.fromstring(content)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    # Do not let a stale upstream page roll the feed back to older episodes.
    if output.exists():
        old = ET.parse(output).getroot().findall('./channel/item/pubDate')
        if old and max(parsedate_to_datetime(x.text) for x in old) > max(x[0] for x in episodes):
            raise RuntimeError('Upstream page appears older than the existing feed; keeping the existing feed')
    temp = output.with_suffix('.tmp')
    temp.write_bytes(content)
    temp.replace(output)
    print(f'Wrote {output}: ' + ', '.join(x[1] for x in episodes))

if __name__ == '__main__':
    main()
