import csv
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urljoin
from playwright.sync_api import sync_playwright

BASE = 'https://www.lidl.co.uk'
CATEGORIES = {'Kitchen & Household': 'kitchen-household', 'DIY & Garden': 'diy-garden', 'Sport & Leisure': 'sport-leisure'}
FIELDS = ['scan_date', 'category', 'product_id', 'name', 'price', 'url']
DATA = Path(__file__).resolve().parent / 'data'
PRICE = re.compile(r'£\s*(\d[\d,]*\.\d{2})\b')

# Find the smallest ancestor of a product link containing a price and no
# other distinct product links. Prefer a machine-readable current price.
EXTRACT = r'''() => Array.from(document.querySelectorAll('a[href*="/p/"]')).map(a => {
 const links = e => new Set([...e.querySelectorAll('a[href*="/p/"]')].map(x => x.href.split('?')[0].split('#')[0]));
 let e = a;
 while (e && e !== document.body) {
   if (links(e).size > 1) return null;
   const t = e.innerText || '';
   if (/£\s*\d/.test(t)) {
     const heading = e.querySelector('h2,h3,h4,[class*="product-title"],[class*="productTitle"]');
     const img = e.querySelector('img[alt]');
     const machine = e.querySelector('[itemprop="price"], [data-price]');
     return {url:a.href, text:t, name:heading?.innerText || a.getAttribute('aria-label') || img?.alt || '', machine:machine?.getAttribute('content') || machine?.getAttribute('data-price') || ''};
   }
   e = e.parentElement;
 }
 return null;
}).filter(Boolean)'''

def parse_card(card):
    path = urlsplit(card['url']).path.rstrip('/')
    match = re.search(r'/p(\d+)$', path)
    # Lidl URLs commonly end in /p followed by the numeric product ID.
    if not match:
        match = re.search(r'/p/(\d+)$', path)
    if not match:
        raise ValueError(f'Unrecognised product URL: {path}')
    prices = PRICE.findall(card['text'])
    machine = card.get('machine', '').strip()
    if re.fullmatch(r'\d+\.\d{2}', machine):
        price = machine
    elif len(set(prices)) == 1:
        price = prices[0].replace(',', '')
    else:
        raise ValueError(f'Ambiguous/missing price: {path}: {prices}')
    name = card.get('name', '').strip()
    if not name or name.lower() in ('image', 'product'):
        lines = [x.strip() for x in card['text'].splitlines() if x.strip()]
        name = next((x for x in lines if len(x) > 4 and '£' not in x and not re.search(r'^(from|in store|available|only|lidl plus|save)\b', x, re.I)), '')
    if not name:
        raise ValueError(f'Missing name: {path}')
    return {'product_id': match.group(1), 'name': ' '.join(name.split()), 'price': price, 'url': BASE + path}

def visit(page, url):
    response = page.goto(url, wait_until='domcontentloaded', timeout=60000)
    if response is None or response.status >= 400:
        raise RuntimeError(f'HTTP failure: {url}: {response.status if response else None}')
    page.wait_for_timeout(1500)
    for label in ['Reject all', 'Reject All', 'Reject optional cookies', 'Only necessary cookies']:
        button = page.get_by_role('button', name=label, exact=True).first
        if button.is_visible():
            button.click(timeout=3000)
            break

def discover(page):
    visit(page, BASE)
    hrefs = page.locator('a[href]').evaluate_all('(as) => as.map(a => a.href)')
    result = {}
    for category, slug in CATEGORIES.items():
        urls = sorted({urljoin(BASE, urlsplit(h).path) for h in hrefs if urlsplit(h).netloc == 'www.lidl.co.uk' and re.fullmatch(r'/c/' + slug + r'/s\d+/?', urlsplit(h).path)})
        if len(urls) != 1:
            raise RuntimeError(f'Cannot uniquely discover {category}: {urls}')
        result[category] = urls[0]
    return result

def scan_category(page, url):
    visit(page, url)

    selector = 'a[href*="/p/"], a[href*="/p1"]'

    page.locator(selector).first.wait_for(timeout=30000)

    for _ in range(40):
        more = page.get_by_text(
            'Load more products', exact=True
        ).first

        if not more.is_visible():
            break

        before = page.locator(selector).count()
        more.click(timeout=10000)

        page.wait_for_function(
            '(args) => document.querySelectorAll(args.selector).length > args.before',
            arg={
                'selector': selector,
                'before': before
            },
            timeout=20000
        )
    else:
        raise RuntimeError('Pagination limit reached')

    body = page.locator('body').inner_text()
    counts = re.findall(
        r'(\d+)\s*/\s*(\d+)\s*Products?', body, re.I
    )

    cards = page.evaluate(EXTRACT)
    rows = {}
    failures = []

    for card in cards:
        try:
            row = parse_card(card)
            key = row['product_id']

            if key in rows and rows[key]['price'] != row['price']:
                raise ValueError(f'Conflicting prices for {key}')

            rows[key] = row

        except ValueError as exc:
            failures.append(str(exc))

    expected = max(
        (int(total) for _, total in counts), default=0
    )

    if failures or not expected or len(rows) != expected:
        raise RuntimeError(
            f'Incomplete extraction: {len(rows)} unique products, '
            f'advertised {expected}; errors: {failures[:10]}'
        )

    return list(rows.values())

def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    with temp.open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    temp.replace(path)

def save(rows, date):
    history = DATA / 'history.csv'
    old = []
    if history.exists():
        with history.open(newline='', encoding='utf-8') as f:
            old = [r for r in csv.DictReader(f) if r['scan_date'] != date]
    write_csv(DATA / 'snapshots' / f'{date}.csv', rows)
    write_csv(DATA / 'latest.csv', rows)
    write_csv(history, old + rows)

def main():
    date = datetime.now(timezone.utc).date().isoformat()
    rows = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(locale='en-GB')
        try:
            for category, url in discover(page).items():
                print(f'Scanning {category}: {url}', flush=True)
                products = scan_category(page, url)
                print(f'{category}: {len(products)} products', flush=True)
                rows.extend(dict(scan_date=date, category=category, **r) for r in products)
        except Exception:
            Path('diagnostics').mkdir(exist_ok=True)
            page.screenshot(path='diagnostics/page.png', full_page=True)
            Path('diagnostics/page.html').write_text(page.content(), encoding='utf-8')
            raise
        finally:
            browser.close()
    rows.sort(key=lambda r: (r['category'], r['name'], r['product_id']))
    save(rows, date)

if __name__ == '__main__':
    main()
