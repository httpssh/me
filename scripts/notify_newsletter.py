"""Send new posts from the feed already verified against the Pages build."""

import argparse
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree

POST_URL = re.compile(r'https://httpssh\.github\.io/me/blog/post-([1-9][0-9]*)\.html')
VERCEL_URL = re.compile(r'https://[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.vercel\.app/?')
SAFE_ERRORS = {
    'Newsletter is not configured', 'Newsletter state unavailable',
    'Newsletter post is already being processed',
    'Multiple Brevo campaigns found; review them in Brevo',
    'Brevo campaign suspended; review it in Brevo', 'Brevo campaign state needs review',
    'Previous Brevo request needs reconciliation before retrying',
    'Existing Brevo draft has the wrong sender or recipients',
}


def posts_from_feed(data, after):
    channel = ElementTree.fromstring(data).find('channel')
    if channel is None:
        raise ValueError('RSS feed is missing its channel')
    posts = {}
    for item in channel.findall('item'):
        url = item.findtext('link') or ''
        match = POST_URL.fullmatch(url)
        title = item.findtext('title') or ''
        if not match or item.findtext('guid') != url or not title.strip():
            raise ValueError('Unexpected item in published RSS feed')
        number = int(match[1])
        if number in posts:
            raise ValueError('Duplicate post ID in published RSS feed')
        posts[number] = {'id': number, 'title': title, 'url': url}
    return [posts[number] for number in sorted(posts) if number > after]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def dispatch(posts, send):
    failures = []
    for post in posts:
        try:
            status = send(post)
        except ValueError as exc:
            print(f'Post #{post["id"]}: {exc}', flush=True)
            failures.append(post['id'])
        else:
            print(f'Post #{post["id"]}: {status}', flush=True)
    return failures


def send_post(opener, origin, token, post):
    req = Request(origin.rstrip('/') + '/api/notify', data=json.dumps(post).encode(),
                  headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}, method='POST')
    try:
        with opener.open(req, timeout=60) as response:
            status = json.load(response).get('status')
    except HTTPError as exc:
        try:
            detail = json.loads(exc.read(1024)).get('error', '')
        except (HTTPException, OSError, ValueError, AttributeError):
            detail = ''
        if not isinstance(detail, str) or (detail not in SAFE_ERRORS and not re.fullmatch(
                r'Brevo (lookup|create|send) failed \(HTTP [0-9]{3}\)', detail)):
            detail = 'check Vercel and Brevo settings'
        raise ValueError(f'newsletter HTTP {exc.code} ({detail})') from None
    except (HTTPException, OSError, ValueError, AttributeError):
        raise ValueError('newsletter endpoint did not return a valid response') from None
    if status not in ('accepted', 'existing'):
        raise ValueError('unexpected response from newsletter endpoint')
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('feed', type=Path)
    args = parser.parse_args()
    origin = os.environ.get('NEWSLETTER_VERCEL_URL', '')
    token = os.environ.get('NEWSLETTER_TOKEN', '')
    cutoff = os.environ.get('NEWSLETTER_AFTER_ISSUE', '')
    if not VERCEL_URL.fullmatch(origin) or not re.fullmatch(r'[a-f0-9]{64}', token) or not re.fullmatch(r'[0-9]+', cutoff):
        parser.error('Set NEWSLETTER_VERCEL_URL, NEWSLETTER_TOKEN and NEWSLETTER_AFTER_ISSUE before enabling signup')
    opener = build_opener(NoRedirect())
    failures = dispatch(posts_from_feed(args.feed.read_bytes(), int(cutoff)),
                        lambda post: send_post(opener, origin, token, post))
    if failures:
        raise SystemExit('Newsletter posts needing attention: ' + ', '.join(f'#{number}' for number in failures))


if __name__ == '__main__':
    main()
