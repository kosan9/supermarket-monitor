import argparse
import csv
import json
import re
import time
import traceback

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import urljoin, urlsplit, parse_qs
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright


BASE = 'https://www.aldi.co.uk'

LANDING = BASE + '/specialbuys'

SPECIALBUYS = (
    BASE + '/products/specialbuys/k/1588161416584096'
)

CATEGORIES = {
    'Electricals': (
        'electricals',
        '1588161416584101',
    ),
    'Home': (
        'home',
        '1588161416584104',
    ),
    'Garden': (
        'garden',
        '1588161416584106',
    ),
    'Kitchen': (
        'kitchen',
        '1588161416584105',
    ),
    'Motoring and Travel': (
        'motoring-and-travel',
        '1588161416584107',
    ),
    'Sports and Leisure': (
        'sports-and-leisure',
        '1588161416584108',
    ),
}

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data' / 'aldi'
DIAGNOSTICS = ROOT / 'diagnostics' / 'aldi'

UK = ZoneInfo('Europe/London')

REQUEST_DELAY = 3
PAGE_WAIT = 3000
PAGE_TIMEOUT = 60000
MAX_PAGES = 50

FIELDS = [
    'scan_date',
    'category',
    'product_id',
    'name',
    'price',
    'url',
    'lidl_plus_price',
    'available_from',
    'available_until',
    'ian',
    'original_price',
    'discount_pct',
    'store',
    'offer_dates',
    'label',
    'brand',
    'unit_price',
]


def get_text(element, selector):
    tag = element.select_one(selector)

    if tag is None:
        return ''

    return tag.get_text(' ', strip=True)


def money(value):
    amount = Decimal(str(value))

    if not amount.is_finite() or amount <= 0:
        raise ValueError(f'Invalid price: {value}')

    return f'{amount:.2f}'


def parse_price(text):
    text = text.strip()

    if not text:
        return None

    # Pound format:
    # £19.99
    # £15.00 /0.5 kg
    match = re.fullmatch(
        r'£\s*(\d[\d,]*(?:\.\d{1,2})?)'
        r'(?:\s*/\s*[^/]+)?',
        text,
        re.I,
    )

    if match:
        return money(
            match.group(1).replace(',', '')
        )

    # Pence format:
    # 99p
    # 99p/kg
    match = re.fullmatch(
        r'(\d+)\s*p'
        r'(?:\s*/\s*[^/]+)?',
        text,
        re.I,
    )

    if match:
        return money(
            Decimal(match.group(1)) / Decimal(100)
        )

    raise ValueError(f'Unrecognised price: {text}')


def validate_url(url):
    parsed = urlsplit(url)

    if (
        parsed.scheme != 'https'
        or parsed.netloc != 'www.aldi.co.uk'
    ):
        raise ValueError(f'Invalid ALDI URL: {url}')

    return url


def save_diagnostic(error, context):
    DIAGNOSTICS.mkdir(
        parents=True,
        exist_ok=True,
    )

    stamp = datetime.now(UK).strftime(
        '%Y%m%d_%H%M%S_%f'
    )

    path = DIAGNOSTICS / f'failure_{stamp}.json'

    payload = {
        'timestamp': datetime.now(UK).isoformat(),
        'error': str(error),
        'traceback': traceback.format_exc(),
        'context': context,
    }

    path.write_text(
        json.dumps(
            payload,
            indent=2,
            ensure_ascii=False,
            default=str,
        ),
        encoding='utf-8',
    )

    print(f'Diagnostic saved: {path}', flush=True)


class AldiScanner:

    def __init__(self, page):
        self.page = page
        self.store = ''
        self.context = {}

    def fetch(self, url):
        validate_url(url)

        self.context = {
            'url': url,
            'stage': 'fetch',
        }

        time.sleep(REQUEST_DELAY)

        response = self.page.goto(
            url,
            wait_until='domcontentloaded',
            timeout=PAGE_TIMEOUT,
        )

        status = response.status if response else None

        self.context['http_status'] = status

        if status != 200:
            raise RuntimeError(
                f'HTTP {status}: {url}'
            )

        self.page.wait_for_timeout(PAGE_WAIT)

        validate_url(self.page.url)

        title = self.page.title()

        self.context['title'] = title
        self.context['final_url'] = self.page.url

        if 'access denied' in title.lower():
            raise RuntimeError(
                f'Access denied: {url}'
            )

        soup = BeautifulSoup(
            self.page.content(),
            'html.parser',
        )

        tiles = soup.select(
            'a.product-tile__link'
        )

        self.context['tile_count'] = len(tiles)

        self.context['sample_tiles'] = [
            str(tile)[:5000]
            for tile in tiles[:3]
        ]

        store = self.get_store(soup)

        if store:
            if self.store and self.store != store:
                raise RuntimeError(
                    'Selected store changed: '
                    f'{self.store} -> {store}'
                )

            self.store = store

        self.context['store'] = self.store

        return soup

    @staticmethod
    def get_store(soup):
        tag = soup.select_one(
            '[aria-label^="Selected store"]'
        )

        if tag is None:
            return ''

        label = tag.get('aria-label', '')

        return re.sub(
            r'^Selected store\s*',
            '',
            label,
            flags=re.I,
        ).strip()

    @staticmethod
    def discover_offers(soup):
        offers = {}

        for tag in soup.select('a[href]'):
            url = urljoin(BASE, tag['href'])
            parsed = urlsplit(url)

            if (
                parsed.scheme != 'https'
                or parsed.netloc != 'www.aldi.co.uk'
            ):
                continue

            match = re.fullmatch(
                r'/special-buys/(\d{4}-\d{2}-\d{2})/?',
                parsed.path,
            )

            if match is None:
                continue

            offer_date = match.group(1)

            # Reject invalid calendar dates.
            date.fromisoformat(offer_date)

            # Remove theme and sorting parameters.
            offers[offer_date] = (
                BASE + parsed.path.rstrip('/')
            )

        return dict(sorted(offers.items()))

    @staticmethod
    def result_count(soup):
        counts = set()

        for line in soup.stripped_strings:
            match = re.fullmatch(
                r'([\d,]+)\s+Results?',
                line,
                re.I,
            )

            if match:
                counts.add(
                    int(
                        match.group(1).replace(',', '')
                    )
                )

        if len(counts) != 1:
            raise RuntimeError(
                f'Missing or ambiguous result count: {counts}'
            )

        return counts.pop()

    @staticmethod
    def parse_offer_date(label, scan_date):
        match = re.search(
            r'In Store\s+(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)'
            r'\s+(\d{1,2})\s+([A-Za-z]{3})\b',
            label,
            re.I,
        )

        if not match:
            return ''

        reference = date.fromisoformat(scan_date)

        candidates = []

        for year in (
            reference.year - 1,
            reference.year,
            reference.year + 1,
        ):
            try:
                candidate = datetime.strptime(
                    f'{match.group(1)} {match.group(2)} {year}',
                    '%d %b %Y',
                ).date()

                candidates.append(candidate)

            except ValueError:
                continue

        if not candidates:
            return ''

        nearest = min(
            candidates,
            key=lambda d: abs((d - reference).days),
        )

        return nearest.isoformat()


    def parse_product(
        self,
        tile,
        category,
        scan_date,
        offer_date='',
    ):
        url = validate_url(
            urljoin(BASE, tile['href'])
        )

        parsed = urlsplit(url)

        if not parsed.path.startswith('/product/'):
            raise ValueError(
                f'Unexpected product URL: {url}'
            )

        match = re.search(
            r'-(\d+)/?$',
            parsed.path,
        )

        if not match:
            raise ValueError(
                f'Missing product ID: {url}'
            )

        # Preserve leading zeros.
        pid = match.group(1)

        brand = get_text(
            tile,
            '.product-tile__brandname',
        )

        name = get_text(
            tile,
            '.product-tile__name',
        )

        if not name:
            raise ValueError(
                f'Missing product name: {pid}'
            )

        if brand and not (
            name.casefold() == brand.casefold()
            or name.casefold().startswith(
                brand.casefold() + ' '
            )
        ):
            name = f'{brand} {name}'

        price_text = (
            get_text(
                tile,
                '.base-price__discounted',
            )
            or get_text(
                tile,
                '.base-price__regular',
            )
        )

        price = parse_price(price_text)

        if price is None:
            raise ValueError(
                f'Missing price: {pid} {name}'
            )

        original = parse_price(
            get_text(
                tile,
                '.base-price__was-price',
            )
        )

        discount_pct = ''

        if original is not None:
            current_value = Decimal(price)
            original_value = Decimal(original)

            if original_value <= current_value:
                raise ValueError(
                    f'Invalid discount: {pid} '
                    f'{price} / {original}'
                )

            discount = (
                (original_value - current_value)
                / original_value
                * Decimal(100)
            )

            discount_pct = f'{discount:.2f}'

        label = get_text(
            tile,
            '.product-tile__badges',
        )

        offer_date = (
            offer_date
            or self.parse_offer_date(label, scan_date)
        )

        return {
            'scan_date': scan_date,
            'category': category,
            'product_id': pid,
            'name': name,
            'price': price,
            'url': BASE + parsed.path,
            'lidl_plus_price': '',
            'available_from': offer_date,
            'available_until': '',
            'ian': '',
            'original_price': original or '',
            'discount_pct': discount_pct,
            'store': self.store,
            'offer_dates': offer_date,
            'label': label,
            'brand': brand,
            'unit_price': (
                price_text
                if '/' in price_text
                else get_text(
                    tile,
                    '.product-tile__comparison-price',
                )
            ),
        }

    def scan_listing(
        self,
        url,
        category,
        scan_date,
        offer_date='',
    ):
        rows = {}
        visited = set()

        expected = None
        total_seen = 0
        listing_path = urlsplit(url).path.rstrip('/')

        for page_number in range(
            1,
            MAX_PAGES + 1,
        ):
            if url in visited:
                raise RuntimeError(
                    f'Pagination loop: {url}'
                )

            visited.add(url)

            soup = self.fetch(url)

            self.context.update({
                'stage': 'parse_listing',
                'category': category,
                'page_number': page_number,
                'offer_date': offer_date,
            })

            count = self.result_count(soup)

            if expected is None:
                expected = count

            if count != expected:
                raise RuntimeError(
                    f'Result count changed: '
                    f'{expected} -> {count}'
                )

            if (
                urlsplit(self.page.url).path.rstrip('/')
                != listing_path
            ):
                raise RuntimeError(
                    f'Unexpected listing redirect: '
                    f'{self.page.url}'
                )

            current_page = soup.select_one(
                '[data-test="current-page"]'
            )

            if current_page:
                displayed_page = int(
                    current_page.get_text(strip=True)
                )

                if displayed_page != page_number:
                    raise RuntimeError(
                        f'Unexpected page number: '
                        f'{displayed_page} != {page_number}'
                    )
            elif page_number > 1:
                raise RuntimeError(
                    'Pagination marker missing'
                )

            tiles = soup.select(
                'a.product-tile__link'
            )

            if not tiles and total_seen < expected:
                raise RuntimeError(
                    f'Empty page: {url}'
                )

            for tile in tiles:
                try:
                    row = self.parse_product(
                        tile,
                        category,
                        scan_date,
                        offer_date,
                    )

                except Exception:
                    self.context['failed_tile'] = (
                        str(tile)[:10000]
                    )
                    raise

                pid = row['product_id']

                if pid in rows:
                    self.context['duplicate_product'] = pid

                    raise RuntimeError(
                        f'Duplicate product in listing: {pid}'
                    )

                rows[pid] = row

            total_seen += len(tiles)

            self.context.update({
                'expected': expected,
                'total_seen': total_seen,
                'unique_products': len(rows),
            })

            print(
                f'{category}: '
                f'page {page_number}, '
                f'{total_seen}/{expected} products',
                flush=True,
            )

            if total_seen > expected:
                raise RuntimeError(
                    f'Too many products: {url}'
                )

            next_page = soup.select_one(
                'a[data-test="next-page"][href]'
            )

            if next_page is None:
                break

            if total_seen >= expected:
                raise RuntimeError(
                    'Unexpected additional page'
                )

            next_url = validate_url(
                urljoin(BASE, next_page['href'])
            )

            parsed = urlsplit(next_url)

            if parsed.path.rstrip('/') != listing_path:
                raise RuntimeError(
                    f'Unexpected pagination path: {next_url}'
                )

            page_values = parse_qs(
                parsed.query
            ).get('page', [])

            if page_values != [str(page_number + 1)]:
                raise RuntimeError(
                    f'Invalid next-page URL: {next_url}'
                )

            url = next_url

        else:
            raise RuntimeError(
                f'Pagination limit reached: {category}'
            )

        if (
            total_seen != expected
            or len(rows) != expected
        ):
            raise RuntimeError(
                f'Incomplete listing: {category}, '
                f'{len(rows)}/{expected}'
            )

        return rows

    def merge_products(self, all_rows, incoming):
        for pid, row in incoming.items():

            if pid not in all_rows:
                all_rows[pid] = row
                continue

            existing = all_rows[pid]

            if existing['price'] != row['price']:
                self.context['price_conflict'] = {
                    'existing': existing,
                    'incoming': row,
                }

                raise RuntimeError(
                    f'Conflicting prices for {pid}: '
                    f'{existing["price"]} vs '
                    f'{row["price"]}'
                )

            if (
                existing['original_price']
                and row['original_price']
                and existing['original_price']
                != row['original_price']
            ):
                self.context['original_price_conflict'] = {
                    'existing': existing,
                    'incoming': row,
                }

                raise RuntimeError(
                    f'Conflicting original prices: {pid}'
                )

            dates = set(
                existing['offer_dates'].split(';')
                + row['offer_dates'].split(';')
            )

            dates.discard('')

            existing['offer_dates'] = ';'.join(
                sorted(dates)
            )

            # A single confirmed date is unambiguous.
            # Preserve all dates separately if there
            # is more than one.
            existing['available_from'] = (
                next(iter(dates))
                if len(dates) == 1
                else ''
            )

            # Supplement missing promotional metadata.
            if (
                not existing['original_price']
                and row['original_price']
            ):
                existing['original_price'] = (
                    row['original_price']
                )
                existing['discount_pct'] = (
                    row['discount_pct']
                )


def read_csv(path):
    if not path.exists():
        return []

    with path.open(
        newline='',
        encoding='utf-8-sig',
    ) as f:
        reader = csv.DictReader(f)

        if reader.fieldnames != FIELDS:
            raise RuntimeError(
                f'Unexpected CSV schema: {path}'
            )

        return list(reader)


def write_csv(path, rows):
    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    temp = path.with_suffix('.tmp')

    with temp.open(
        'w',
        newline='',
        encoding='utf-8',
    ) as f:
        writer = csv.DictWriter(
            f,
            fieldnames=FIELDS,
        )

        writer.writeheader()
        writer.writerows(rows)

    temp.replace(path)


def save(rows, scan_date):
    history_path = DATA / 'history.csv'

    old = [
        row
        for row in read_csv(history_path)
        if row['scan_date'] != scan_date
    ]

    write_csv(
        DATA / 'snapshots' / f'{scan_date}.csv',
        rows,
    )

    write_csv(
        history_path,
        old + [
            row for row in rows
            if row['scan_date'] == scan_date
        ],
    )

    write_csv(
        DATA / 'latest.csv',
        rows,
    )


def report_changes(previous, current):
    if not previous:
        print(
            '\nFirst scan: establishing baseline',
            flush=True,
        )
        return

    old = {
        row['product_id']: row
        for row in previous
    }

    new_count = 0
    reduced_count = 0
    increased_count = 0

    print('\nChanges since previous scan:')

    for row in current:
        pid = row['product_id']
        name = row['name']

        current_price = Decimal(row['price'])

        if pid not in old:
            new_count += 1

            print(
                f'NEW: £{current_price:.2f} | {name}'
            )
            continue

        previous_store = old[pid]['store']

        # Avoid interpreting store-specific prices
        # as a price change.
        if previous_store != row['store']:
            continue

        old_price = Decimal(old[pid]['price'])

        if current_price < old_price:
            reduced_count += 1

            print(
                f'DROP: £{old_price:.2f} -> '
                f'£{current_price:.2f} | {name}'
            )

        elif current_price > old_price:
            increased_count += 1

            print(
                f'RISE: £{old_price:.2f} -> '
                f'£{current_price:.2f} | {name}'
            )

    current_ids = {
        row['product_id']
        for row in current
    }

    missing_count = len(
        set(old) - current_ids
    )

    print(f'\nNew products: {new_count}')
    print(f'Price reductions: {reduced_count}')
    print(f'Price increases: {increased_count}')
    print(f'No longer listed: {missing_count}')


def main():
    parser = argparse.ArgumentParser(
        description='ALDI UK price scanner'
    )

    parser.add_argument(
        '--headed',
        action='store_true',
        help='Show Chromium browser',
    )

    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Scan without saving CSV files',
    )

    args = parser.parse_args()

    scan_date = datetime.now(UK).date().isoformat()
    all_rows = {}

    scanner = None

    print(f'ALDI scan date: {scan_date}', flush=True)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=not args.headed,
            )

            try:
                page = browser.new_page()
                scanner = AldiScanner(page)
                unavailable_categories = set()

                for category, (slug, category_id) in CATEGORIES.items():

                    url = (
                        f'{BASE}/products/specialbuys/'
                        f'{slug}/k/{category_id}'
                    )

                    print(
                        f'\nScanning {category}...',
                        flush=True,
                    )

                    try:
                        products = scanner.scan_listing(
                            url,
                            category,
                            scan_date,
                        )
                    except RuntimeError as error:
                        if (
                            category == 'Garden'
                            and str(error) == f'Unexpected listing redirect: {BASE}/products'
                        ):
                            print(
                                f'WARNING: {category} temporarily unavailable',
                                flush=True,
                            )
                            unavailable_categories.add(category)
                            continue

                        raise


                    scanner.merge_products(
                        all_rows,
                        products,
                    )

            finally:
                browser.close()

        if not all_rows:
            raise RuntimeError(
                'Empty scan; refusing to overwrite CSVs'
            )

        rows = sorted(
            all_rows.values(),
            key=lambda row: (
                row['category'],
                row['name'],
                row['product_id'],
            ),
        )

        print('\nScan complete')
        print(f'Selected store: {scanner.store or "Unknown"}')
        print(f'Unique products: {len(rows)}')

        discounted = sum(
            bool(row['original_price'])
            for row in rows
        )

        upcoming = sum(
            any(
                d > scan_date
                for d in row['offer_dates'].split(';')
                if d
            )
            for row in rows
        )

        print(f'Discounted products: {discounted}')
        print(f'Upcoming products: {upcoming}')

        previous = read_csv(
            DATA / 'latest.csv'
        )

        if unavailable_categories:
            preserved = [
                row for row in previous
                if row['category'] in unavailable_categories
            ]

            rows.extend(preserved)

            print(
                f'WARNING: Partial scan. '
                f'Unavailable categories: {unavailable_categories}',
                flush=True,
            )

            print(
                f'Preserved {len(preserved)} previous products',
                flush=True,
            )

        report_changes(previous, rows)


        if args.dry_run:
            print(
                '\nDry run complete. No CSV files written.'
            )
            return

        save(rows, scan_date)

        print(
            f'\nSaved {len(rows)} products',
            flush=True,
        )

        print(f'Output: {DATA}', flush=True)

    except Exception as error:
        try:
            save_diagnostic(
                error,
                scanner.context if scanner else {},
            )

        except Exception as diagnostic_error:
            print(
                f'Unable to save diagnostic: '
                f'{diagnostic_error}',
                flush=True,
            )

        raise


if __name__ == '__main__':
    main()
