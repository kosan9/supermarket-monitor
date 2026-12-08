
import csv
import html
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler
import webbrowser

PORT = 8088
CSV_FILE = Path(__file__).parent / "data" / "latest.csv"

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
    .info { color: #666; margin-bottom: 20px; }
    .controls {
        display: flex;
        gap: 12px;
        margin-bottom: 20px;
        flex-wrap: wrap;
    }
    input, select {
        padding: 10px;
        font-size: 14px;
        border: 1px solid #ccc;
        border-radius: 6px;
        background: white;
    }
    input { width: 280px; }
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
    a { color: #1756a9; text-decoration: none; }
    a:hover { text-decoration: underline; }
    .price { text-align: right; white-space: nowrap; }
    .plus { color: #d00000; font-weight: bold; }
    .date { white-space: nowrap; }
    .count { padding: 10px 0; color: #666; }
    .table-wrap { overflow-x: auto; }
</style>
</head>
<body>

<h1>Supermarket Monitor</h1>
<div class="info">Last scan: SCAN_DATE</div>

<div class="controls">
    <input id="search" type="search"
           placeholder="Search product or IAN..."
           oninput="filterRows()">

    <select id="category" onchange="filterRows()">
        <option value="">All categories</option>
        CATEGORY_OPTIONS
    </select>
</div>

<div class="count" id="count"></div>

<div class="table-wrap">
<table id="products">
<thead>
<tr>
    <th onclick="sortTable(0)">Category ↕</th>
    <th onclick="sortTable(1)">Product ↕</th>
    <th onclick="sortTable(2)">Price ↕</th>
    <th onclick="sortTable(3)">Plus Price ↕</th>
    <th onclick="sortTable(4)">From ↕</th>
    <th onclick="sortTable(5)">Until ↕</th>
    <th onclick="sortTable(6)">IAN ↕</th>
</tr>
</thead>
<tbody>
TABLE_ROWS
</tbody>
</table>
</div>

<script>
const tbody = document.querySelector("#products tbody");
let lastColumn = -1;
let ascending = true;

function filterRows() {
    const query = document.getElementById("search")
        .value.toLowerCase();

    const category = document.getElementById("category").value;
    let visible = 0;

    for (const row of tbody.rows) {
        const matchesSearch =
            row.innerText.toLowerCase().includes(query);

        const matchesCategory =
            !category || row.cells[0].innerText === category;

        const show = matchesSearch && matchesCategory;
        row.style.display = show ? "" : "none";

        if (show) visible++;
    }

    document.getElementById("count").innerText =
        visible + " of " + tbody.rows.length + " products";
}

function sortTable(column) {
    ascending = column === lastColumn ? !ascending : true;
    lastColumn = column;

    const rows = Array.from(tbody.rows);

    rows.sort((a, b) => {
        let x = a.cells[column].innerText.trim();
        let y = b.cells[column].innerText.trim();

        let result;

        if (column === 2 || column === 3) {
            if (!x) return y ? 1 : 0;
            if (!y) return -1;

            x = parseFloat(x.replace("£", ""));
            y = parseFloat(y.replace("£", ""));
            result = x - y;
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

filterRows();
</script>
</body>
</html>
"""


def esc(value):
    return html.escape(str(value or ""), quote=True)


def price(value):
    if not value:
        return ""
    return f"£{float(value):.2f}"


def render_page():
    with CSV_FILE.open(encoding="utf-8-sig", newline="") as f:
        products = list(csv.DictReader(f))

    categories = sorted({
        p["category"] for p in products
    })

    options = "".join(
        f'<option value="{esc(c)}">{esc(c)}</option>'
        for c in categories
    )

    rows = []

    for p in products:
        rows.append(f"""
        <tr>
            <td>{esc(p["category"])}</td>
            <td>
                <a href="{esc(p["url"])}"
                   target="_blank" rel="noopener noreferrer">
                    {esc(p["name"])}
                </a>
            </td>
            <td class="price">
                {price(p["price"])}
            </td>
            <td class="price plus">
                {price(p.get("lidl_plus_price"))}
            </td>
            <td class="date">
                {esc(p.get("available_from"))}
            </td>
            <td class="date">
                {esc(p.get("available_until"))}
            </td>
            <td>{esc(p.get("ian"))}</td>
        </tr>
        """)

    scan_date = max(
        (p["scan_date"] for p in products),
        default="Unknown"
    )

    return (
        TEMPLATE
        .replace("SCAN_DATE", esc(scan_date))
        .replace("CATEGORY_OPTIONS", options)
        .replace("TABLE_ROWS", "\n".join(rows))
    )


class Handler(BaseHTTPRequestHandler):

    def do_GET(self):
        if self.path != "/":
            self.send_error(404)
            return

        try:
            content = render_page().encode("utf-8")
        except Exception as e:
            self.send_error(500, str(e))
            return

        self.send_response(200)
        self.send_header(
            "Content-Type", "text/html; charset=utf-8"
        )
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    server = HTTPServer(("127.0.0.1", PORT), Handler)

    url = f"http://localhost:{PORT}"

    print(f"Reading: {CSV_FILE}")
    print(f"Open: {url}", flush=True)
    print("Press Ctrl+C to stop.")

    webbrowser.open(url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    finally:
        server.server_close()

