import csv
import re
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

import requests

BASE = 'https://www.lidl.co.uk'
API = BASE + '/q/api/search'
CATEGORIES = {
    "Kitchen & Household": "10068166",
    "DIY & Garden": "10068222",
    "Sport & Leisure": "10068226",
    "Home Living & Furniture": "10068371",
}
FIELDS = ['scan_date', 'category', 'product_id', 'name', 'price', 'url', 'lidl_plus_price', 'available_from', 'available_until', 'ian']
DATA = Path(__file__).resolve().parent / 'data'
UK = ZoneInfo('Europe/London')
DIAGNOSTICS = Path(__file__).resolve().parent / 'diagnostics'

def date_from_timestamp(value):
    return datetime.fromtimestamp(value, UK).date().isoformat() if value is not None else ''


def money(value):
    amount = Decimal(str(value))
    if not amount.is_finite() or amount <= 0:
        raise ValueError(f'Invalid price: {value}')
    return f'{amount:.2f}'


def parse_regular_price(text):
    # Pound format: Regular price £1.29
    match = re.search(
        r'Regular\s+price\s*:?\s*£\s*(\d[\d,]*(?:\.\d{1,2})?)(?![\d.,])',
        text,
        re.I
    )
    if match:
        return money(match.group(1).replace(',', ''))

    # Pence format: Regular price 62p/swede
    match = re.search(
        r'Regular\s+price\s*:?\s*(\d+(?:\.\d+)?)\s*p\b',
        text,
        re.I
    )
    if match:
        return money(Decimal(match.group(1)) / Decimal(100))

    return None


def save_diagnostic(item):
    DIAGNOSTICS.mkdir(parents=True, exist_ok=True)

    pid = str(item.get('code', 'unknown'))
    pid = re.sub(r'[^a-zA-Z0-9_-]', '_', pid)

    path = DIAGNOSTICS / f'product_{pid}.json'

    path.write_text(
        json.dumps(item, indent=2, ensure_ascii=False),
        encoding='utf-8'
    )

    print(f'Diagnostic saved: {path}', flush=True)


def parse_item(item):
    try:
        d = item['gridbox']['data']
        pid = str(d['productId'])
        name = ' '.join(d['fullTitle'].split())
        url = urljoin(BASE, d['canonicalUrl'])

        if (
            not name
            or urlsplit(url).netloc != 'www.lidl.co.uk'
            or not urlsplit(url).path.endswith('/p' + pid)
        ):
            raise ValueError(f'Invalid metadata: {pid}')

        price = d.get('price', {}).get('price')
        offers = d.get('lidlPlus', [])

        plus = {
            money(o['price']['price'])
            for o in offers
            if o.get('price', {}).get('price') is not None
        }

        if len(plus) > 1:
            raise ValueError(f'Ambiguous Lidl Plus price: {pid}')

        if price is None:
            regular = set()

            for offer in offers:
                text = (
                    offer.get('price', {})
                    .get('basePrice', {})
                    .get('text', '')
                )

                parsed = parse_regular_price(text)

                if parsed is not None:
                    regular.add(parsed)

            if len(regular) != 1:
                raise ValueError(
                    f'Missing or ambiguous regular price: {pid} {name}'
                )

            price = regular.pop()

        return dict(
            product_id=pid,
            name=name,
            price=money(price),
            url=url,
            lidl_plus_price=next(iter(plus), ''),
            available_from=date_from_timestamp(d.get('storeStartDate')),
            available_until=date_from_timestamp(d.get('storeEndDate')),
            ian=';'.join(map(str, d.get('ians', [])))
        )

    except Exception:
        save_diagnostic(item)
        raise


def scan_category(session, category, cid):
    rows = {}
    offset = 0
    expected = None

    for _ in range(100):
        response = session.get(
            API,
            params={
                'offset': offset,
                'fetchsize': 100,
                'locale': 'en_GB',
                'assortment': 'GB',
                'version': '2.1.0',
                'category.id': cid
            },
            timeout=30
        )

        response.raise_for_status()
        data = response.json()
        total = int(data['numFound'])

        # Validate category ID only, not the display name.
        selected = data.get('selections', {}).get('values', [])

        if not any(
            s.get('code') == 'category'
            and str(s.get('value')) == str(cid)
            for s in selected
        ):
            raise RuntimeError(
                f'Unexpected category response: {category}\n'
                f'Requested ID: {cid}\n'
                f'API selections: {selected}'
            )

        if expected is None:
            expected = total

        if total != expected or int(data['offset']) != offset:
            raise RuntimeError(f'Pagination changed: {category}')

        items = data['items']

        for item in items:
            row = parse_item(item)
            key = row['product_id']

            if key in rows:
                if rows[key]['price'] != row['price']:
                    raise RuntimeError(
                        f'Conflicting prices for product {key}: '
                        f'{rows[key]["price"]} vs {row["price"]}'
                    )

                print(
                    f'WARNING: Duplicate product {key}: {row["name"]}',
                    flush=True
                )
                continue

            rows[key] = row

        offset += len(items)

        print(
            f'{category}: {offset}/{expected} products',
            flush=True
        )

        if offset == expected:
            return list(rows.values())

        if not items or offset > expected:
            raise RuntimeError(f'Incomplete response: {category}')

    raise RuntimeError(f'Pagination limit: {category}')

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
    date = datetime.now(UK).date().isoformat()
    rows = []
    with requests.Session() as session:
        for category, cid in CATEGORIES.items():
            rows.extend(dict(scan_date=date, category=category, **r)
                        for r in scan_category(session, category, cid))
    if not rows:
        raise RuntimeError('All categories empty; refusing to overwrite CSVs')
    rows.sort(key=lambda r: (r['category'], r['name'], r['product_id']))
    save(rows, date)
    print(f'Saved {len(rows)} products', flush=True)


if __name__ == '__main__':
    main()
