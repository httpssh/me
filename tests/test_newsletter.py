from io import StringIO
from http.client import IncompleteRead
import unittest
from contextlib import redirect_stdout

from scripts import notify_newsletter
from scripts.notify_newsletter import posts_from_feed

ROOT = 'https://httpssh.github.io/me/blog/'


def item(number, url=None):
    link = url or f'{ROOT}post-{number}.html'
    return f'<item><title>Post &amp; notes</title><link>{link}</link><guid>{link}</guid></item>'


class NewsletterTests(unittest.TestCase):
    def test_only_new_published_posts_are_selected_in_order(self):
        xml = '<rss><channel>' + item(12) + item(9) + item(6) + item(2) + '</channel></rss>'
        self.assertEqual(posts_from_feed(xml, 6), [
            {'id': 9, 'title': 'Post & notes', 'url': ROOT + 'post-9.html'},
            {'id': 12, 'title': 'Post & notes', 'url': ROOT + 'post-12.html'},
        ])

    def test_bad_feed_links_do_not_allow_sending(self):
        xml = '<rss><channel>' + item(10, 'https://example.org/post-10.html') + '</channel></rss>'
        with self.assertRaises(ValueError):
            posts_from_feed(xml, 6)

    def test_an_older_rejected_post_does_not_block_a_newer_one(self):
        seen = []

        def send(post):
            seen.append(post['id'])
            if post['id'] == 9:
                raise ValueError('sender blocked')
            return 'accepted'

        with redirect_stdout(StringIO()) as output:
            failures = notify_newsletter.dispatch([{'id': 9}, {'id': 10}], send)
        self.assertEqual(seen, [9, 10])
        self.assertEqual(failures, [9])
        self.assertIn('Post #10: accepted', output.getvalue())

    def test_truncated_http_response_does_not_block_the_next_post(self):
        class TruncatingOpener:
            calls = 0

            def open(self, req, timeout):
                self.calls += 1
                if self.calls == 1:
                    raise IncompleteRead(b'{', 20)
                from io import BytesIO
                return BytesIO(b'{"status":"accepted"}')

        opener = TruncatingOpener()

        def send(post):
            return notify_newsletter.send_post(opener, 'https://example.vercel.app', 'fixture', post)

        with redirect_stdout(StringIO()) as output:
            failures = notify_newsletter.dispatch([{'id': 9}, {'id': 10}], send)
        self.assertEqual(failures, [9])
        self.assertIn('Post #10: accepted', output.getvalue())
