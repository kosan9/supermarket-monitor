
import csv
import html
import webbrowser

from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo


PORT = 8088
ROOT = Path(__file__).resolve().parent
UK = ZoneInfo("Europe/London")

SOURCES = {
    "Lidl": ROOT / "data" / "latest.csv",
    "Aldi": ROOT / "data" / "aldi" / "latest.csv",
}

TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Supermarket Monitor</title>

<style>
    body {
        font-family: -apple-system, BlinkMacSystemFont, Arial, sans-serif;
        background: #f4f5f7;
        color: #222;
        margin: 24px;
        font-size: 14px;
    }

    h1 { margin-bottom: 5px; }

    .info {
        color: #666;
        margin-bottom: 20px;
        line-height: 1.8;
    }

    .summary {
        display: flex;
        gap: 12px;
        flex-wrap: wrap;
        margin: 20px 0;
    }

    .summary-box {
        background: white;
        border: 1px solid #ddd;
        border-radius: 8px;
        padding: 12px 20px;
        min-width: 100px;
    }

    .summary-box strong {
        display: block;
        font-size: 24px;
        margin-top: 5px;
    }

    .controls {
        display: flex;
        gap: 12px;
        margin-bottom: 12px;
        flex-wrap: wrap;
        align-items: center;
    }

    input, select, button {
        padding: 10px;
        font-size: 14px;
        border: 1px solid #ccc;
        border-radius: 6px;
        background: white;
    }

    input[type="search"] { width: 280px; }

    button { cursor: pointer; }

    label { cursor: pointer; }

    table {
        width: 100%;
        border-collapse: collapse;
        background: white;
    }

    th, td {
        padding: 10px 12px;
        border-bottom: 1px solid #ddd;
        text-align: left;
    }

    th {
        background: #263445;
        color: white;
        cursor: pointer;
        position: sticky;
        top: 0;
        white-space: nowrap;
    }

    tr:hover { background: #eaf2ff; }

    a {
        color: #1756a9;
        text-decoration: none;
    }

    a:hover { text-decoration: underline; }

    .price {
        text-align: right;
        white-space: nowrap;
    }

    .plus {
        color: #d00000;
        font-weight: bold;
    }

    .original {
        color: #888;
        text-decoration: line-through;
    }

    .discount {
        color: #16803c;
        font-weight: bold;
    }

    .date { white-space: nowrap; }

    .upcoming {
        color: #1756a9;
        font-weight: bold;
    }

    .unit {
        font-size: 11px;
        color: #666;
        margin-top: 4px;
    }

    .label {
        font-size: 11px;
        color: #666;
        margin-top: 4px;
    }

    .store-badge {
        display: inline-block;
        padding: 4px 8px;
        border-radius: 4px;
        font-weight: bold;
    }

    .lidl {
        background: #fff1a8;
        color: #0050aa;
    }

    .aldi {
        background: #dceeff;
        color: #004477;
    }

    .count {
        padding: 10px 0;
        color: #666;
    }

    .table-wrap {
        overflow: auto;
        max-height: 75vh;
    }

    .warning {
        color: #a65b00;
    }

    .note {
        font-size: 12px;
        color: #666;
        margin-top: 12px;
    }
</style>
</head>

<body>

<h1>Supermarket Monitor</h1>

<div class="info">
    SCAN_INFO
</div>

<div class="summary">
    <div class="summary-box">
        Total products
        <strong>TOTAL_COUNT</strong>
    </div>

    <div class="summary-box">
        Lidl
        <strong>LIDL_COUNT</strong>
    </div>

    <div class="summary-box">
        Aldi
        <strong>ALDI_COUNT</strong>
    </div>

    <div class="summary-box">
        Aldi discounts
        <strong>DISCOUNT_COUNT</strong>
    </div>

    <div class="summary-box">
        Upcoming
        <strong>UPCOMING_COUNT</strong>
    </div>
</div>

<div class="controls">

    <input id="search"
           type="search"
           placeholder="Search product or ID..."
           oninput="filterRows()">

    <select id="supermarket"
            onchange="updateCategories()">
        <option value="">All supermarkets</option>
        <option value="Lidl">Lidl</option>
        <option value="Aldi">Aldi</option>
    </select>

    <select id="category"
            onchange="filterRows()">
        <option value="">All categories</option>
    </select>

    <label>
        <input id="discountOnly"
               type="checkbox"
               onchange="filterRows()">
        Offers only
    </label>

    <label>
        <input id="upcomingOnly"
               type="checkbox"
               onchange="filterRows()">
        Upcoming only
    </label>

    <button onclick="resetFilters()">
        Reset
    </button>

    <button onclick="location.reload()">
        Refresh
    </button>

</div>

<div class="count" id="count"></div>

<div class="table-wrap">
<table id="products">
<thead>
<tr>
    <th onclick="sortTable(0)">Store ↕</th>
    <th onclick="sortTable(1)">Category ↕</th>
    <th onclick="sortTable(2)">Product ↕</th>
    <th onclick="sortTable(3)">Price ↕</th>
    <th onclick="sortTable(4)">Was ↕</th>
    <th onclick="sortTable(5)">Save % ↕</th>
    <th onclick="sortTable(6)">Lidl Plus ↕</th>
    <th onclick="sortTable(7)">From ↕</th>
    <th onclick="sortTable(8)">Until ↕</th>
    <th onclick="sortTable(9)">Product ID ↕</th>
</tr>
</thead>

<tbody>
TABLE_ROWS
</tbody>

</table>
</div>

<div class="note">
    Prices are from the latest saved scans.
    Stock availability is not guaranteed.
    Weight-based prices must be compared using their units.
</div>

<script>

const tbody = document.querySelector("#products tbody");

let lastColumn = -1;
let ascending = true;

function updateCategories() {
    const supermarket =
        document.getElementById("supermarket").value;

    const select =
        document.getElementById("category");

    const previous = select.value;

    const categories = new Set();

    for (const row of tbody.rows) {
        if (!supermarket ||
            row.dataset.store === supermarket) {
            categories.add(row.dataset.category);
        }
    }

    select.replaceChildren(
        new Option("All categories", "")
    );

    [...categories].sort().forEach(category => {
        select.add(new Option(category, category));
    });

    if (categories.has(previous)) {
        select.value = previous;
    }

    filterRows();
}

function filterRows() {
    const query =
        document.getElementById("search")
            .value.toLowerCase().trim();

    const supermarket =
        document.getElementById("supermarket").value;

    const category =
        document.getElementById("category").value;

    const discountOnly =
        document.getElementById("discountOnly").checked;

    const upcomingOnly =
        document.getElementById("upcomingOnly").checked;

    const words = query.split(/\\s+/).filter(Boolean);

    let visible = 0;

    for (const row of tbody.rows) {
        const searchable = row.textContent.toLowerCase();

        const matchesSearch = words.every(
            word => searchable.includes(word)
        );

        const matchesStore =
            !supermarket ||
            row.dataset.store === supermarket;

        const matchesCategory =
            !category ||
            row.dataset.category === category;

        const matchesDiscount =
            !discountOnly ||
            row.dataset.discount === "1";

        const matchesUpcoming =
            !upcomingOnly ||
            row.dataset.upcoming === "1";

        const show =
            matchesSearch &&
            matchesStore &&
            matchesCategory &&
            matchesDiscount &&
            matchesUpcoming;

        row.style.display = show ? "" : "none";

        if (show) visible++;
    }

    document.getElementById("count").innerText =
        visible + " of " + tbody.rows.length + " products";
}

function sortTable(column) {
    ascending =
        column === lastColumn ? !ascending : true;

    lastColumn = column;

    const rows = Array.from(tbody.rows);

    const numericColumns = [3, 4, 5, 6];

    rows.sort((a, b) => {
        const cellA = a.cells[column];
        const cellB = b.cells[column];

        let x = cellA.dataset.sort ??
                cellA.textContent.trim();

        let y = cellB.dataset.sort ??
                cellB.textContent.trim();

        if (!x) return y ? 1 : 0;
        if (!y) return -1;

        let result;

        if (numericColumns.includes(column)) {
            result = Number(x) - Number(y);
        } else {
            result = x.localeCompare(y, undefined, {
                numeric: true,
                sensitivity: "base"
            });
        }

        return ascending ? result : -result;
    });

    rows.forEach(row => tbody.appendChild(row));
}

function resetFilters() {
    document.getElementById("search").value = "";
    document.getElementById("supermarket").value = "";
    document.getElementById("category").value = "";
    document.getElementById("discountOnly").checked = false;
    document.getElementById("upcomingOnly").checked = false;

    updateCategories();
}

updateCategories();

</script>
</body>
</html>
"""


def esc(value):
    return html.escape(str(value or ""), quote=True)


def number(value):
    if value is None or value == "":
        return None

    try:
        result = Decimal(str(value))

        if not result.is_finite():
            return None

        return result

    except (InvalidOperation, ValueError):
        return None


def price(value):
    amount = number(value)

    if amount is None:
        return ""

    return f"£{amount:.2f}"


def percentage(value):
    amount = number(value)

    if amount is None:
        return ""

    return f"{amount:.2f}".rstrip("0").rstrip(".") + "%"


def safe_url(value):
    parsed = urlsplit(value or "")

    if (
        parsed.scheme == "https"
        and parsed.netloc in {
            "www.lidl.co.uk",
            "www.aldi.co.uk",
            "lidl.co.uk",
            "aldi.co.uk",
        }
    ):
        return esc(value)

    return "#"


def load_products():
    products = []
    scan_info = []

    for supermarket, path in SOURCES.items():

        if not path.exists():
            scan_info.append(
                f'<span class="warning">'
                f'{supermarket}: no scan data'
                f'</span>'
            )
            continue

        try:
            with path.open(
                encoding="utf-8-sig",
                newline="",
            ) as f:
                rows = list(csv.DictReader(f))

            dates = sorted({
                row.get("scan_date", "")
                for row in rows
                if row.get("scan_date")
            })

            last_scan = dates[-1] if dates else "Unknown"

            info = (
                f"<strong>{supermarket}</strong>: "
                f"{esc(last_scan)} — {len(rows)} products"
            )

            if supermarket == "Aldi":
                stores = sorted({
                    row.get("store", "")
                    for row in rows
                    if row.get("store")
                })

                if stores:
                    info += (
                        " — Selected store: "
                        + esc(", ".join(stores))
                    )

            scan_info.append(info)

            for row in rows:
                row["supermarket"] = supermarket
                products.append(row)

        except (OSError, csv.Error, UnicodeError) as error:
            scan_info.append(
                f'<span class="warning">'
                f'{supermarket}: {esc(error)}'
                f'</span>'
            )

    return products, scan_info


def is_discounted(product):
    regular = number(product.get("price"))
    original = number(product.get("original_price"))
    plus = number(product.get("lidl_plus_price"))

    if regular is None:
        return False

    return (
        (original is not None and original > regular)
        or
        (plus is not None and plus < regular)
    )


def is_upcoming(product, today):
    dates = product.get("offer_dates", "").split(";")

    available_from = product.get("available_from", "")

    if available_from:
        dates.append(available_from)

    return any(d > today for d in dates if d)


def render_page():
    products, scan_info = load_products()

    today = datetime.now(UK).date().isoformat()

    rows = []

    for p in products:
        supermarket = p["supermarket"]
        category = p.get("category", "")

        discounted = is_discounted(p)
        upcoming = is_upcoming(p, today)

        product_id = (
            p.get("ian")
            or p.get("product_id")
            or ""
        )

        available_from = p.get("available_from", "")

        offer_dates = p.get("offer_dates", "")

        display_dates = (
            available_from
            or offer_dates.replace(";", ", ")
        )

        unit = p.get("unit_price", "")
        label = p.get("label", "")

        unit_html = (
            f'<div class="unit">{esc(unit)}</div>'
            if unit else ""
        )

        label_html = (
            f'<div class="label">{esc(label)}</div>'
            if label else ""
        )

        date_class = "date upcoming" if upcoming else "date"

        rows.append(f"""
        <tr data-store="{esc(supermarket)}"
            data-category="{esc(category)}"
            data-discount="{int(discounted)}"
            data-upcoming="{int(upcoming)}">

            <td>
                <span class="store-badge {supermarket.lower()}">
                    {esc(supermarket)}
                </span>
            </td>

            <td>{esc(category)}</td>

            <td>
                <a href="{safe_url(p.get('url'))}"
                   target="_blank"
                   rel="noopener noreferrer">
                    {esc(p.get('name'))}
                </a>
                {label_html}
            </td>

            <td class="price"
                data-sort="{esc(p.get('price'))}">
                {price(p.get('price'))}
                {unit_html}
            </td>

            <td class="price original"
                data-sort="{esc(p.get('original_price'))}">
                {price(p.get('original_price'))}
            </td>

            <td class="price discount"
                data-sort="{esc(p.get('discount_pct'))}">
                {percentage(p.get('discount_pct'))}
            </td>

            <td class="price plus"
                data-sort="{esc(p.get('lidl_plus_price'))}">
                {price(p.get('lidl_plus_price'))}
            </td>

            <td class="{date_class}">
                {esc(display_dates)}
            </td>

            <td class="date">
                {esc(p.get('available_until'))}
            </td>

            <td>{esc(product_id)}</td>

        </tr>
        """)

    lidl_count = sum(
        p["supermarket"] == "Lidl"
        for p in products
    )

    aldi_count = sum(
        p["supermarket"] == "Aldi"
        for p in products
    )

    discount_count = sum(
        p["supermarket"] == "Aldi"
        and is_discounted(p)
        for p in products
    )

    upcoming_count = sum(
        is_upcoming(p, today)
        for p in products
    )

    return (
        TEMPLATE
        .replace("SCAN_INFO", "<br>".join(scan_info))
        .replace("TOTAL_COUNT", str(len(products)))
        .replace("LIDL_COUNT", str(lidl_count))
        .replace("ALDI_COUNT", str(aldi_count))
        .replace("DISCOUNT_COUNT", str(discount_count))
        .replace("UPCOMING_COUNT", str(upcoming_count))
        .replace("TABLE_ROWS", "\n".join(rows))
    )


class Handler(BaseHTTPRequestHandler):

    def do_GET(self):
        if urlsplit(self.path).path != "/":
            self.send_error(404)
            return

        try:
            content = render_page().encode("utf-8")

            self.send_response(200)
            self.send_header(
                "Content-Type",
                "text/html; charset=utf-8",
            )
            self.send_header(
                "Content-Length",
                str(len(content)),
            )
            self.send_header(
                "Cache-Control",
                "no-store",
            )
            self.end_headers()
            self.wfile.write(content)

        except Exception as error:
            self.send_error(500, str(error))


def main():
    url = f"http://127.0.0.1:{PORT}"

    server = HTTPServer(
        ("127.0.0.1", PORT),
        Handler,
    )

    print(f"Supermarket Monitor: {url}")
    print("Press Ctrl+C to stop.")

    webbrowser.open(url)

    try:
        server.serve_forever()

    except KeyboardInterrupt:
        print("\nViewer stopped.")

    finally:
        server.server_close()


if __name__ == "__main__":
    main()
