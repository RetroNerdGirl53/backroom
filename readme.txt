BACKROOM 0.9.1
Read-only counter for a FoxPro, Clipper, or dBase shop inventory
================================================================

Backroom sits beside the inventory program a shop already runs on one PC.
It reads the .DBF files in that folder. It does not change them. Quantities,
prices, and deleted flags stay exactly as FoxPro, Clipper, or dBase left them.

The screen is a browse window: a stock list, the record you are on, a side
panel for the selected item, a command line, and function keys. You can type
a stock number, a misspelled description, or a plain sentence. Cycle counts
and receiving notes are saved in a separate log, not in the shop file.


1. WHAT YOU NEED
----------------

- Python 3.11 or newer
- A folder of .DBF files, or the built-in sample shop
- A web browser on the same computer

On one computer, Backroom listens on 127.0.0.1 only. A shop that wants
several counters runs one PC as the server and the others as clients.
Section 18 explains that. One person at a time on each screen. Do not run
two counters against the same folder on one PC.


2. INSTALL
----------

From the backroom directory:

    python3 -m venv .venv
    .venv/bin/pip install -e .
    .venv/bin/backroom --version

On Windows, after the venv is created, the command is:

    .venv\Scripts\backroom --version

If you would rather not install it:

    PYTHONPATH=src python3 -m backroom --version


3. START THE SAMPLE SHOP
------------------------

    backroom demo
    backroom serve

demo writes ./demo-shop:

    HARDWARE.DBF     the inventory (40 hardware items)
    CUSTOMER.DBF     customers, ignored as the stock file
    VENDOR.DBF       vendors, ignored as the stock file
    backroom.json    shop name and low-stock line

serve opens the counter. If demo-shop does not exist yet, serve creates it.

    Backroom 0.9.1  http://127.0.0.1:8471  (ngram-hash-384)

Open that address in a browser. Leave the terminal running. Ctrl+C stops
the counter. Stopping it does not touch the .DBF files.

Try these on the command line:

    hex bolt
    lag skrew
    hex bolts under $1
    what should i reorder
    how much is the garden hose
    start cycle count
    show journal
    help

demo writes the sample files again if you run it a second time. It will not
overwrite backroom.json or a flows folder you already edited. It does replace
HARDWARE.DBF, CUSTOMER.DBF, and VENDOR.DBF.


4. OPEN A REAL SHOP FOLDER
--------------------------

Copy nothing. Point Backroom at the folder that already holds the .DBF files.

    backroom inspect --dir D:\SHOP\DATA
    backroom serve --dir D:\SHOP\DATA

inspect prints which file was chosen, the columns it mapped, how many rows
are live, how many deleted rows were skipped, the low-stock count, and any
warnings. Read that before you trust the screen.

If several .DBF files sit in the folder, Backroom scores them. A file with a
stock number, a description, a quantity, and a price wins. Customer and
vendor files, which usually have only a name, are left alone.

If it picks the wrong file, or your column names are not in the lists in
section 11, add backroom.json in that same folder. See section 10.

Other serve options:

    backroom serve --dir D:\SHOP\DATA --port 8471
    backroom serve --dir D:\SHOP\DATA --host 127.0.0.1

--dir defaults to ./demo-shop. --host defaults to 127.0.0.1. --port defaults
to 8471.


5. THE SCREEN
-------------

Top line
    Shop name on the left. File name, row count, embedding model, and the
    number of items at or under the low-stock line on the right.

Cyan line
    What Backroom thinks you asked. Example:
    search . "lag skrew" . 4 matches
    low stock . 14 matches
    under $1.00

Browse window
    SKU, description, bin, on hand, price, and match.
    The highlighted row is white text on a blue bar in reverse: blue text
    on white.
    On hand is green when it is above the low-stock line, yellow when it is
    at or under that line and still above zero, and red when it is zero.
    Match is blank while you are just paging the whole file. After a search
    it is a score from 0 to 100. Weak matches under 35 are dropped when a
    stronger match exists, so a typo does not fill the window with the
    whole catalog.
    The title bar says INVENTORY BROWSE, or COUNT LOG when you are looking
    at saved counts. The right side of that bar says which rows are on
    screen, such as Showing 1-4 of 4. Forty rows fit on a page.

Item panel
    Every mapped field for the highlighted row, then any extra columns from
    the .DBF that Backroom did not map. After a search it also shows the
    embedding score, the spelling score, and why the row matched.

Yellow flow bar
    Visible only while a flow is running. It names the flow, the step, and
    the question it is waiting for.

Function keys
    F1 through F8. They are buttons as well as keys. See section 7.

Black command line
    Type here. Enter runs the line. While you are not in a flow, the list
    updates as you type.

Footer
    "Read-only. The shop DBF is not modified." Warnings, such as a truncated
    file or a broken flow, are appended here.


6. KEYS
-------

    Enter         Run the command line.
    Esc           Cancel a flow and return to the full browse.
    Arrow Up      Move the highlight up.
    Arrow Down    Move the highlight down.
    Page Up       Previous page of 40. Ignored while a flow is running.
    Page Down     Next page of 40. Ignored while a flow is running.
    F1            Help.
    F3            Low stock.
    F4            Start cycle count.
    F5            Start price check.
    F6            Start receiving note.
    F8            Open the count log.

While a flow is asking you to pick from several rows, Enter on an empty
command line, or a double-click, sends the number of the highlighted row.
It does not send the stock number as if it were a quantity. Page Up and
Page Down do nothing during a flow, so they cannot be saved as a count.

Click a row to highlight it and fill the item panel. The arrow keys do the
same thing.


7. COMMANDS
-----------

Empty line
    Show the whole inventory, sorted by stock number, 40 at a time.

A stock number
    Exact match, ignoring case. BOLT and bolt are the same. If two live
    rows share that stock number, Backroom shows both instead of guessing.

    open HB-1420-1
    show HB-1420-1
    detail HB-1420-1

A description, including a misspelling
    lag skrew
    hex bolt
    garden hose

    Spelling and the embedding model both vote. fastener finds bolts and
    screws because those words are linked in the hardware lexicon. A match
    under 35 is hidden when any stronger row exists.

Prices
    under, below, less than, and cheaper than exclude the number you typed.
    under $1 does not include an item that costs exactly $1.00.

    at most, no more than, and "$5 or less" include the number.
    over, above, and more than exclude the number.
    at least includes the number.
    between $1 and $4 includes both ends.

    Amounts can be $1, $1.25, $.50, or $1,000.

    hex bolts under $1
    paint under $1,000
    washers at most $5
    wire over $10
    between $1 and $4

Low stock
    The whole line, or a sentence that clearly means reorder:

    running low
    low stock
    what should i reorder
    which stock needs a reorder soon
    almost out of stock
    what are we short on

    "journal bearing" is a search. The word journal alone does not open
    the log. "cycle count sheet" is a search. A flow starts only when you
    ask for it, as below.

Price check as a sentence
    how much is the garden hose
    how much does the lock cost
    price of the hose nozzle

    This is a search that prefers the price reading. It is not the same as
    the price-check flow, which asks a question and waits.

Open the log
    show journal
    show the journal
    count log
    what did we count
    counts we saved

Help
    help
    ?
    what can i say

Cancel
    cancel
    quit
    esc
    escape

    Any of those words first on the line also cancels. "cancel cycle count"
    leaves the flow. "start of pallet is wet" does not, because that is a
    note, not a command.

Start a flow
    The line must be the flow name, or start / begin / open plus the name.

    start cycle count
    begin the cycle count
    start price check
    open receiving note
    cycle count

    "where is the cycle count sheet" does not start a flow.


8. FLOWS
--------

A flow is a short script the counter walks one step at a time. Three come
with the program:

    cycle_count     F4. Ask for a stock number, confirm the item, ask for
                    a quantity, save a count.
    price_check     F5. Ask what the customer wants, show the price.
    receive_note    F6. Ask for the stock number and a note. The shop
                    quantity is not changed.

Built-in copies live in:

    src/backroom/templates/flows/*.flow

To change a flow for one shop, create a flows directory next to the .DBF
files and put a .flow file in it. A shop file with the same id replaces
the built-in one. A file that will not parse is skipped, and the reason is
shown in the footer. The rest of the counter still opens.

A flow file looks like this:

    flow cycle_count "Cycle count"
      say "Count the shelf. The shop file will not be changed."
      ask sku "Scan or type a stock number"
      find sku
      show
      ask counted "Quantity you counted" numeric
      save count
      say "Count saved in the Backroom log."

Rules:

    The first line is:  flow <id> "<title>"
    The id is letters, digits, and underscores. It cannot start with a digit.
    One flow per file.
    Blank lines and lines that start with # are comments.
    Strings use double quotes. A quote inside a string is not supported.

Steps:

    say "<message>"
        Show the message and go on.

    ask <slot> "<prompt>"
    ask <slot> "<prompt>" numeric
        Wait for a line. Store it under that slot name.
        numeric rejects anything that is not a finite number.
        nan and inf are rejected. The question is asked again.

    find <slot>
        Search using whatever was stored in that slot.
        One exact stock number selects that row.
        Two rows with the same stock number ask you to pick.
        Several close descriptions ask you to pick.
        Nothing similar goes back to the question.
        At the pick list, type the number next to the row (1, 2, 3...)
        or type the stock number itself. Any other text is a new search.

    show
        Show the selected item: stock number, description, on hand, price.

    save <name>
        Write one log row. <name> is a word such as count or receive.
        The stock number is included when an item is selected.
        Every answer collected so far is stored with it.
        The .DBF is not written.

When the last step finishes, the flow bar closes and the message stays on
the cyan line. The item you just counted stays in the side panel. On hand
there is still the shop's number, not the number you typed.

To run a shop flow from the command line, use its title:

    start "title you wrote"


9. THE COUNT LOG
----------------

save writes SQLite, not dBase.

First choice, if the shop folder can be written:

    <shop folder>/.backroom/journal.sqlite

If that folder is read-only, the log goes under your home directory:

    ~/.local/share/backroom/<12 character id>/journal.sqlite

The id is derived from the shop folder path. Two shops do not share a log.

Each row is a time (UTC), a kind (count, receive, or whatever save used),
a stock number, and the answers from that pass. F8 or "show journal" lists
the newest 40. This is a note for whoever keys the count into FoxPro later.
Backroom will not post it for you.

The sample shop's log is in demo-shop/.backroom/ and can be deleted. That
does not affect HARDWARE.DBF.


10. backroom.json
-----------------

Optional. Put it in the same folder as the .DBF files.

    {
      "shop_name": "Main Street Hardware",
      "inventory_file": "STOCK.DBF",
      "encoding": "cp1252",
      "low_stock_at": 5,
      "columns": {
        "sku": "PARTNO",
        "desc": "DESC",
        "qty": "ONHAND",
        "price": "PRICE",
        "cost": "COST",
        "bin": "BIN",
        "vendor": "VENDOR"
      }
    }

shop_name
    Shown on the top line. Default: Shop inventory.

inventory_file
    Use this file and do not score the others. The name is relative to the
    shop folder.

encoding
    How character fields are decoded. cp1252 is the default. Many DOS shops
    need cp437. A name Python does not know, such as "banana", stops the
    counter with a clear error instead of a traceback.

low_stock_at
    On-hand at or under this number is low stock. Default: 5. Items with a
    blank quantity are not low and are not "in stock" either.

columns
    Map a role to a real field name. Omit a role, or set it to null or "",
    and Backroom detects that role itself. A name that is not in the file
    is an error and the counter will not open.

Detected names, upper case, at most 10 characters as dBase stored them:

    stock number   SKU ITEM ITEMNO ITEM_NO PART PARTNO PART_NO STOCK
                   STOCKNO STOCK_NO CODE PRODUCT ITEMNUM
    description    DESC DESCR DESCRIPT DESCRIPTION NAME ITEMNAME TITLE
    quantity       QTY ONHAND ON_HAND QOH QUANTITY STOCKQTY QTYOH UNITS
    price          PRICE RETAIL UNITPRICE SELL LIST SELLPRICE
    cost           COST UNITCOST AVGCOST
    bin            BIN LOCATION LOC AISLE SHELF
    vendor         VENDOR SUPPLIER VENDNO VEND

A description column and a stock-number column are required. Quantity and
price are optional. Without a quantity column, low stock says so and
returns nothing useful.

Numeric fields with 0 decimal places are read as whole numbers, so a stock
number stored as N comes back as 1001, not 1001.0. FoxPro binary types are
read too: I (4-byte integer), B (8-byte double), and Y (currency, divided
by 10,000). Dates are YYYYMMDD. Logical fields are T/Y or F/N. Memo fields
(type M) are not expanded. You will see the pointer, not the memo text.


11. HOW SEARCH DECIDES
----------------------

Two scores are combined.

Embedding
    The default model is named ngram-hash-384. Each string becomes a unit
    vector from its words, neighboring word pairs, and character trigrams.
    A small hardware lexicon folds synonyms together before that, so
    fastener is near bolt and screw, hose is near tubing, and paint is near
    primer. Similarity is a dot product. Nothing is downloaded. The model
    is lexical: a paraphrase that shares no words with the stock line or
    with the command examples will miss.

    To use a neural model on the same PC, install Ollama, pull an embedding
    model, and start Backroom with:

        BACKROOM_OLLAMA_MODEL=nomic-embed-text backroom serve --dir D:\SHOP\DATA

    If Ollama does not answer, Backroom stays on ngram-hash-384. The model
    name is on the top line of the screen.

Spelling
    After the embedding model nominates candidates, a spelling score
    re-ranks them. An exact stock number always wins and is not mixed with
    lookalikes. A stock-number prefix (HB, LAG) is included even when the
    embedding list would have dropped it.

The status line shows both numbers for the highlighted row after a search:
match, embed, and spelling.


12. WHAT BACKROOM WILL NOT DO
-----------------------------

- It will not write, pack, reindex, or delete a .DBF.
- It will not change on-hand, price, or cost.
- It will not read memo text from .DBT or .FPT files.
- It will not show rows marked deleted. They are counted in inspect and
  in the footer warning, and they stay deleted in the shop file.
- It will not repair a file that was cut off. It reads the intact records,
  sets truncated, and warns you.
- It will not serve the public internet. One computer listens on localhost.
  The server role listens for other counters on the shop network. Do not
  forward that port to the internet.
- It will not run two operators in one session. A second browser shares
  the same flow. Do not count on two screens at once.
- It will not post a cycle count back into FoxPro. The log is a note.


13. COMMAND LINE REFERENCE
--------------------------

    backroom --version
        Print 0.9.1.

    backroom demo [--dir DIRECTORY]
        Write the sample hardware shop. Default directory: ./demo-shop.

    backroom
    backroom start
        Start this computer the way it was set up. The first time, ask
        whether it is the only counter, the server, or a client. See
        section 18.

    backroom setup
        Ask that question again and save the new answer.

    backroom serve [--dir DIRECTORY] [--host ADDRESS] [--port PORT]
        Open the counter on this computer only. Creates the sample shop
        if DIRECTORY is missing. Skips the question in section 18.

    backroom inspect --dir DIRECTORY
        Print shop name, chosen file, columns, row counts, model, flows,
        and warnings as JSON. Does not stay running.

    backroom scale [--rows N]
        Build a temporary inventory of N rows (default 50,000), index it,
        and print how long search took. This does not use your shop data.
        It checks that a misspelled "lag skrew zinc" still ranks a planted
        lag screw in the top five.


14. FILES
---------

    src/backroom/                 the program
    src/backroom/templates/flows/ built-in flows
    src/backroom/static/          the browse screen
    src/backroom/lexicon.py       hardware synonyms used by the embedder
    tests/                        logic, HTTP, and the 50,000-row scale test
    demo-shop/                    created by backroom demo, safe to delete
    readme.txt                    this manual

Shop folder, after you have used a flow or a count:

    *.DBF                 untouched
    *.DBT or *.FPT        untouched, and not read
    backroom.json         optional, only if you wrote it
    flows/*.flow          optional shop flows
    .backroom/journal.sqlite
                          the count log, when this computer runs alone
    .backroom/shop.sqlite the shared SQLite database on the server PC:
                          the stock list copied from the DBF, and the
                          count log
    machine.json          this computer's choice (only counter, server,
                          or client). Linux: ~/.config/backroom/machine.json
                          Windows: %USERPROFILE%\.config\backroom\machine.json


15. TROUBLESHOOTING
-------------------

"None of the DBF files look like an inventory."
    The folder has files, but none scored as stock. Run inspect. Then set
    inventory_file and columns in backroom.json.

"Column sku=PARTNO is not in the inventory file."
    The name in backroom.json does not match the field. Field names are
    upper case and at most 10 characters. inspect lists the real names.

"Encoding 'cp437' is not available" or a similar encoding error.
    Use an encoding Python knows: cp1252, cp437, latin-1. Put it in
    backroom.json.

The descriptions look like garbage.
    The file is probably CP437 and Backroom is reading CP1252, or the
    reverse. Set "encoding" and restart serve.

A row you know is in FoxPro is missing.
    It may be deleted (an asterisk in the record). Deleted rows are hidden
    on purpose. inspect reports the deleted count.

The quantity you counted did not change the shop.
    That is the design. Open the count log with F8 and enter the number
    in FoxPro yourself.

"Enter a number." will not go away.
    The quantity step is numeric. Type a plain number such as 4 or 4.5.
    Words, blanks, nan, and inf stay on that step.

A flow you wrote does not appear.
    The file must end in .flow and live in <shop>/flows/. The first line
    must be the flow header. The footer quotes the line that failed.

The browser says it cannot connect.
    The program must still be running in the terminal. Use the address it
    printed. Another program may already hold 8471.

"Cannot reach the shop server."
    This computer is a client and the server PC is not answering. On the
    server PC, run backroom and leave that window open. Check the address
    saved by setup. Both computers need to be on the same shop network.

Search feels wrong on a paraphrase.
    The built-in model needs shared words or a lexicon entry. Add the
    words to a group in lexicon.py, or set BACKROOM_OLLAMA_MODEL.


16. TESTS
---------

From the backroom directory, with the venv activated or pytest installed:

    .venv/bin/pytest

That includes the scale test: a 50,000-row DBF is written, indexed, and
searched. To skip it:

    .venv/bin/pytest -m "not scale"

To run only the timing check and print the numbers:

    backroom scale --rows 50000


17. VERSION
-----------

0.9.1 is a pre-release. The shop file is read-only, the command line and
the three built-in flows work, and the screen has been exercised against
the sample hardware shop: browse, a misspelled search, low stock, a cycle
count, and the count log. One computer still runs alone. A shop can also
name one PC the server and open client counters on the others.


19. DOS AND EARLY WINDOWS
-------------------------

FoxPro, Clipper, and dBase still run on machines that cannot install
Python 3. The counter for those machines is legacy/BACKROOM.EXE.

Copy BACKROOM.EXE and CWSDPMI.EXE into the shop folder and, from the
DOS prompt, run BACKROOM. That covers:

    MS-DOS 5 or later on a 386 or newer
    Windows 3.1, from its DOS prompt
    Windows 95, 98, and ME, from the DOS prompt
    Windows NT, 2000, and 32-bit XP, from the DOS prompt

Plain DOS needs CWSDPMI.EXE in that same folder. Windows 3.1 in enhanced
mode, and Windows 95/98/ME, already provide that service in a DOS session.

The browse is text. Search, low stock, prices, and count LAG-14-2 4 work.
Counts go to BACKROOM.LOG. The .DBF is not modified. Settings can live in
the same backroom.json the Python counter uses, or in an 8.3 file named
BACKROOM.CFG. The build notes are legacy/BUILD.TXT.

The Python counter remains the one with the browser screen, flows, and
the server that other new PCs connect to.


18. ONE SHOP, SEVERAL COUNTERS
------------------------------

This is optional. A shop with one counter skips it and runs:

    backroom serve

The first time you run backroom with no extra words, it asks which job
this computer has:

    1  This computer only
    2  Server
    3  Client

The answer is saved in machine.json. The next start reads that file and
starts the same way. Run backroom setup to answer again.

This computer only
    Same counter as backroom serve. It reads the .DBF on this PC. The
    count log is .backroom/journal.sqlite in the shop folder. Other
    computers are not connected.

Server
    This PC has the shop folder. On startup Backroom reads the .DBF and
    copies the stock list into .backroom/shop.sqlite. The count log lives
    in that same file. The .DBF is still not written. SQLite is a file
    Backroom already uses. There is no PostgreSQL install and no database
    password.

    Leave the window open. It prints two addresses. On this PC, open the
    localhost one. On the other counters, type the shop-network address
    when setup asks for the server. Example: 192.168.1.20

    Restart the server after FoxPro changes the .DBF. The copy refreshes
    when the server starts. Counts already in the log stay.

Client
    This PC does not need the .DBF files. Setup asks for the server
    address. After that, run backroom and open http://127.0.0.1:8471
    The screen is the same browse. Searches and counts go to the server
    PC and land in shop.sqlite there.

    If the server window is closed, the client says it cannot reach the
    shop server.
