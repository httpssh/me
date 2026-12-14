"""Build the portfolio and public blog as static HTML."""
import argparse
from datetime import date, datetime, timezone
from email.utils import format_datetime
from hashlib import sha256
from html import escape
from html.parser import HTMLParser
from io import BytesIO
import json
import os
from pathlib import Path
import re
from shutil import copy2
import sys
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from PIL import Image, ImageOps

MARKER = '<!-- portfolio-blog -->'
BLOG_URL = 'https://httpssh.github.io/me/blog/'
FEED_URL = BLOG_URL + 'feed.xml'
EMAIL_SUBSCRIBE_URL = 'https://blogtrottr.com/?' + urlencode({'subscribe': FEED_URL})
WEBSUB_HUB = 'https://pubsubhubbub.appspot.com/'
PHOTO_TYPES = {'.jpg', '.jpeg', '.png', '.webp', '.avif', '.gif'}
PHOTO_PLACEHOLDER = 'assets/images/photo-preview-unavailable.svg'
IMAGE_TOKEN = re.compile(r'!\[([^\]\n]*)\]\(([^\s()]+)\)|<img\b[^>]*>', re.I)


class Attachment(HTMLParser):
    src = ''
    alt = ''

    def handle_starttag(self, tag, attrs):
        if tag == 'img':
            values = dict(attrs)
            self.src = values.get('src') or ''
            self.alt = values.get('alt') or ''


def body_html(body):
    output = []
    cursor = 0

    def text(chunk):
        for paragraph in re.split(r'\n\s*\n', chunk.strip()):
            if paragraph.strip():
                output.append(f'<p>{escape(paragraph.strip())}</p>')

    for token in IMAGE_TOKEN.finditer(body):
        text(body[cursor:token.start()])
        cursor = token.end()
        alt, url = token.groups()
        if url is None:
            attachment = Attachment()
            attachment.feed(token.group())
            alt, url = attachment.alt, attachment.src
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        github_image = ((parsed.netloc == 'github.com' and parsed.path.startswith('/user-attachments/assets/'))
                        or parsed.netloc in {'user-images.githubusercontent.com', 'private-user-images.githubusercontent.com'})
        if parsed.scheme == 'https' and github_image:
            output.append(f'<figure class="post-image"><img src="{escape(url)}" alt="{escape(alt)}" loading="lazy" decoding="async"></figure>')
    text(body[cursor:])
    return '\n'.join(output)


def page(title, content):
    return f'''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="theme-color" content="#f6f4eb">
  <title>{escape(title)} — Shivam</title>
  <link rel="icon" href="../assets/images/portfolio.svg" type="image/svg+xml">
  <link rel="apple-touch-icon" href="../assets/images/app-192.png">
  <link rel="alternate" type="application/rss+xml" title="Shivam’s blog" href="feed.xml">
  <link rel="stylesheet" href="../assets/css/portfolio.css?v=7">
</head>
<body>
  <a class="skip-link" href="#main">Skip to content</a>
  <header class="shell site-header">
    <a class="brand" href="../"><span class="brand-mark" aria-hidden="true">S.</span> Shivam</a>
    <nav aria-label="Main navigation">
      <a href="../">Home</a><a href="../projects/">Projects</a><a href="./" aria-current="page">Blog</a><a href="../#photography">Photos</a><a href="../#contact">Contact</a>
    </nav>
  </header>
  <main id="main" class="shell" tabindex="-1">
{content}
  </main>
  <footer class="shell site-footer article-footer"><a class="text-link" href="../">← Back to portfolio</a></footer>
</body>
</html>
'''


def photo_grid(photos, *, archive=False):
    if not photos:
        return '<p class="empty-state">No photos yet.</p>'
    prefix = '../' if archive else ''
    classes = 'photo-grid archive-grid' if archive else 'photo-grid'
    figures = [
        f'<figure><a href="{prefix}{url}"><img src="{prefix}{thumb}" alt="{label}" '
        f'loading="lazy" decoding="async"></a><figcaption>{label}</figcaption></figure>'
        for url, thumb, label in photos
    ]
    grid = f'<div class="{classes}">\n' + '\n'.join(figures) + '\n</div>'
    if archive:
        noun = 'frame' if len(photos) == 1 else 'frames'
        grid = f'<p class="archive-count eyebrow">{len(photos)} {noun}</p>\n' + grid
    return grid


def write_gallery_page(source, output, filename, content):
    template = (source / filename).read_text(encoding='utf-8')
    rendered, count = re.subn(r'<!-- GALLERY_START -->.*?<!-- GALLERY_END -->', lambda _: content, template, flags=re.S)
    if count != 1:
        raise ValueError(f'Missing or duplicate gallery template in {filename}')
    page_path = output / filename
    page_path.parent.mkdir(parents=True, exist_ok=True)
    page_path.write_text(rendered, encoding='utf-8')


def build(source, output, author, issues, *, signup_url=EMAIL_SUBSCRIBE_URL):
    signup = urlsplit(signup_url)
    if signup.scheme != 'https' or not signup.hostname or signup.username is not None or re.search(r'[\s\\]', signup_url):
        raise ValueError('Expected a public HTTPS newsletter signup URL')
    output.mkdir(parents=True, exist_ok=True)
    blog = output / 'blog'
    blog.mkdir(exist_ok=True)
    for old_post in blog.glob('post-*.html'):
        old_post.unlink()
    for name in ('projects/index.html', 'assets/css/portfolio.css', 'assets/js/gallery.js', 'assets/images/portfolio.svg', PHOTO_PLACEHOLDER,
                 'assets/images/app-192.png', 'assets/images/app-512.png'):
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        copy2(source / name, target)

    photos = []
    thumbnails = output / 'assets/thumbnails'
    thumbnails.mkdir(parents=True, exist_ok=True)
    for previous in thumbnails.glob('*.webp'):
        previous.unlink()
    (output / 'photos').mkdir(exist_ok=True)
    for path in (output / 'photos').iterdir():
        if path.is_file() and path.suffix.lower() in PHOTO_TYPES:
            path.unlink()
    for photo in sorted((source / 'photos').glob('*'), key=lambda path: path.name.casefold()):
        if photo.is_symlink() or not photo.is_file() or photo.suffix.lower() not in PHOTO_TYPES:
            continue
        preview = BytesIO()
        try:
            with Image.open(photo) as original:
                image = ImageOps.exif_transpose(original)
                mode = 'RGBA' if 'A' in image.getbands() or 'transparency' in image.info else 'RGB'
                image = image.convert(mode)
                image.thumbnail((640, 640), Image.Resampling.LANCZOS)
                image.save(preview, 'WEBP', quality=76, method=4)
        except (OSError, Image.DecompressionBombError) as exc:
            print(f'Could not make preview for {photo.name!r}: {exc}', file=sys.stderr)
            thumbnail_url = PHOTO_PLACEHOLDER
        else:
            data = preview.getvalue()
            filename = sha256(data).hexdigest()[:24] + '.webp'
            (thumbnails / filename).write_bytes(data)
            thumbnail_url = 'assets/thumbnails/' + filename
        copy2(photo, output / 'photos' / photo.name)
        url = 'photos/' + quote(photo.name, safe='')
        label = escape(re.sub(r'[-_]+', ' ', photo.stem).strip() or 'Photograph')
        photos.append((url, thumbnail_url, label))
    write_gallery_page(source, output, 'index.html', photo_grid(photos[:3]))
    write_gallery_page(source, output, 'gallery/index.html', photo_grid(photos, archive=True))

    entries = []
    rss = ElementTree.Element('rss', {'version': '2.0', 'xmlns:atom': 'http://www.w3.org/2005/Atom'})
    channel = ElementTree.SubElement(rss, 'channel')
    ElementTree.SubElement(channel, 'title').text = 'Shivam’s blog'
    ElementTree.SubElement(channel, 'link').text = BLOG_URL
    ElementTree.SubElement(channel, 'description').text = 'Stories, projects, and things I’m learning.'
    ElementTree.SubElement(channel, 'atom:link', href=FEED_URL, rel='self', type='application/rss+xml')
    ElementTree.SubElement(channel, 'atom:link', href=WEBSUB_HUB, rel='hub')
    for issue in sorted(issues, key=lambda item: item['number'], reverse=True):
        raw = (issue.get('body') or '').strip()
        if ('pull_request' in issue or issue['state'] != 'open' or issue['user']['login'].casefold() != author.casefold()
                or raw.split('\n', 1)[0].strip() != MARKER):
            continue
        story = raw[len(MARKER):].strip()
        if not story:
            continue
        title = issue['title']
        number = int(issue['number'])
        posted = date.fromisoformat(issue['created_at'][:10])
        shown = f'{posted:%B} {posted.day}, {posted.year}'
        time = f'<time class="eyebrow" datetime="{posted.isoformat()}">{shown}</time>'
        link = f'post-{number}.html'
        entries.append(f'<li><a href="{link}">{time}<h2>{escape(title)}</h2><span class="arrow" aria-hidden="true">↗</span></a></li>')
        item = ElementTree.SubElement(channel, 'item')
        ElementTree.SubElement(item, 'title').text = title
        ElementTree.SubElement(item, 'link').text = BLOG_URL + link
        ElementTree.SubElement(item, 'guid').text = BLOG_URL + link
        published = datetime.fromisoformat(issue['created_at']).astimezone(timezone.utc)
        ElementTree.SubElement(item, 'pubDate').text = format_datetime(published, usegmt=True)
        article = f'''    <article class="article">
      <a class="text-link" href="./">← All posts</a>
      <header>{time}<h1>{escape(title)}</h1></header>
      <div class="post-body">{body_html(story)}</div>
    </article>'''
        (blog / link).write_text(page(title, article), encoding='utf-8')
    ElementTree.ElementTree(rss).write(blog / 'feed.xml', encoding='utf-8', xml_declaration=True)
    listing = '<ul class="post-list">' + '\n'.join(entries) + '</ul>' if entries else '<p class="empty-state">No posts yet.</p>'
    (blog / 'index.html').write_text(page('Blog', f'''    <section class="article blog-index">
      <p class="eyebrow">Field notes</p><h1>Blog</h1>
      <p class="lede">Stories, projects, and things I’m learning. Subscribe to get an email when I publish a new post.</p>
      <div class="hero-actions">
        <a class="button" href="../">Back to home <span aria-hidden="true">←</span></a>
        <a class="button" href="{escape(signup_url)}" target="_blank" rel="noopener">Subscribe by email <span class="sr-only">(opens in a new tab)</span><span aria-hidden="true">↗</span></a>
      </div>
      {listing}
    </section>'''), encoding='utf-8')


def fetch_issues(repo, author):
    if not re.fullmatch(r'[\w.-]+/[\w.-]+', repo):
        raise ValueError('Expected a GitHub repository in owner/name format')
    auth = os.environ.get('GH_TOKEN')
    headers = {'Accept': 'application/vnd.github+json', 'User-Agent': 'portfolio-blog-build'}
    if auth:
        headers['Authorization'] = f'Bearer {auth}'
    page_number = 1
    while True:
        params = urlencode(dict(state='open', creator=author, per_page=100, page=page_number))
        with urlopen(Request(f'https://api.github.com/repos/{repo}/issues?{params}', headers=headers), timeout=20) as response:
            batch = json.load(response)
        yield from batch
        if len(batch) < 100:
            return
        page_number += 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('_site'))
    sources = parser.add_mutually_exclusive_group()
    sources.add_argument('--repo', help='Fetch open GitHub issues from owner/repo')
    sources.add_argument('--issues-file', type=Path, help='Read local fixture issues instead')
    parser.add_argument('--owner', default='httpssh')
    args = parser.parse_args()
    source = Path(__file__).resolve().parents[1]
    output = args.output.resolve()
    if output == source or output in source.parents:
        parser.error('Choose a separate output folder')
    issues = list(fetch_issues(args.repo, args.owner)) if args.repo else []
    if args.issues_file:
        issues = json.loads(args.issues_file.read_text(encoding='utf-8'))
    build(source, output, args.owner, issues,
          signup_url=os.environ.get('NEWSLETTER_SIGNUP_URL') or EMAIL_SUBSCRIBE_URL)


if __name__ == '__main__':
    main()
