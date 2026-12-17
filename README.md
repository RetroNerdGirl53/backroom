# Backroom 0.9.1

Backroom is a counter for a shop that still keeps inventory in a FoxPro, Clipper, or dBase file on one PC. It reads the `.DBF` files in place. It does not write them.

The screen is the old browse: a stock list, a record count, a command line, and function keys. Search is fuzzy, commands can be ordinary sentences, and the steps at the counter are small programs you can edit.

## Run the sample shop

```bash
cd backroom
python -m venv .venv
.venv/bin/pip install -e .
.venv/bin/backroom demo
.venv/bin/backroom serve
```

Open http://127.0.0.1:8471

Try:

- `hex bolt`
- `lag skrew`
- `hex bolts under $1`
- `what should i reorder`
- `how much is the garden hose`
- `start cycle count`

Point it at a real shop folder with `backroom serve --dir /path/to/the/dbf/folder`.

## Several counters

`backroom` with no subcommand asks once how this computer is used: this PC only, the server, or a client. The answer is saved and reused.

The server PC reads the `.DBF` and shares a SQLite file, `.backroom/shop.sqlite`. Clients open the same browse at `http://127.0.0.1:8471` and talk to that server. No separate database program is installed. `backroom serve` still runs this computer alone and skips the question. `backroom setup` asks again.

A PC that runs FoxPro, Clipper, or dBase and cannot run Python 3 uses `legacy/BACKROOM.EXE` from the DOS prompt. That covers DOS, Windows 3.1, and Windows 95/98/ME. See `legacy/BUILD.TXT`.

If the inventory file is not obvious, add `backroom.json` next to the DBFs:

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

## What the command line understands

The default model is a local embedding (`ngram-hash-384`): words, bigrams, character trigrams, and a small hardware lexicon, stored as unit vectors. Similarity is a dot product. A spelling score then re-ranks the nearest rows. No model is downloaded.

Set `BACKROOM_OLLAMA_MODEL` to an Ollama embedding model name (for example `nomic-embed-text`) if a local Ollama server is running. If it does not answer, Backroom stays on the built-in model.

Sentences it routes:

- a description or stock number searches
- `under $2`, `over $10`, and `between 1 and 4` filter price
- `running low`, `what should I reorder`, and similar lines open the low-stock list
- `how much is ...` is a price check
- `start cycle count`, `start price check`, and `start receiving note` run a flow
- `show journal` opens the count log
- `help` lists this

F3, F4, F5, F6, and F8 are the same commands. Esc clears. Page Up and Page Down move through the list. While a flow is asking for a stock number, Enter on a highlighted row uses that row.

## Programmable flows

Built-in flows live in `src/backroom/templates/flows/`. A shop can add `flows/*.flow` beside the DBFs. A shop file with the same id replaces the built-in one. A broken flow is reported and skipped.

```
flow cycle_count "Cycle count"
  say "The shop file will not be changed."
  ask sku "Scan or type a stock number"
  find sku
  show
  ask counted "Quantity you counted" numeric
  save count
  say "Count saved in the Backroom log."
```

Steps are `say`, `ask`, `find`, `show`, and `save`. `ask` accepts the flag `numeric`. `find` stops on several matches and waits for a number.

`save` writes the sidecar log at `.backroom/journal.sqlite` inside the shop folder (or under your home directory if that folder is not writable). That is the only database Backroom creates. The `.DBF` bytes stay as they were, including quantities. A count in the log is a note until someone keys it into FoxPro.

## Limits in this pre-release

- Memo text (`.DBT` / `.FPT`) is not shown.
- Deleted rows are hidden. A file that ends early still opens, with a warning, using the intact rows.
- One operator at a time. The counter binds to `127.0.0.1`.
- Column detection knows the usual stock, description, quantity, price, bin, and vendor names. Anything else goes in `backroom.json`.
- The hash embedding model is lexical. It knows the hardware synonyms in `lexicon.py`. It will miss a paraphrase that shares no words with the stock line or the command examples. The Ollama hook is there for that.

## Tests

```bash
.venv/bin/pytest
```

The scale test builds a 50,000-row DBF, indexes it, and checks that a misspelled lag screw is still in the top five.
