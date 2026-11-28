"""Finish reader-facing pages after compaction and before asset fingerprinting."""
import html
import json
import re
import shutil
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image

AD_PAGES = {'guide/sails-compared.html', 'tools/crafting-calculator.html'}
POLICY = """<h1>Cookies Policy</h1><p>You can read the wiki and use its tools with optional cookies off.</p>
<h2>What we save</h2><p>We save your cookie choices in this browser for up to 180 days.
If you sign in, a cookie keeps you signed in. Cloudflare may set a cookie to check that a request comes from a person.
When you use a planner, it can save your plan on this device.</p>
<h2>Optional services</h2><p>If you allow analytics, Google Analytics helps us see which guides people read.
If you allow ads, selected pages can request Google ads when the site's consent platform permits them.
Google and its partners may use cookies for these services.</p>
<h2>Change your choice</h2><p>Choose Cookie settings at the foot of any page. You can turn off either service at any time.
To clear saved plans or other site data, use your browser settings.</p>
<p>Read our <a href="privacy.html">Privacy Policy</a> or see
<a href="https://policies.google.com/technologies/cookies">how Google uses cookies</a>.</p>"""

def attr(tag, name):
    match = re.search(r'\s' + name + r'="([^"]*)"', tag, re.I)
    return html.unescape(match[1]) if match else ''

def put(tag, name, value):
    pair = ' ' + name + '="' + html.escape(str(value), quote=True) + '"'
    pattern = r'\s' + name + r'="[^"]*"'
    if re.search(pattern, tag, re.I):
        return re.sub(pattern, lambda _: pair, tag, count=1, flags=re.I)
    return tag[:-1] + pair + '>'

@lru_cache(maxsize=4096)
def image_size(path):
    try:
        with Image.open(path) as im:
            return im.size
    except (OSError, ValueError):
        return None

def picture(tag, folder):
    src = attr(tag, 'src')
    if not src or urlsplit(src).scheme or '$' in src:
        return tag
    name = Path(src).stem
    label = attr(tag, 'alt')
    if not label and '/shipyard/ships/' in src:
        label = re.sub(r'^m(?=[A-Z])', '', name) + ' ship'
    tag = put(tag, 'alt', label)
    if not (attr(tag, 'width') and attr(tag, 'height')):
        size = image_size(folder / src)
        if size:
            tag = put(put(tag, 'width', size[0]), 'height', size[1])
    if 'mp-hero-ship' in tag:
        tag = put(put(tag, 'loading', 'eager'), 'fetchpriority', 'high')
    return tag

def external(tag, host):
    url = urlsplit(attr(tag, 'href'))
    if url.scheme in ('http', 'https') and url.hostname != host:
        rel = set(attr(tag, 'rel').split()) | {'noopener', 'noreferrer'}
        return put(put(tag, 'target', '_blank'), 'rel', ' '.join(sorted(rel)))
    return tag

def finish(out, *, gtm='', client='', site_url='https://wosbwiki.org'):
    out = Path(out)
    host = urlsplit(site_url).hostname
    shutil.copyfile(Path(__file__).parent / 'viewer/cookie-settings.js', out / 'assets/cookie-settings.js')
    known_titles = set()
    craft = out / 'data/crafting.json'
    data = json.loads(craft.read_text(encoding='utf-8')) if craft.exists() else {}
    recipes = data.get('recipes', [])
    items = data.get('items', {})
    for page in sorted(out.rglob('*.html')):
        rel = page.relative_to(out).as_posix()
        if rel.startswith(('assets/', 'pack/')):
            continue
        base = '../' * rel.count('/')
        s = page.read_text(encoding='utf-8')
        title_tag = re.search(r'<title>(.*?)</title>', s, re.S)
        if not title_tag:
            continue
        title = html.unescape(title_tag[1]).split(' · ')[0].removeprefix('Category: ').strip()
        if rel == 'index.html':
            title = 'World of Sea Battle Wiki: Ships, Crafting and Maps'
        if len(title) > 59:
            title = title[:60].rsplit(' ', 1)[0].rstrip(' ,:–-')
        if title.casefold() in known_titles:
            title = title[:43].rstrip() + ' (' + page.parent.name.title() + ')'
        if title.casefold() in known_titles or len(title) >= 60:
            raise ValueError('Unclear page title: ' + rel)
        known_titles.add(title.casefold())
        s = s[:title_tag.start(1)] + html.escape(title) + s[title_tag.end(1):]
        s = re.sub(r'<script>window\.dataLayer=.*?</script>|<script[^>]+src="https://(?:www\.googletagmanager\.com/gtm\.js|pagead2\.googlesyndication\.com/pagead/js/adsbygoogle\.js)[^"]*"[^>]*></script>', '', s, flags=re.S)
        # Only modify markup, never JavaScript template strings or structured data.
        chunks = re.split(r'(<script\b[^>]*>.*?</script>)', s, flags=re.S|re.I)
        for i in range(0, len(chunks), 2):
            chunks[i] = re.sub(r'<img\b[^>]*>', lambda m: picture(m[0], page.parent), chunks[i], flags=re.I)
            chunks[i] = re.sub(r'<a\b[^>]*>', lambda m: external(m[0], host), chunks[i], flags=re.I)
            chunks[i] = re.sub(r';?\s*Should be in nps', '', chunks[i], flags=re.I)
        s = ''.join(chunks)
        calc = base + 'tools/crafting-calculator.html'
        if rel in ('category/recipes.html', 'index.html') and (out/'tools/crafting-calculator.html').exists():
            s = re.sub(r'(</h1>)', lambda m: m[0] + f'<p><a href="{calc}">Open the crafting calculator</a> to plan a build and price its parts.</p>', s, count=1)
        if rel == 'about.html':
            s = s.replace('</h1>', '</h1><h2>Who builds this wiki?</h2><p>Band of Misfits is a World of Sea Battle guild. We build the Workbench tools that read ship stats and recipes from the game client. The wiki puts those figures side by side so players can plan a build or check a trade. Use the report link to flag a figure that differs in your game.</p><p>For game news, see the <a href="https://store.steampowered.com/app/2948190/World_of_Sea_Battle/" target="_blank" rel="noopener noreferrer">official Steam listing</a>.</p>', 1)
        if rel == 'privacy.html':
            s = re.sub(r'<p><b>Consent\.</b>.*?</p>', '<p>Optional cookies start off. Open Cookie settings below to change your choice. Read the <a href="cookies.html">Cookies Policy</a> for details.</p>', s, flags=re.S)
        if rel.startswith('resource/') or rel == 'tools/crafting-calculator.html':
            s = re.sub(r'<h2>Trading</h2><p>[^<]*each unit weighs[^<]*</p>', '', s)
            item_url = 'resource/bulkhead.html' if rel.startswith('tools/') else rel
            output = next((key for key, item in items.items() if item.get('u') == item_url), None)
            recipe = next((r for r in recipes if r['o'] == output and r['c'] == 'Workshop'), None)
            if recipe:
                qty = 2 if rel.startswith('tools/') else 1
                parts = ' and '.join(f"{n * qty:g} {html.escape(items[k]['n'])}" for k, n in recipe['ins'])
                label = html.escape(items[output]['n'])
                example = f'<h2>Plan a workshop batch</h2><p>To make {qty * recipe["q"]:g} units of {label}, set aside {parts}. <a href="{calc}?add={output}&amp;q={qty * recipe["q"]:g}">Open this plan</a> to change the amount or enter your own prices.</p>'
                s = s.replace('</h1>', '</h1>' + example, 1)
        if '<footer' in s:
            s = s.replace('</footer>', f'<nav aria-label="Cookie preferences"><a href="{base}cookies.html">Cookies Policy</a> · <button type="button" data-cookie-settings>Cookie settings</button></nav></footer>')
        else:
            s = s.replace('</body>', f'<footer><a href="{base}cookies.html">Cookies Policy</a> · <button type="button" data-cookie-settings>Cookie settings</button></footer></body>')
        s = s.replace('</head>', f'<link rel="stylesheet" href="{base}assets/cookie-panel.css"></head>')
        panel = f'''<section id="cookie-panel" hidden aria-label="Cookie choices"><b>Your cookie choices</b>
<p>We use essential storage to keep the wiki working. Choose whether to allow Google Analytics and ads. <a href="{base}cookies.html">Cookies Policy</a></p>
<label><input type="checkbox" name="analytics"> Analytics</label> <label><input type="checkbox" name="ads"> Advertising</label>
<div><button data-choice="none">Reject optional</button> <button data-choice="all">Accept all</button> <button data-choice="save">Save choices</button></div></section>'''
        script = f'<script defer src="{base}assets/cookie-settings.js" data-gtm="{html.escape(gtm, quote=True)}" data-client="{html.escape(client if rel in AD_PAGES else "", quote=True)}"></script>'
        s = s.replace('</body>', panel + script + '</body>')
        page.write_text(s, encoding='utf-8')
    shutil.copyfile(Path(__file__).parent / 'viewer/cookie-panel.css', out/'assets/cookie-panel.css')
    # Separate the offline fallback from the network path. Hosted search already fetches search.json.
    js = out / 'assets/site.js'
    if js.exists():
        content = js.read_text(encoding='utf-8')
        if content.startswith('window.SEARCH_INDEX='):
            first, rest = content.split('\n', 1)
            (out/'assets/search-offline.js').write_text(first, encoding='utf-8')
            rest = rest.replace("if(idx)return idx;try", """if(idx)return idx;if(location.protocol==='file:' && !window.SEARCH_INDEX){await new Promise(resolve=>{const tag=document.createElement('script');tag.src=base+'assets/search-offline.js';tag.onload=tag.onerror=resolve;document.head.append(tag)})}try""")
            js.write_text(rest, encoding='utf-8')
