import csv
import json
from html import unescape
from decimal import Decimal
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urljoin
from playwright.sync_api import sync_playwright

BASE = 'https://www.lidl.co.uk'
CATEGORIES = {'Kitchen & Household': 'kitchen-household', 'DIY & Garden': 'diy-garden', 'Sport & Leisure': 'sport-leisure'}
FIELDS = ['scan_date', 'category', 'product_id', 'name', 'price', 'url']
DATA = Path(__file__).resolve().parent / 'data'

# Product metadata is present even when visual tiles are still skeletons.
SELECTOR = '.s-product-grid [data-grid-data]'


def parse_card(card):
    product_id = str(card['productId'])
    name = ' '.join(unescape(card['fullTitle']).split())
    path = urlsplit(card['canonicalUrl']).path
    if not name or not path.endswith('/p' + product_id):
        raise ValueError(f'Invalid product metadata: {product_id}')
    price = card.get('price', {}).get('price')
    # Track the regular price, not a conditional Lidl Plus discount.
    if price is None:
        regular = set()
        for offer in card.get('lidlPlus', []):
            text = offer.get('price', {}).get('basePrice', {}).get('text', '')
            match = re.search(r'Regular price\s*£\s*(\d[\d,]*\.\d{2})', text, re.I)
            if match:
                regular.add(match.group(1).replace(',', ''))
        if len(regular) == 1:
            price = regular.pop()
    if price is None:
        raise ValueError(f'Missing regular price: {product_id} {name}')
    amount = Decimal(str(price))
    if not amount.is_finite() or amount <= 0:
        raise ValueError(f'Invalid price: {product_id}')
    return {'product_id': product_id, 'name': name,
            'price': f'{amount:.2f}', 'url': urljoin(BASE, path)}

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
    tiles = page.locator(SELECTOR)
    tiles.first.wait_for(state='attached', timeout=30000)
    expected = 0
    for _ in range(41):
        count_text = page.locator('.s-load-more__text').all_text_contents()
        counts = re.findall(r'(\d+)\s*/\s*(\d+)\s*Products?', ' '.join(count_text), re.I)
        expected = max([expected] + [int(total) for _, total in counts])
        before = tiles.count()
        print(f'Loaded {before} / {expected or "unknown"} tiles', flush=True)
        more = page.get_by_role('button', name='Load more products', exact=True).first
        if expected and before >= expected:
            break
        if not more.is_visible():
            break
        more.click(timeout=10000)
        page.wait_for_function(
            '(args) => document.querySelectorAll(args.selector).length > args.before',
            arg={'selector': SELECTOR, 'before': before}, timeout=30000)
    else:
        raise RuntimeError('Pagination limit reached')
    rows = {}
    for raw in tiles.evaluate_all('(els) => els.map(e => e.getAttribute("data-grid-data"))'):
        row = parse_card(json.loads(raw))
        key = row['product_id']
        if key in rows and rows[key] != row:
            raise RuntimeError(f'Conflicting data for {key}')
        rows[key] = row
    if not expected or len(rows) != expected:
        raise RuntimeError(f'Incomplete extraction: {len(rows)} unique products, advertised {expected}')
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
