# Mistfall Auction Lister

A free, open-source auction house helper for **Mistfall Hunter** on Windows. It works through the items in your
warehouse and lists them on the auction house a little under the cheapest copy already for sale, and it keeps your list
full while you play.

**Website:** https://tchuynh.github.io/mistfall-auction-lister/ · **Download:** [Releases](https://github.com/tchuynh/mistfall-auction-lister/releases/latest)

![the lister window](docs/window-1x.png)

## Features

- **Lists your warehouse for you.** It opens each item's List for Sale dialog, reads the cheapest copy for sale (the
  top of the Market Trend list, which holds only copies with the same affixes), lowers it by the percent you choose
  (5 by default), types it and presses List for Sale. An item nobody else is selling is not listed: it stays in the
  warehouse and is looked at again every 2 hours. When the cheapest copy is one of its own listings it matches that
  price rather than undercut itself. The game's Reference Price is used only when the market's price does not read. It goes through every warehouse chest
  and the Gem Warehouse.
- **Keeps the list full.** When something sells, the freed slot is filled from the warehouse. A listing that hasn't sold
  in 15 minutes and is no longer the cheapest is taken down and put back up under the current lowest by your percent.
  One that is still the cheapest stays up, and every 2 hours it comes down to look at the market again; it never
  undercuts its own old price.
- **Leaves your own listings alone.** Only listings the lister made itself are repriced. Anything you listed by hand
  stays up until it times out.
- **Clears timed-out listings.** A listing that reads "Transaction timed out" can't sell any more and only holds a
  slot, so it is taken down, whoever listed it. One of the lister's own goes back up at the current market price; one of
  yours goes back to the warehouse, where it is treated like any other item.
- **Keeps what you want to keep.** Three dropdowns of boxes hold the long lists. **Sell these items** has holy (red),
  legendary (gold), epic (purple), excellent (blue) and favorite (bookmarked) items. **Don't sell gems with these
  affixes** lists all 39 gem affixes: tick the ones to keep (12 are ticked to start), and a gem is kept only when every
  affix on it is ticked (read off the item's popup, or off the gem's name when the popup doesn't show it). **Don't sell these items** holds keys, elixirs, soothing elixirs and the items it never lists.
  Boxes below them choose which colours of gear your character can wear are sold, jewelry included.
- **Clears out junk.** Gray items, green (rare) items, and items with the Deft or Wealth affix, have their gems taken
  out and are sold to the shop instead of listed. A gray or green item the lister listed earlier is taken down and sold
  to the shop too. A big item that hides its cell's colour is still told apart by the strip above it, or by its
  popup reading Normal. The **Sell gray and green to shop** button goes through every warehouse page and sells all the gray and
  green items at once, without hovering anything else. Gems are gray too, but never go to the shop for it: a gem goes
  by the gem affix box (kept, or listed).
- **Wastes no time on what it keeps.** Locked items (the chain mark) are passed over from the page picture alone. An
  item it kept, or one the game won't open a sale dialog for, is remembered by its picture, even over a restart, so it
  isn't looked at again until it changes or you change a box.
- **Removes gems.** One button takes the gems out of every item in the warehouse.
- **Sales and log tabs.** You can watch each listing and sale as it happens. A thin status strip on the game shows what
  it is doing.

## What it keeps by default

| Item | Default | Box in the window |
|---|---|---|
| Holy items (red background) | kept | Sell these items: Holy items (red) |
| Legendary items (gold background) | kept | Sell these items: Legendary items (gold) |
| Epic items (purple background) | listed | Sell these items: Epic items (purple) |
| Excellent items (blue background) | listed | Sell these items: Excellent items (blue) |
| Favorites (bookmark in the top right of the icon) | kept | Sell these items: Favorite items (bookmarked) |
| Gold and purple gear your character can wear, jewelry included | kept | Sell gear your character can wear: Gold, Purple |
| Blue gear your character can wear | listed | Sell gear your character can wear: Blue |
| Green and gray gear your character can wear | sold to the shop | Sell gear your character can wear: Green and gray |
| Gear your character can't wear (red X) | listed | always |
| Gear your character can wear with a ticked affix | kept | Don't sell gems with these affixes (dropdown) |
| Gems whose every affix is ticked | kept | Don't sell gems with these affixes (dropdown) |
| Other gems, gray ones included | listed | Don't sell gems with these affixes (dropdown) |
| Elixirs | kept | Don't sell these items: Elixirs |
| Soothing elixirs | kept | Don't sell these items: Soothing elixirs |
| Keys | listed | Don't sell these items: Keys |
| Green (rare) items | sold to the shop | always; keys, elixirs and gems go by their own rules |
| Gray items, and items with the Deft or Wealth affix | sold to the shop | always; gems are never sold for being gray |
| Locked items (chain mark) | kept | always |
| Rings, necklaces, amulets and pendants | by their colour, as gear | Sell gear your character can wear (gold and purple kept to start) |

The **Don't sell these items** dropdown also keeps jars, traps, throwing daggers, nectars, berries, Eye of True Sight
and tactical items, all ticked to start. A ticked box keeps the item; untick it to list it like any other item. With
**Epic items** or **Excellent items** ticked in *Sell these items*, purple and blue gear your character can wear still
goes by the colour boxes under *Sell gear your character can wear*. A gold item is listed only when both its boxes
are ticked: *Legendary items* and the *Gold* gear box.

## Is it safe?

Read this before you use it. **This program sends mouse and keyboard input to the game.** That is automation, and
many online games forbid it. Mistfall Hunter's makers have banned cheaters for good, and they haven't said whether a
tool like this counts. **Your account is at risk if you use it.** Read the game's rules first and use it at your own
risk.

What it does and doesn't do:

- It only looks at the screen (screenshots of the game window) and clicks and types like a person would.
- It **never** reads or changes the game's memory or files, and never injects code.
- Nothing is sent anywhere. Everything stays on your PC, and it needs no internet connection.
- The source code is all in [auction_lister.py](auction_lister.py), so you can read exactly what it does.

## Requirements

- Windows 10 or 11.
- Mistfall Hunter in **English**, in **borderless windowed** or windowed mode.
- Built and tested at **2560x1440**. Other 16:9 resolutions are scaled to that size and should work, but they haven't
  been tested. Ultrawide screens aren't supported.
- Hands off the mouse while it works. It waits for 5 quiet seconds before it takes the front, and you can stop it any
  time with **F12**.

## Install

1. Download `Mistfall-Auction-Lister.zip` from the [latest release](https://github.com/tchuynh/mistfall-auction-lister/releases/latest).
2. Extract it to a folder you own, for example `Documents\Mistfall-Auction-Lister`. Not Program Files: it saves its
   settings and logs next to the program.
3. Run `Mistfall-Auction-Lister.exe`. Windows may warn about an unknown publisher: click *More info*, then *Run anyway*.

## Use

1. In the game, open the auction house and its **Sell** tab.
2. Tick what to sell in the window, set the percent, and press **Start**.
3. The first Start asks Windows for administrator rights once (click **Yes**). The game runs as administrator, and
   Windows drops clicks sent to it by a program that isn't. After that it starts without asking.
4. Press **F12**, or **Stop** in the window, to stop. Right-click its icon by the clock for *Stop current job* and *Quit lister*.

Gold from sales waits in the auction house for you to claim. The lister doesn't claim it.

## Files it writes

All next to the exe: `lister_settings.json` (your boxes), `sales_log.csv` (every listing and sale), `live_run.log` (what
it did), `lister_skipped.json` (the warehouse cells it passed over, so a restart doesn't look at them again; delete it
to have everything looked at afresh), and a few small state files. When something on screen isn't what it expects, it saves a screenshot
(`no_dialog.jpg`, `not_listed.jpg` and so on) so you can see why.

## Build from source

```
python -m venv .venv
.venv\Scripts\python -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python auction_lister.py                  # run it from source
powershell -ExecutionPolicy Bypass -File build.ps1      # build dist\Mistfall-Auction-Lister.zip
```

Test mode reads a screenshot, prints what it would do and sends nothing:
`python auction_lister.py --image screenshot.png`

## Disclaimer

Not affiliated with or endorsed by the makers of Mistfall Hunter. Mistfall Hunter is a trademark of its owners. The
**only** official downloads are this repository's releases.

## License

Free to use, change and share. See [LICENSE](LICENSE).
