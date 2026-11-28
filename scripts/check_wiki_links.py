"""Check rendered wiki links and image markup. Pass --external for network checks."""
import argparse
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.ids = set()
        self.links = []
        self.errors = []
        self.feed(path.read_text(encoding='utf-8'))

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if 'id' in attrs:
            self.ids.add(attrs['id'])
        if tag == 'img' and 'alt' not in attrs:
            self.errors.append('missing alt on ' + str(attrs.get('src')))
        if tag == 'a' and attrs.get('href'):
            self.links.append(attrs['href'])


def check(root, external):
    root = root.resolve()
    pages = {p: Page(p) for p in root.rglob('*.html')}
    issues = defaultdict(set)
    urls = set()
    for path, page in pages.items():
        name = str(path.relative_to(root))
        for error in page.errors:
            issues[error].add(name)
        for link in page.links:
            url = urlsplit(link)
            if url.scheme and url.scheme not in ('http', 'https'):
                continue
            if url.netloc and url.hostname != 'wosbwiki.org':
                urls.add(link)
                continue
            target = path
            if url.path or url.netloc:
                base = root if url.path.startswith('/') or url.netloc else path.parent
                target = (base / unquote(url.path).lstrip('/')).resolve()
                if target.is_dir():
                    target /= 'index.html'
                elif not target.exists() and not target.suffix:
                    target = target.with_suffix('.html')
            if not target.exists() or (url.fragment and target in pages and
                                        unquote(url.fragment) not in pages[target].ids):
                issues[link].add(name)
    if external:
        for url in sorted(urls):
            try:
                with urlopen(Request(url, headers={'User-Agent': 'WoSB Wiki link check'}), timeout=15):
                    pass
            except OSError as error:
                issues[f'{url} ({error})'].add('external check')
    for target, sources in issues.items():
        print(target, 'from', ', '.join(sorted(sources)[:3]))
    print(f'{len(pages)} pages, {len(urls)} external destinations, {len(issues)} issues')
    return bool(issues)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('site', type=Path)
    parser.add_argument('--external', action='store_true')
    args = parser.parse_args()
    raise SystemExit(check(args.site, args.external))
