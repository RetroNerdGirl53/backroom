# Backroom 1.0.0

Backroom lifts a FoxPro, Clipper, or dBase shop inventory into SQLite and opens a modern terminal counter. The original `.DBF` is read, then left alone.

## Try the sample shop

```bash
./start-backroom.sh
```

On Windows, double-click `start-backroom.bat`.

That creates a virtualenv if needed, writes the sample hardware shop, imports it into `.backroom/shop.sqlite`, and opens the Textual counter. Search updates as you type. Function keys stay on the bar: F1 help, F3 low stock, F4 cycle count, F5 price check, F6 receiving, F7 ML forecasts, F8 count log, Esc clears, `/` focuses the command line.

F7 walks through readiness (hard-coded day/SKU thresholds), then **Build model** schedules an after-hours XGBoost train. After a successful train, the browse screen shows forecasted stock-out and next-7-day sales next to each item. Charts and training stay on F7. Run `backroom train --dir <shop>` to train immediately. The sample shop seeds synthetic `sales_daily` history. The original `.DBF` stays read-only.

Try:

- `lag skrew`
- `hex bolts under $1`
- `what should i reorder`
- `start cycle count`

## Import a real shop folder

```bash
backroom import --dir /path/to/the/dbf/folder
backroom open --dir /path/to/the/dbf/folder
```

`import` copies the chosen inventory table into SQLite. `open` starts the terminal browse. Add `--web` to open the browser counter on the same database instead.

If the inventory file is not obvious, put `backroom.json` next to the DBFs:

```json
{
  "shop_name": "Main Street Hardware",
  "inventory_file": "STOCK.DBF",
  "encoding": "cp1252",
  "low_stock_at": 5,
  "columns": {"sku": "PARTNO", "desc": "DESC", "qty": "ONHAND", "price": "PRICE"}
}
```

`backroom inspect --dir /path/to/the/folder` prints the file it chose and the columns it mapped.

## Several counters

`backroom setup` asks once how this computer is used: this PC only, the server, or a client. The answer is saved and reused. The server shares the SQLite shop database. Clients open the same browse against that server.

## Offer

Price, trial, and license terms are in `offer.txt` and `LICENSE`.
