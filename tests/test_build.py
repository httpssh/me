import tempfile
import unittest
from pathlib import Path

from scripts.build_site import build

ROOT = Path(__file__).resolve().parents[1]


def issue(number, body, author='httpssh', state='open', **extra):
    return dict(number=number, title='A <new> story', body=body, user={'login': author},
                state=state, created_at='2026-09-01T10:00:00Z', **extra)


class BuildTests(unittest.TestCase):
    def test_feed_contains_only_published_posts_with_stable_links(self):
        from xml.etree import ElementTree

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            story = '<!-- portfolio-blog -->\n\nSome text & a <tag>'
            build(ROOT, out, 'httpssh', [issue(3, story), issue(4, story, 'visitor'),
                  issue(5, story, state='closed'), issue(6, story, pull_request={}),
                  issue(7, 'not a blog post'), issue(8, '<!-- portfolio-blog -->')])
            feed = ElementTree.parse(out / 'blog/feed.xml').getroot()
            self.assertEqual(feed.get('version'), '2.0')
            atom = '{http://www.w3.org/2005/Atom}'
            links = {node.get('rel'): node.get('href') for node in feed.findall(f'channel/{atom}link')}
            self.assertEqual(links, {'self': 'https://httpssh.github.io/me/blog/feed.xml',
                                     'hub': 'https://pubsubhubbub.appspot.com/'})
            item, = feed.findall('channel/item')
            url = 'https://httpssh.github.io/me/blog/post-3.html'
            self.assertEqual(item.findtext('link'), url)
            self.assertEqual(item.findtext('guid'), url)
            self.assertEqual(item.findtext('title'), 'A <new> story')
            self.assertEqual(item.findtext('pubDate'), 'Tue, 01 Sep 2026 10:00:00 GMT')
            self.assertTrue((out / 'blog/post-3.html').is_file())
            build(ROOT, out, 'httpssh', [])
            self.assertEqual(ElementTree.parse(out / 'blog/feed.xml').findall('channel/item'), [])

    def test_blog_exposes_email_subscription_and_rss(self):
        import re
        from urllib.parse import parse_qs, urlsplit

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            build(ROOT, out, 'httpssh', [])
            listing = (out / 'blog/index.html').read_text()
            self.assertIn('type="application/rss+xml"', listing)
            self.assertIn('type="application/rss+xml" title="Shivam’s blog" href="feed.xml"', listing)
            self.assertNotIn('>RSS feed</a>', listing)
            button = re.search(r'<a class="button" href="([^"]+)" target="_blank" rel="noopener">Subscribe by email', listing)
            self.assertIsNotNone(button)
            url = urlsplit(button[1] if button else '')
            self.assertEqual((url.scheme, url.netloc, url.path), ('https', 'blogtrottr.com', '/'))
            self.assertEqual(parse_qs(url.query), {'subscribe': ['https://httpssh.github.io/me/blog/feed.xml']})
            self.assertNotIn('On Blogtrottr, paste', listing)

    def test_blog_can_link_to_the_confirmed_newsletter_signup(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            signup = 'https://newsletter.example/subscribe?a=1&b=2'
            build(ROOT, out, 'httpssh', [], signup_url=signup)
            listing = (out / 'blog/index.html').read_text()
            self.assertIn('href="https://newsletter.example/subscribe?a=1&amp;b=2"', listing)
            self.assertNotIn('blogtrottr.com', listing)
            with self.assertRaises(ValueError):
                build(ROOT, out, 'httpssh', [], signup_url='javascript:alert(1)')

    def test_blog_shows_subscription_next_to_home_before_posts(self):
        import re

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            story = '<!-- portfolio-blog -->\n\nA story'
            build(ROOT, out, 'httpssh', [issue(3, story), issue(4, story)])
            listing = (out / 'blog/index.html').read_text()
            groups = re.findall(r'<div class="hero-actions">(.*?)</div>', listing, re.S)
            self.assertTrue(groups)
            actions = groups[0]
            invite = 'Subscribe to get an email when I publish a new post.'
            self.assertIn(invite, listing)
            self.assertLess(listing.index(invite), listing.index(actions))
            self.assertRegex(re.sub(r'<[^>]+>', '', actions), r'Back to home\s+←\s+Subscribe by email')
            self.assertLess(listing.index(actions), listing.index('<ul class="post-list">'))
            self.assertEqual(listing.count('Subscribe by email'), 1)

    def test_site_keeps_shortcut_icon_without_advertising_installation(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            build(ROOT, out, 'httpssh', [issue(3, '<!-- portfolio-blog -->\n\nA story')])
            for path in ('index.html', 'projects/index.html', 'blog/index.html', 'blog/post-3.html'):
                with self.subTest(path=path):
                    html = (out / path).read_text()
                    self.assertNotIn('rel="manifest"', html)
                    self.assertNotIn('apple-mobile-web-app-capable', html)
            self.assertFalse((out / 'manifest.webmanifest').exists())
            self.assertIn('rel="apple-touch-icon" href="assets/images/app-192.png"', (out / 'index.html').read_text())
            self.assertTrue((out / 'assets/images/app-192.png').is_file())

    def test_navigation_uses_directory_urls_for_home_and_blog(self):
        from urllib.parse import urljoin
        import re

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            build(ROOT, out, 'httpssh', [issue(3, '<!-- portfolio-blog -->\n\nA story')])
            home_url = 'https://httpssh.github.io/me/'
            blog_url = home_url + 'blog/'
            for path, url, expected in (
                ('index.html', home_url, {blog_url}),
                ('blog/index.html', blog_url, {home_url, home_url + 'projects/', blog_url}),
                ('blog/post-3.html', blog_url + 'post-3.html', {home_url, blog_url}),
            ):
                with self.subTest(path=path):
                    hrefs = re.findall(r'<a\b[^>]*\bhref="([^"]+)"', (out / path).read_text())
                    self.assertFalse([href for href in hrefs if 'index.html' in href])
                    self.assertTrue(expected.issubset({urljoin(url, href) for href in hrefs}))

    def test_only_owner_open_blog_issues_publish_and_images_are_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            body = '<!-- portfolio-blog -->\n\nFirst <script> paragraph.\n\n![Rain](https://github.com/user-attachments/assets/abc)\n\n<img src="https://github.com/user-attachments/assets/def" alt="Clouds" onerror="bad()">\n\n![Unsafe](javascript:alert)'
            build(ROOT, out, 'httpssh', [issue(3, body), issue(4, body, 'visitor'),
                  issue(5, body, state='closed'), issue(6, 'ordinary issue'),
                  issue(7, body, pull_request={})])
            self.assertEqual([p.name for p in sorted((out / 'blog').glob('post-*.html'))], ['post-3.html'])
            post = (out / 'blog/post-3.html').read_text()
            self.assertIn('A &lt;new&gt; story', post)
            self.assertIn('First &lt;script&gt; paragraph.', post)
            self.assertIn('alt="Rain"', post)
            self.assertIn('alt="Clouds"', post)
            self.assertNotIn('onerror=', post)
            self.assertNotIn('src="javascript:', post)
            self.assertIn('post-3.html', (out / 'blog/index.html').read_text())
            self.assertFalse((out / 'Pythagoras_Theorem.html').exists())

    def test_project_navigation_has_explicit_home_and_jump_links(self):
        import re
        from urllib.parse import urljoin

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            build(ROOT, out, 'httpssh', [issue(3, '<!-- portfolio-blog -->\n\nA story')])
            base = 'https://httpssh.github.io/me/'
            for path in ('projects/', 'blog/', 'blog/post-3.html'):
                with self.subTest(path=path):
                    html = (out / (path + 'index.html' if path.endswith('/') else path)).read_text()
                    homes = re.findall(r'<a href="([^"]+)"[^>]*>Home</a>', html)
                    self.assertEqual([urljoin(base + path, href) for href in homes], [base])
            projects = (out / 'projects/index.html').read_text()
            for name in ('baat', 'lowspec-lab', 'death-note'):
                self.assertIn(f'href="#{name}"', projects)
                self.assertIn(f'id="{name}"', projects)

    def test_blog_index_has_a_home_button(self):
        from urllib.parse import urljoin
        import re

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            build(ROOT, out, 'httpssh', [])
            blog = (out / 'blog/index.html').read_text()
            match = re.search(r'<a class="button" href="([^"]+)">Back to home\s', blog)
            self.assertIsNotNone(match)
            href = match[1] if match else ''
            self.assertEqual(urljoin('https://httpssh.github.io/me/blog/', href), 'https://httpssh.github.io/me/')

    def test_external_project_links_open_in_new_tab(self):
        from html.parser import HTMLParser

        class Links(HTMLParser):
            anchors = None

            def handle_starttag(self, tag, attrs):
                if tag == 'a' and self.anchors is not None:
                    self.anchors.append(dict(attrs))

        parser = Links()
        parser.anchors = []
        parser.feed((ROOT / 'projects/index.html').read_text())
        for link in parser.anchors:
            href = link.get('href') or ''
            with self.subTest(href=href):
                if href.startswith('https://'):
                    self.assertEqual(link.get('target'), '_blank')
                    self.assertIn('noopener', (link.get('rel') or '').split())
                else:
                    self.assertNotEqual(link.get('target'), '_blank')

    def test_home_links_to_standalone_project_explanations(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            build(ROOT, out, 'httpssh', [])
            home = (out / 'index.html').read_text()
            self.assertIn('href="projects/"', home)
            self.assertNotIn('Read about all projects', home)
            projects = (out / 'projects/index.html').read_text()
            for title, demo, section in (
                ('Baat', 'https://baatt.vercel.app/', 'baat'),
                ('LowSpec Lab', 'https://lowspec-lab.vercel.app/', 'lowspec-lab'),
                ('Death Note', 'https://httpssh.github.io/DN/', 'death-note'),
            ):
                with self.subTest(title=title):
                    self.assertIn(f'<a href="projects/#{section}" class="work-link">', home)
                    self.assertIn(f'id="{section}"', projects)
                    self.assertIn(f'<h2>{title}</h2>', projects)
                    self.assertIn(f'href="{demo}"', projects)
            self.assertIn('href="../#work"', projects)
            self.assertIn('No posts yet', (out / 'blog/index.html').read_text())

    def test_home_shows_three_photos_and_the_archive_adds_each_upload(self):
        import re
        from shutil import copytree, ignore_patterns
        from urllib.parse import unquote, urljoin, urlsplit

        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'source'
            out = Path(tmp) / 'output'
            copytree(ROOT, source, ignore=ignore_patterns('.git', '_site', 'photos', '__pycache__', '.vercel', '.env*'))
            (source / 'photos').mkdir()
            gallery = out / 'gallery/index.html'
            build(source, out, 'httpssh', [])
            self.assertIn('No photos yet.', gallery.read_text())
            for i in range(4):
                Image.new('RGB', (32, 18), (i * 40, 50, 100)).save(source / 'photos' / f'Frame {i}.jpg')
            build(source, out, 'httpssh', [])
            home = (out / 'index.html').read_text()
            archive = gallery.read_text()
            self.assertEqual(home.count('<figcaption>Frame '), 3)
            self.assertIn('href="gallery/">See all photos', home)
            self.assertEqual(archive.count('<figcaption>Frame '), 4)
            self.assertIn('href="../">Home</a>', archive)
            self.assertIn('id="photo-viewer"', archive)
            self.assertIn('src="../assets/js/gallery.js', archive)
            Image.new('RGB', (18, 32), (20, 40, 60)).save(source / 'photos' / 'Late & bright.png')
            build(source, out, 'httpssh', [])
            updated = gallery.read_text()
            self.assertEqual((out / 'index.html').read_text().count('<figcaption>Frame '), 3)
            links = re.findall(r'<figure><a href="([^"]+)"><img src="([^"]+)"', updated)
            self.assertEqual(len(links), 5)
            self.assertEqual(len({original for original, _ in links}), 5)
            self.assertIn('Late &amp; bright', updated)
            for urls in links:
                for href in urls:
                    path = urlsplit(urljoin('https://httpssh.github.io/me/gallery/', href)).path
                    self.assertTrue(path.startswith('/me/'), path)
                    self.assertTrue((out / unquote(path.removeprefix('/me/'))).is_file(), path)

    def test_gallery_uses_webp_thumbnail_for_new_upload(self):
        from shutil import copytree
        from PIL import Image
        import re

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'src'
            copytree(ROOT, source, ignore=lambda _, names: [n for n in names if n in {'.git', '_site', '__pycache__'}])
            upload = source / 'photos' / 'New sunset.jpg'
            image = Image.new('RGB', (1800, 900), 'orange')
            exif = image.getexif()
            exif[274] = 6
            image.save(upload, exif=exif)
            out = Path(tmp) / 'output'
            build(source, out, 'httpssh', [])
            gallery = (out / 'gallery/index.html').read_text()
            match = re.search(r'href="\.\./photos/New%20sunset\.jpg"><img src="\.\./([^"]+)"', gallery)
            self.assertIsNotNone(match)
            thumbnail = out / (match[1] if match else '')
            self.assertEqual(thumbnail.suffix, '.webp')
            with Image.open(thumbnail) as preview:
                self.assertEqual(preview.format, 'WEBP')
                self.assertEqual(preview.size, (320, 640))
            self.assertEqual((out / 'photos' / upload.name).read_bytes(), upload.read_bytes())
            upload.unlink()
            build(source, out, 'httpssh', [])
            self.assertFalse(thumbnail.exists())
            self.assertFalse((out / 'photos' / upload.name).exists())

    def test_unpreviewable_original_still_appears_in_gallery(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from shutil import copytree
        from unittest.mock import patch
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'src'
            copytree(ROOT, source, ignore=lambda _, names: [n for n in names if n in {'.git', '_site', 'photos', '__pycache__'}])
            (source / 'photos').mkdir()
            upload = source / 'photos' / 'Wide.jpg'
            Image.new('RGB', (40, 40)).save(upload)
            out = Path(tmp) / 'output'
            with patch.object(Image, 'MAX_IMAGE_PIXELS', 500), redirect_stderr(StringIO()):
                build(source, out, 'httpssh', [])
            self.assertIn('href="photos/Wide.jpg"><img src="assets/images/photo-preview-unavailable.svg"', (out / 'index.html').read_text())
            self.assertEqual((out / 'photos' / 'Wide.jpg').read_bytes(), upload.read_bytes())
            self.assertTrue((out / 'assets/images/photo-preview-unavailable.svg').is_file())

    def test_gallery_links_images_and_ignores_other_files(self):
        from shutil import copytree
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'src'
            copytree(ROOT, source, ignore=lambda _, names: [n for n in names if n in {'.git', '_site', '__pycache__'}])
            photos = source / 'photos'
            photos.mkdir(exist_ok=True)
            for name in ['Morning Sky.jpg', 'Vertical Frame.png']:
                Image.new('RGB', (8, 8)).save(photos / name)
            (photos / 'ignored.txt').write_bytes(b'fixture')
            out = Path(tmp) / 'output'
            build(source, out, 'httpssh', [])
            gallery = (out / 'gallery/index.html').read_text()
            self.assertIn('../photos/Morning%20Sky.jpg', gallery)
            self.assertIn('alt="Vertical Frame"', gallery)
            self.assertNotIn('ignored.txt', gallery)
            self.assertNotIn('Pythagor', (out / 'index.html').read_text())
            self.assertTrue((out / 'photos/Vertical Frame.png').is_file())
            self.assertFalse((out / 'photos/ignored.txt').exists())
            self.assertIn('No posts yet', (out / 'blog/index.html').read_text())


if __name__ == '__main__':
    unittest.main()
