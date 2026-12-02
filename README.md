# Lidl UK price monitor

Experimental public offer scanner for Kitchen & Household, DIY & Garden, and Sport & Leisure. Runs Wednesday and Saturday at 20:17 UTC, or manually via Actions. No secrets required.

## Setup
Create a new empty GitHub repository, copy these files (including .github), commit and push to the default branch. Open Actions > Lidl Price Scanner > Run workflow. If pushes are rejected, check repository Actions workflow permissions and branch protection.

## Output
- `data/latest.csv`: most recent successful scan
- `data/history.csv`: one observation per category/product/date
- `data/snapshots/YYYY-MM-DD.csv`: daily snapshots (same-day reruns replace the previous snapshot)

Prices are GBP. These are advertised offers, not local stock. Product IDs may change between promotions. The scanner discovers category links, loads more products, and checks the unique product count against the advertised count. Ambiguous prices cause a failure rather than recording an incorrect price. Failed scans do not commit CSVs. Current/upcoming coverage depends on the category listing. Promotion dates and original prices are not yet extracted.

## Local run
```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
python scanner.py
```

## Validation status
Python syntax checked only. Live HTML selectors, price extraction and access from GitHub runners require a first manual run. On failure download scanner-diagnostics from the Actions run. Review Lidl's applicable terms before scheduling; stop if automated access is denied. No CAPTCHA bypass or proxy rotation.
