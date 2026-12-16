import unittest
import xml.etree.ElementTree as ET
from unittest.mock import MagicMock, Mock
from update_feed import episode_links, audio_candidates, build, fetch_episode, SOURCE, audio_length

class FeedTests(unittest.TestCase):
    def setUp(self):
        self.home = '''<h3><a href="/kinder/hoeren/doremikro/old-100.html">zum Audio Do Re Mikro am 15.11.26 Älter</a></h3>
        <h3><a href="/kinder/hoeren/doremikro/schraube-100.html"><span>Do Re Mikro am 29.11.26</span><span>Schraube locker!</span></a></h3>
        <h3><a href="/kinder/hoeren/doremikro/sonntag-100.html">Do Re Mikro am 06.12.26 Der Sonntag!</a></h3>
        <h3><a href="/kinder/hoeren/doremikro/traeume-100.html">Do Re Mikro am 22.11.26 Träume und Wünsche</a></h3>
        <a href="/kinder/hoeren/doremikro/sonntag-100.html">mehr - zum Audio: Do Re Mikro am 06.12.26 - Der Sonntag!</a>'''
    def test_top_three(self):
        links = episode_links(self.home)
        self.assertEqual([x[1] for x in links], ['Der Sonntag!', 'Schraube locker!', 'Träume und Wünsche'])
    def test_fail_closed(self):
        with self.assertRaises(RuntimeError): episode_links('<html>Unavailable</html>')
    def test_mp3(self):
        raw = r'''<script>{"url":"https:\/\/cdn-storage.br.de\/a\/b_2.mp3"}</script><a href="https://cdn-storage.br.de/c/d.mp3" download>Download</a><a href="https://bad.test/z.mp3">Other</a>'''
        self.assertEqual(audio_candidates(raw, SOURCE), ['https://cdn-storage.br.de/c/d.mp3', 'https://cdn-storage.br.de/a/b_2.mp3'])
    def test_xml(self):
        episodes = [(*e, f'https://cdn-storage.br.de/{i}.mp3', 50000000+i) for i,e in enumerate(episode_links(self.home))]
        raw = build(episodes, 'https://example.github.io/doremikro-rss/feed.xml')
        root = ET.fromstring(raw)
        self.assertEqual(len(root.findall('./channel/item')), 3)
        self.assertEqual(root.find('./channel/item/enclosure').get('length'), '50000000')
        self.assertEqual(raw, build(episodes, 'https://example.github.io/doremikro-rss/feed.xml'))
    def test_head_size(self):
        s = MagicMock()
        r = s.head.return_value.__enter__.return_value = Mock()
        r.ok = True
        r.headers = {'Content-Length':'123456','Content-Type':'audio/mpeg'}
        self.assertEqual(audio_length(s, 'https://cdn-storage.br.de/a.mp3'), 123456)
        s.get.assert_not_called()

    def test_range_size(self):
        s = MagicMock()
        s.head.return_value.__enter__.return_value.ok = False
        r = s.get.return_value.__enter__.return_value
        r.status_code = 206
        r.headers = {'Content-Range': 'bytes 0-0/50012345', 'Content-Type': 'audio/mpeg', 'Content-Length': '1'}
        self.assertEqual(audio_length(s, 'https://cdn-storage.br.de/a.mp3'), 50012345)
        self.assertEqual(s.get.call_args.kwargs['headers'], {'Range': 'bytes=0-0'})

if __name__ == '__main__': unittest.main()
