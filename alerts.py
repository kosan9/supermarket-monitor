import csv
import json
import re
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'


def normalize(text):
    return ' '.join(re.findall(r'\w+', text.casefold()))


def matches(name, keyword):
    # A * matches zero or more whole words; other text is literal.
    parts = [re.escape(normalize(p)) for p in keyword.split('*')]
    pattern = r'\b' + r'(?:\s+\w+)*\s+'.join(parts) + r'\b'
    return bool(re.search(pattern, normalize(name)))


def find_alerts(products, rules):
    results = []
    for product in products:
        regular = Decimal(product['price'])
        plus = product.get('lidl_plus_price', '')
        effective = min(regular, Decimal(plus)) if plus else regular
        matched = []
        for rule in rules:
            if not any(matches(product['name'], k) for k in rule['keywords']):
                continue
            limit = rule.get('max_price')
            if limit is None or effective <= Decimal(str(limit)):
                matched.append(rule['name'])
        if matched:
            results.append(dict(product, watchlist='; '.join(matched),
                                matched_price=f'{effective:.2f}',
                                requires_lidl_plus='yes' if effective < regular else 'no'))
    return results


def main():
    rules = json.loads((ROOT / 'watchlist.json').read_text(encoding='utf-8'))
    with (DATA / 'latest.csv').open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames
        products = list(reader)
    if not fields or not products:
        raise RuntimeError('Missing or empty latest.csv')
    alerts = find_alerts(products, rules)
    target = DATA / 'alerts.csv'
    temp = target.with_suffix('.tmp')
    with temp.open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields + ['watchlist', 'matched_price', 'requires_lidl_plus'])
        writer.writeheader()
        writer.writerows(alerts)
    temp.replace(target)
    print(f'Watchlist: {len(alerts)} matches')
    for row in alerts:
        suffix = ' (Lidl Plus)' if row['requires_lidl_plus'] == 'yes' else ''
        print(f"£{row['matched_price']}{suffix} | {row['name']} | {row['url']}")


if __name__ == '__main__':
    main()
