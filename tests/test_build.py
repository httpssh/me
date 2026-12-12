import tempfile
import unittest
from pathlib import Path

from scripts.build_site import build

ROOT = Path(__file__).resolve().parents[1]


def issue(number, body, author='httpssh', state='open', **extra):
    return dict(number=number, title='A <new> story', body=body, user={'login': author},
                state=state, created_at='2026-09-01T10:00:00Z', **extra)


class BuildTests(unittest.TestCase):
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
                ('blog/index.html', blog_url, {home_url, home_url + '#work', blog_url}),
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

    def test_gallery_links_images_and_ignores_other_files(self):
        from shutil import copytree
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'src'
            copytree(ROOT, source, ignore=lambda _, names: [n for n in names if n in {'.git', '_site', '__pycache__'}])
            photos = source / 'photos'
            photos.mkdir(exist_ok=True)
            for name in ['Morning Sky.jpg', 'Vertical Frame.png', 'ignored.txt']:
                (photos / name).write_bytes(b'fixture')
            out = Path(tmp) / 'output'
            build(source, out, 'httpssh', [])
            home = (out / 'index.html').read_text()
            self.assertIn('photos/Morning%20Sky.jpg', home)
            self.assertIn('alt="Vertical Frame"', home)
            self.assertNotIn('ignored.txt', home)
            self.assertNotIn('Pythagor', home)
            self.assertTrue((out / 'photos/Vertical Frame.png').is_file())
            self.assertFalse((out / 'photos/ignored.txt').exists())
            self.assertIn('No posts yet', (out / 'blog/index.html').read_text())


if __name__ == '__main__':
    unittest.main()
