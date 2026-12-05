# Mistfall Auction Lister

A free, open-source auction house helper for **Mistfall Hunter** on Windows. It works through the items in your
warehouse and lists them on the auction house a little under the price the game suggests. Listings that don't sell
come back down and go up again for less, and it keeps your list full while you play.

**Website:** https://tchuynh.github.io/mistfall-auction-lister/ · **Download:** [Releases](https://github.com/tchuynh/mistfall-auction-lister/releases/latest)

![the lister window](docs/window-1x.png)

## Features

- **Lists your warehouse for you.** It opens each item's List for Sale dialog, reads the game's suggested price, lowers
  it by the percent you choose (5 by default), types it and presses List for Sale. It goes through every warehouse chest
  and the Gem Warehouse.
- **Keeps the list full.** When something sells, the freed slot is filled from the warehouse. A listing that hasn't sold
  in 15 minutes is taken down and put back up for less.
- **Leaves your own listings alone.** Only listings the lister made itself are taken down. Anything you listed by hand
  stays up.
- **Keeps what you want to keep.** There are boxes for legendary (gold) items, holy (red) items, favorites (bookmarked),
  keys, elixirs, and gear your character can wear, by colour. A dropdown lists all 39 affixes as boxes: tick the
  ones to keep (12 are ticked to start). A gem is kept only when every affix on it is ticked.
- **Clears out junk.** Gray items, and items with the Deft or Wealth affix, have their gems taken out and are sold to
  the shop instead of listed.
- **Removes gems.** One button takes the gems out of every item in the warehouse.
- **Sales and log tabs.** You can watch each listing and sale as it happens. A thin status strip on the game shows what
  it is doing.

## What it keeps by default

| Item | Default | Box in the window |
|---|---|---|
| Legendary items (gold background) | kept | Sell legendary items (gold) |
| Holy items (red background) | kept | Sell holy items (red) |
| Favorites (bookmark in the top right of the icon) | kept | Sell favorite items (bookmarked) |
| Gold and purple gear your character can wear | kept | Sell gear your character can wear: Gold, Purple |
| Blue, green and gray gear your character can wear | listed | Sell gear your character can wear: Blue, Green and gray |
| Gear your character can't wear (red X) | listed | always |
| Gear your character can wear with a ticked affix | kept | Don't sell gems with these affixes (dropdown) |
| Gems whose every affix is ticked | kept | Don't sell gems with these affixes (dropdown) |
| Elixirs | kept | Sell elixirs |
| Soothing elixirs | kept | Sell soothing elixirs |
| Keys | listed | Sell keys |
| Locked items (chain mark) | kept | always |
| Rings, necklaces, amulets and pendants | listed, whatever their colour | (legendary, holy and ticked-affix ones are still kept) |

The **Don't sell these items** dropdown keeps jars, traps, throwing daggers, nectars, berries, Eye of True Sight and
tactical items, all ticked to start. Untick one to list it like any other item.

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
it did), and a few small state files. When something on screen isn't what it expects, it saves a screenshot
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
