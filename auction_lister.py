"""Mistfall Auction Lister: lists the items in your warehouse on the Mistfall Hunter auction house.

For each item it may sell, it opens the List for Sale dialog, reads the price the game suggests, lowers it by the percent
you set (5 by default), types that price and presses List for Sale. Listings that have not sold after 15 minutes come
off and go up again for less, and it keeps the list full while you play. It works only from what is on screen and sends
ordinary mouse and keyboard input; it never reads or changes the game's memory or files. Automating the game may be
against its rules, so read them first and use it at your own risk.

    Mistfall-Auction-Lister.exe                    open the window (the packaged release)
    python auction_lister.py                       the same, from source
    python auction_lister.py --image shot.png      test only: read a screenshot, print what it would do, send nothing

Open the auction house Sell tab first. Press F12 at any time to stop. It also stops if the game is not the front window,
if the list is full, or if anything on screen is not what it expects.

The game runs as administrator, and Windows silently drops mouse and keyboard input sent to it from a program that is
not. So the first Start sets up a Windows scheduled task that runs the lister as administrator (click Yes on the prompt
once); after that it starts without asking.
"""
import argparse
import ctypes
import difflib
import json
import math
import os
import re
import subprocess
import sys
import threading
import time

import cv2
import mss
import numpy as np

REF_W, REF_H = 2560, 1440                      # every coordinate below is for a 2560x1440 game window
CUT = 0.05                                     # default: lower the price the game suggests by this much (the user,
# 2026-12-01: "set default percent to 5% below recommended"; 10 percent before)
stop_flag = False                              # set by the window's Stop button
FROZEN = getattr(sys, "frozen", False)         # running as the packaged exe (PyInstaller)
HERE = os.path.dirname(sys.executable) if FROZEN else os.path.dirname(os.path.abspath(__file__))  # settings, logs, sales
BUNDLE = getattr(sys, "_MEIPASS", HERE)         # what the package carries: the pictures and the text reader's models
ASSETS = os.path.join(BUNDLE, "assets")         # the pictures it matches against the screen
if FROZEN and sys.stdout is None:              # a windowed exe has no console: keep what it prints
    sys.stdout = sys.stderr = open(os.path.join(HERE, "console.log"), "a", encoding="utf-8", buffering=1)
LOG = os.path.join(HERE, "auction_lister.log")
STOP_KEY = 0x7B                                # F12 (user request, 2026-10-22; was F11)
# centres of the warehouse cells. Moved 30 px left and 7 down on 2026-11-12 (measured from no_dialog.jpg by where the lock
# marks sit): with the old centres the lock check missed and locked items were clicked ("the list dialog did not open")
GRID_X = [round(1351 * 1.28 + 73.1 * 1.28 * i) - 30 for i in range(8)]
GRID_Y = [round(302 * 1.28 + 100 * 1.28 * i) + 7 for i in range(8)]
SELLABLE_P95 = 60                              # a cell with bright pixels holds a tradable item (greyed or empty cells do not)
LOCK_ICON = os.path.join(ASSETS, "lock_icon.png")    # the chain-link mark in the bottom left of an item that cannot be traded
AVERAGE_LABEL = os.path.join(ASSETS, "average_label.png")   # "Average Transaction Price" as an item's hover popup draws it
AVERAGE_MATCH = 0.8
VALUE_ROW = 30                                 # the popup's Value row (what the vendor pays) sits this far below the average
LOCK_MATCH = 0.75                              # locked cells score 0.93 to 1.00 against it, the others 0.60 at most
PARK = (1280, 1395)                            # empty strip at the bottom: the mouse rests here so no tooltip hides the screen
JOB = os.path.join(HERE, "lister_job.json")    # --serve picks jobs up from here
STOP_FILE = os.path.join(HERE, "lister_stop")  # and stops the running job when this appears
SERVER_PID = os.path.join(HERE, "lister_server.pid")
TASK_NAME = "Mistfall Auction Lister"                   # scheduled task that starts --serve as administrator without a prompt
TITLE_BOX = (1050, 200, 1500, 290)             # "List for Sale" heading of the dialog
REFUSED_BOX = (800, 355, 1760, 410)            # where the game says for a moment why it will not list an item
PRICE_BOX = (1470, 785, 1950, 840)             # unit price field of the dialog (the game fills in its own guess)
MARKET_BOX = (1385, 565, 2030, 603)            # "Market Lowest Price" box: the cheapest copy for sale, or "No Average Price"
REFERENCE_BOX = (1592, 696, 1800, 737)         # the number after "Reference Price" (starts right of the coin)
TREND_ROW = (592, 438, 1310, 484)              # top row of the dialog's Market Trend list, right of its coin: the cheapest
                                               # copy for sale, with a green Lowest Price tag right of the number
PRICE_SANITY = 3                               # the lister's own old price read off a listing row is taken for a misread
                                               # this many times off the game's guess (not the market's price: user request, 2026-12-12)
PRICE_CLICK = (1705, 813)
LIST_BUTTON = (1705, 1025)
TITLE_BAR_BOX = (83, 32, 410, 83)              # "AUCTION HOUSE" heading
WAREHOUSE_TAB = (1779, 198, 1946, 237)         # tab names above the item grid; the selected one is the brighter
INVENTORY_TAB = (1587, 198, 1734, 237)
WAREHOUSE_CLICK = (1862, 218)
# The warehouse page tabs (the page in view has a gold icon, the others are grey). Since 2026-11-12 they run down the left of
# the grid, not across the top of it: eight chests (pages 1 to 8), and above them the Gem Warehouse tab (the diamond, where
# the gems are, the user 2026-11-12), kept last here as page 9. The flame icon between them is left alone.
PAGE_TABS = [(1612, 513 + 64 * i) for i in range(8)] + [(1612, 383)]
STORE_SHIFT = (-1474, -73)                     # the Storage Box screen (Tab in camp) draws the same grid and page chests as
                                               # the auction house warehouse, this far left and up
STORE_TITLE_BOX = (60, 115, 280, 170)          # "Storage Box" at the top left of that screen, there on both of its tabs
STORE_TAB_CLICK = (172, 142)                   # its Storage Box tab (the other one is Combat Bag)
PAGE_RESCAN = 300                              # look again at pages found empty after this long (items may have come in).
# Was 1800: at 16:50 on 2026-11-22 the list stood at 9 of 18 for half an hour after the warehouse was found empty, while
# the user kept stashing loot ("why is ah not full?")
DEAD_PAGE_RETRY = 600                          # and try a page tab that did not open again after this long: the user's mouse can
                                               # break one switch (2026-10-25 09:11, page 2 with rings on it was dropped)
LISTED_PANEL = (80, 260, 1470, 1340)           # the listed items on the left: it changes a lot only if something covers it
CLAIM_BOX = (1075, 205, 1472, 262)             # the Claim button that appears when something sold
CLAIM_CLICK = (1274, 232)
DELIST_CLICK = (1344, 364)                     # Delist button of the top listing (the list sits 18 px lower while Claim shows)
LISTED_NAME_BOX = (300, 295, 900, 370)         # the top listing's item name
LISTED_PRICE_BOX = (1145, 360, 1230, 415)      # and its price, right of the coin (rows are 176 px apart)
LISTED_COIN_FROM = 1020                        # the coin moves left with more digits: 1126 for 342, 1104 for 1,350
ATTENTION_BOX = (1100, 380, 1460, 445)         # "Attention": the game asks before a delist, as the deposit is lost
CONFIRM_CLICK = (1608, 920)
CANCEL_CLICK = (950, 920)
RELIST = os.path.join(HERE, "relist.json")     # [item, price, when] of listings taken off, to list again for less
RELIST_WAIT = 1800                             # a delisted item's price is kept this long, to list it again for less
RELIST_HOLD = 300                              # other items wait this long at most for those to go back up first (at
# 1800 the slots stood empty for half an hour while the warehouse was full of items to list)
RELIST_FIRST = False                           # hold the others back until the delisted items are up again. Off: it opened
# item after item only to pass over it while the delisted ones were nowhere in the warehouse (user request, 2026-10-22 17:38, "it
# was also looking at different items and not listing them"). A delisted item still goes up for less when it is reached.
STALE_AFTER = 15 * 60                          # the user: a listing not sold in this long comes off and goes up again for less
# (30 minutes until "change the wait time for relisting to 15 minutes")
FLOOR = os.path.join(HERE, "floor.json")       # [item, price] of listings the game held at its minimum: these stay up
DELIST_BUTTON = os.path.join(ASSETS, "delist_button.png")  # picture of a Delist button, to find each listing row
ROWS_X = (1200, 1440)                          # the column of Delist buttons in the listed panel
NEVER_LIST = ["key", "crystal nectar", "heather nectar", "wild berries",
              "tactical", "eye true sight", "fetid jar", "lure jar", "frostbite trap", "throwing dagger"]
NEVER_LIST_WHOLE = []                          # kept by the whole name only: usable gold gear whose names say
# nothing of gear, listed at 15:41 on 2026-11-22 before popup_gear. Word by word, "mercy" also caught Mercenary Boots
# and Mercury Gem   # kept by the never-list ("add keys and axes
# to do not list list", the berries and nectars from pictures; the last five from "dont sell tactical items, eye of true sight,
# fetid jar, lure jar" (2026-10-29); "nectar" or "berries" alone would also
# take the Soulcomb Net, Barrier Shield and Ferrite Ore), matched word by word: a name with every word of one
LIST_ANYWAY = []                               # but lists these after all: the Ace Assassin Mask is no axe ("ace" is one
# letter off "axe"). Healing elixirs were listed from "make it list healing elixirs and keys again" until "make it not
# post elixirs" (2026-10-20 14:05), and all elixirs again from "Sell the elixirs" (2026-10-24 13:23). Since "have it
# skip the elixirs for now, actually put a button i can toggle sell elixirs on and off" (2026-10-25 18:03) the Sell
# elixirs box in the window decides it (see sell_elixirs)
SHOP_AFFIXES = ("deft", "wealth")               # the user: "any items with deft or wealth affix, sell to shop", "remove gems
# first" (2026-10-21): an item whose hover popup names one of these, as a word of its own, has its gems taken out and goes
# to the shop from its right-click menu (Replace / Sell to Shop / Remove all gems, remove_all_gems_menu.jpg), never up
SHOP_ENTRY = "sell to shop"
LISTED_AFFIXES = ("strife", "stoic", "valor", "smiting", "seamless", "resilience", "aegis", "dominance", "cripple", "burst",
                  "vitality", "tenacious")     # the user: "add vitality to gem list" (2026-12-01), "add Tenacious to gem list" (2026-12-03)
# the user (2026-12-05): "Fill in the rest of the affixes look them up". Every named affix on at least one of three affix
# databases (mistfallhunterguide.org's database of 44 and its guide of 32, mistfallhunter.app's 26; 31 names are on two or
# more), checked on 2026-12-05. Left out: Deft and Wealth (they send an item to the shop, SHOP_AFFIXES), the plain stat
# lines in the database of 44 ("Physical Damage Reduction", "Headshot Damage" and the like), and "Dominion", which is
# Dominance as the game showed it to the user. The new ones start unticked (DEFAULT_KEPT_AFFIXES), so no gem is kept or sold
# differently until a box is ticked; and gear with an affix of its own outside LISTED_AFFIXES still goes on as before
# (unlisted_affix), so the longer list changes nothing in what gear is listed.
KEEP_GEM_AFFIXES = tuple(sorted(LISTED_AFFIXES + (
    "blessing", "bulwark", "creation", "curse", "distant ward", "eloquence", "elusive", "ethereal", "fervid", "fervor",
    "focused", "iron helmet", "ranged", "seeker", "sky piercer", "spirit shield", "swift", "unyielding", "wrath",
    # on one database only
    "brotherhood", "carnivore", "lifebane", "powerful", "side by side", "siphon", "spirit spring", "wise")))
DEFAULT_KEPT_AFFIXES = LISTED_AFFIXES          # ticked when nothing is saved yet, as the box started
# The game names one gem affix Dominion ("Dominion Amethyst", "Dominion Seamless Moonstone"); the list has carried it as
# Dominance since the sources disagreed (2026-12-05), and a Dominion heading was too far from it to match, so Dominion
# gems went up while Dominance was ticked (a Dominion Amethyst at 110, 2026-12-06 10:42). Headings close to a name here
# count as the affix it stands for; the dropdown shows it by the game's name
AFFIX_SAME = {"dominion": "dominance"}
AFFIX_SHOWN = {"dominance": "Dominion"}


def same_affix(head):
    """An affix heading as the list names it: Dominion (or a misread a letter off) is Dominance."""
    return next((v for k, v in AFFIX_SAME.items() if difflib.SequenceMatcher(None, head, k).ratio() >= 0.8), head)
# Since 2026-12-03 the window's boxes say which of these are kept, ticked meaning "don't sell", and a gem is kept only when
# every affix it holds is ticked (the user: "if the gem has any affix not in the checked list, then it gets sold")
# the user (2026-10-25, with a picture of the Affixes of their "purple new" loadout): "dont sell gems with these affixes", "unless
# its a tier 2 gem with an affix not in this list". Read off the affix headings of the hover popup, as a gem's name does
# not say (the Tenacious - Flawless Peridot is Tenacious and Seamless). Kept gems are neither listed nor sold to the shop
GEM_WORDS = ("peridot", "moonstone", "amethyst", "onyx", "agate", "gem", "rhombus")   # the last words of gem names listed
GEM_SLOT_IN = 80                               # see popup_gems
# the user (2026-10-24): "skip the items that the your character can wear", "the items the your character cant wear have a
# big red X over them". Gear is told by the last word of its name (from the names in the sales log), as the X is all
# the warehouse shows; a misread or missing word only means the item is listed as before. Since 2026-10-26 one with an
# affix of its own outside KEEP_GEM_AFFIXES goes on all the same (see unlisted_affix)
GEAR_WORDS = ("ring", "necklace", "amulet", "pendant", "helmet", "helm", "hood", "mask", "crown", "armor", "breastplate",
              "robe", "garb", "vestment", "bracers", "gauntlets", "gloves", "armband", "pants", "breeches", "tights",
              "leggings", "greaves", "boots", "sabatons", "cloak", "belt", "greatsword", "sword", "shield", "dagger",
              "hammer", "sledgehammer", "staff", "wand", "spear", "mace", "blades", "longbow", "strongbow", "crossbow")
NOT_GEAR = ("throwing", "forging")              # Rare Throwing Dagger, Vronn's Forging Hammer
JEWELRY_WORDS = ("ring", "necklace", "amulet", "pendant")
JEWELRY_KEEP = ()                              # was ("dominance", "retribution"), the user (2026-10-24 15:27): "for the jewelry only keep dominance necklace
# and retribution ring", with tooltips of a Dominance Amulet (an Excellent Necklace) and a Retribution Ring: every other
# ring, necklace, amulet and pendant is listed even when your character can wear it. the user (2026-10-28): "remove the
# ring and amulet from the omit list", so nothing is kept now and every ring and amulet is listed like any other gear
GRAY_COLOUR = 10                                # most colour round a gray item (the user's: 3 to 4; any tinted rarity: 20 up)
POPUP_TALL = 1100                               # most a hover popup reaches above its Average Transaction Price label
NAME_LEFT = 24                                  # the popup's name starts this far left of that label
HEAD_TALL = 150                                 # the name and the line under it lie within this below the Lock and view hint
NAME_PITCH = 38                                 # most from one line of a name to the next (30), short of the line under it
SELL_BOX = (500, 150, 2060, 1300)               # where the Sell dialog from Sell to Shop can be, the middle of the screen
SHOP_MOST = 40                                  # one at a time, so a stack bigger than this is finished on a later pass
SELL_TAB_CLICK = (310, 142)                    # "Sell" between Purchase and Trading Record
TRIES = 3                                      # clicks on a tab or on Claim before giving up
COUNT_BOX = (80, 195, 420, 245)                # "List for Sale 9/15" above the listed items, only on the Sell tab
SLOTS_BOX = (1380, 640, 2035, 685)             # "Occupied Slots 11 / 15" in the dialog: slots in use once this dialog is listed
NAME_BOX = (1574, 403, 2029, 468)              # item name at the top of the dialog's right panel (451 cut "Lure Jar")
GEMS_EDGE = (700, 371, 1250, 376)              # gold frame round the top row of the dialog for an item with gems set in it
# (that dialog lists the item and each gem with a tick box; the plain one shows the Market Trend there instead)
QTY_BOX = (1450, 892, 1960, 940)               # quantity field of the dialog
QTY_CLICK = (1706, 920)                        # inside it, to type in it
QTY_PLUS = (2003, 923)                         # the + right of it
QTY_TRY = 999                                  # typed into it for the game to cut down to the whole stack
RETRIEVABLE_BOX = (940, 212, 1072, 262)        # gold waiting to be claimed, left of the Claim button
TRADING_TAB_CLICK = (516, 142)                 # "Trading Record" tab
SALES_HEAD_BOX = (1340, 225, 1530, 270)        # "Sales Record" heading on that tab
SALES_DATES = (2240, 270, 2420, 1320)          # date column of its rows; a row's date line is 65 px below the row's top
SALES_LIST_MIDDLE = (1880, 800)                # the mouse wheel scrolls the Sales Record here
SALES_ROWS = (1340, 290, 2420, 1305)           # inside the Sales Record list, to see how far a wheel turn moved it
SALES_ROW_GAP = 176                            # from the top of one Sales Record row to the next
SALES_SCROLL = 3                               # wheel notches a turn: a notch is about 43 px, so under a row
SEEN = os.path.join(HERE, "sales_seen.json")   # Sales Record rows already in the sales log, and when it last looked
FEE = 0.10                                     # the auction house keeps 10 percent: a 768 listing pays 691
LISTING_HOURS = 24                             # a listing that has not sold after this long has expired
STATUS = os.path.join(HERE, "lister_status.json")      # what the server is doing, read by the overlay and the window
SALES = os.path.join(HERE, "sales_log.csv")             # every listing, sale and listing that did not sell
LISTINGS = os.path.join(HERE, "listings.json")          # the listings the lister made that have not sold yet
KEPT_LOOKS = os.path.join(HERE, "kept_looks.json")      # [{"item", "look"}] of items the user keeps, passed over unopened
KEPT_MATCH = 6                                 # how close a cell must look to one of those (Potent Healing Elixir stacks are
                                               # 0 to 3.2 apart, the nearest other item 11)
SETTINGS = os.path.join(HERE, "lister_settings.json")   # {"overlay": true}, set from the window
CHECK_EVERY = 60                               # seconds between full reads of the list while it is full
SALE_LOOK = 1                                  # seconds between quick looks at the Claim button and the count in between
SALE_CHANGE = 30                               # pixels that must change in those boxes to count as a sale (0 change when idle)
CLAIM_SALES = False                            # the user claims the gold from sales; the lister only relists the freed slots
RECORD_SALES = False                           # read the Trading Record after sales to log sold prices (off: user request, 2026-10-22)
QUIET = 5                                      # seconds nobody has touched the mouse or keyboard before it takes the front
COVERED_EVERY = 300                            # when another window covers the game it can only look by taking the front
OVERLAY_AT = (1280, 46)                        # top centre of the game, clear of everything the lister reads
SCAN = {"1": 0x02, "2": 0x03, "3": 0x04, "4": 0x05, "5": 0x06, "6": 0x07, "7": 0x08, "8": 0x09, "9": 0x0A, "0": 0x0B,
        "ctrl": 0x1D, "a": 0x1E, "space": 0x39, "esc": 0x01, "tab": 0x0F}


# ------------------------------------------------------------------ screen and input
class Game:
    def __init__(self, image=None):
        self.image = image
        self.rect = None
        if image is None:
            self.rect = find_window("Mistfall Hunter")
            if not self.rect:
                sys.exit("game window not found")
            self.sct = mss.mss()

    def follow(self):
        """Pick up the game window again when the one we had is gone (the game was restarted under a running job), and
        where it is now when it moved (moved to the other screen on 2026-10-22, the lister watched the old spot for
        half an hour and called the auction house closed)."""
        global _target
        import win32gui
        hwnd = self.rect["hwnd"]
        if win32gui.IsWindow(hwnd):
            _, _, w, h = win32gui.GetClientRect(hwnd)
            x, y = win32gui.ClientToScreen(hwnd, (0, 0))
            if w > 400 and h > 300 and (x, y, w, h) != tuple(self.rect[k] for k in ("left", "top", "width", "height")):
                print("the game window moved, following it")
                self.rect = {"left": x, "top": y, "width": w, "height": h, "hwnd": hwnd}
            return
        rect = find_window("Mistfall Hunter")
        if rect:
            print("the game was restarted, following its new window")
            if _target == self.rect["hwnd"]:
                _target = rect["hwnd"]
            self.rect = rect

    def grab(self):
        """The game window as a 2560x1440 picture. A grab fails while Windows shows another desktop (the lock screen, an
        administrator prompt): one failed BitBlt ended the job at 15:22 on 2026-10-24, so a failed grab is tried again
        with a fresh capture every 2 seconds for up to 10 minutes before the error is let through."""
        if self.image is not None:
            return self.image
        self.follow()
        for tries in range(301):
            try:
                shot = np.array(self.sct.grab(self.rect))[:, :, :3]
                break
            except mss.ScreenShotError as err:
                if tries == 300:
                    raise
                if tries == 0:
                    print("a screen grab failed (%s), trying again every 2 seconds" % err)
                time.sleep(2)
                self.sct = mss.mss()
                self.follow()
        if tries:
            print("screen grab works again after %d tries" % tries)
        return shot if shot.shape[1] == REF_W else cv2.resize(shot, (REF_W, REF_H))

    def to_screen(self, x, y):
        return self.rect["left"] + x * self.rect["width"] / REF_W, self.rect["top"] + y * self.rect["height"] / REF_H


def find_window(title):
    import win32gui
    found = []

    def visit(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd).strip().startswith(title):
            l, t, r, b = win32gui.GetClientRect(hwnd)
            x, y = win32gui.ClientToScreen(hwnd, (0, 0))
            if r > 400 and b > 300:
                found.append({"left": x, "top": y, "width": r, "height": b, "hwnd": hwnd})
    win32gui.EnumWindows(visit, None)
    return found[0] if found else None


def elevated(pid=None):
    """True when the process (this one by default) runs as administrator."""
    import win32api
    import win32security
    try:
        h = win32api.OpenProcess(0x1000, False, pid or os.getpid())          # query limited information
        tok = win32security.OpenProcessToken(h, 0x0008)                     # token query
        return bool(win32security.GetTokenInformation(tok, win32security.TokenElevation))
    except Exception:
        return False


def focus_game(hwnd):
    """Bring a window (the game) to the front. Windows only lets the front program hand focus over, so borrow its input
    queue. If Windows still says no, tap a key no program uses and try again: the program that sent the last input may
    take the front too."""
    import win32api
    import win32con
    import win32gui
    import win32process
    u32 = ctypes.windll.user32
    for second_try in (False, True):
        attached = None
        if win32gui.GetForegroundWindow() != hwnd:
            me = win32api.GetCurrentThreadId()
            front = u32.GetForegroundWindow()
            other = win32process.GetWindowThreadProcessId(front)[0] if front else 0
            attached = bool(other) and other != me and bool(u32.AttachThreadInput(me, other, True))
            try:
                if second_try:
                    nothing = Input(type=1)
                    nothing.ki.vk = 0xE8                       # unassigned, so the window in front ignores it
                    for flags in (0, 0x0002):                  # down, up
                        nothing.ki.flags = flags
                        u32.SendInput(1, ctypes.byref(nothing), ctypes.sizeof(Input))
                if win32gui.IsIconic(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                u32.BringWindowToTop(hwnd)
                u32.SetForegroundWindow(hwnd)
            finally:
                if attached:
                    u32.AttachThreadInput(me, other, False)
        end = time.time() + 1
        while time.time() < end:
            if win32gui.GetForegroundWindow() == hwnd:
                if second_try:
                    print("  the window came forward on the second try (after the key tap)")
                return True
            time.sleep(0.05)
    print("  Windows would not switch windows: %s" % front_window(attached))
    return False


def front_window(attached):
    """What is in front and why Windows may have refused, for the log when the game cannot be brought forward."""
    import win32gui
    import win32process
    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    front = u32.GetForegroundWindow()
    if not front:
        return "no window is in front (the screen may be locked)"
    pid = win32process.GetWindowThreadProcessId(front)[1]
    exe = "process %d" % pid
    h = k32.OpenProcess(0x1000, False, pid)                    # query limited information
    if h:
        buf, size = ctypes.create_unicode_buffer(260), ctypes.c_ulong(260)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            exe = os.path.basename(buf.value)
        k32.CloseHandle(h)
    lock = ctypes.c_ulong()
    u32.SystemParametersInfoW(0x2000, 0, ctypes.byref(lock), 0)
    return "%s is in front (%s, %r), borrowing its input %s, focus lock %s" % (
        exe, win32gui.GetClassName(front), win32gui.GetWindowText(front)[:40],
        "worked" if attached else "failed" if attached is False else "was not tried",
        "off" if not lock.value else "%d s" % (lock.value // 1000) if lock.value < 0x7FFFFFFF else "at its maximum")


def needs_admin():
    """True when the game is elevated and this script is not, so Windows would drop every click we send."""
    import win32process
    w = find_window("Mistfall Hunter")
    return bool(w) and not elevated() and elevated(win32process.GetWindowThreadProcessId(w["hwnd"])[1])


def self_command(*args):
    """The command that starts this program again: the exe itself, or pythonw with this script."""
    return [sys.executable, *args] if FROZEN else [pythonw(), os.path.abspath(__file__), *args]


def relaunch_as_admin(argv):
    """Start this program again through the Windows admin prompt, without a console. True if Windows started it."""
    cmd = self_command(*argv)
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", cmd[0], subprocess.list2cmdline(cmd[1:]), HERE, 1) > 32


class InputBlocked(Exception):
    pass


class NotInFront(Exception):
    pass


class Disturbed(NotInFront):
    """Someone used the mouse or keyboard while the lister had taken the front."""


_target = None                                 # the game window: keys and clicks only go out while it is in front
_pulled = None                                 # set while the lister has taken the front: what to give back afterwards
_sent = 0                                      # tick of the lister's own last input


class LastInput(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint), ("time", ctypes.c_uint)]


def tick():
    return ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF


def last_input():
    li = LastInput(ctypes.sizeof(LastInput), 0)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li))
    return li.time


def quiet_for():
    """Seconds since anyone (the lister included) used the mouse or keyboard."""
    return ((tick() - last_input()) & 0xFFFFFFFF) / 1000


def user_touched():
    """True when there was mouse or keyboard input after the lister's own last input."""
    return 150 < ((last_input() - _sent) & 0xFFFFFFFF) < 0x80000000


def take_front(game):
    """Bring the game forward for a check, remembering the window in front and the mouse so both can be given back."""
    global _pulled, _sent
    import win32api
    import win32gui
    before = {"front": win32gui.GetForegroundWindow(), "cursor": win32api.GetCursorPos()}
    if not focus_game(game.rect["hwnd"]):
        return False
    _pulled, _sent = before, tick()
    time.sleep(0.2)                            # let the game draw on top of whatever covered it
    return True


def give_back(game):
    """Hand the front and the mouse back to where they were before take_front, unless someone has moved on already."""
    global _pulled
    import win32gui
    p, _pulled = _pulled, None
    if not p or win32gui.GetForegroundWindow() != game.rect["hwnd"]:
        return
    if not user_touched():
        move(*p["cursor"])
    if p["front"] and win32gui.IsWindow(p["front"]):
        focus_game(p["front"])
    print("gave the front back")


def guard():
    import win32gui
    if _target and win32gui.GetForegroundWindow() != _target:
        raise NotInFront()
    if _pulled and user_touched():
        raise Disturbed()


class Input(ctypes.Structure):
    class _U(ctypes.Union):
        class MouseI(ctypes.Structure):
            _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("data", ctypes.c_ulong), ("flags", ctypes.c_ulong),
                        ("time", ctypes.c_ulong), ("extra", ctypes.c_void_p)]

        class KeyI(ctypes.Structure):
            _fields_ = [("vk", ctypes.c_ushort), ("scan", ctypes.c_ushort), ("flags", ctypes.c_ulong),
                        ("time", ctypes.c_ulong), ("extra", ctypes.c_void_p)]
        _fields_ = [("mi", MouseI), ("ki", KeyI)]
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _U)]


def send(inp):
    global _sent
    if ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(Input)) != 1:
        raise InputBlocked("Windows refused the input")
    _sent = tick()


def key(name, down):
    guard()
    inp = Input(type=1)
    inp.ki.scan = SCAN[name]
    inp.ki.flags = 0x0008 | (0 if down else 0x0002)            # scan code, key up
    send(inp)


def tap(name):
    key(name, True)
    time.sleep(0.05)
    key(name, False)
    time.sleep(0.05)


def move(x, y):
    left, top = ctypes.windll.user32.GetSystemMetrics(76), ctypes.windll.user32.GetSystemMetrics(77)      # virtual desktop origin
    w, h = ctypes.windll.user32.GetSystemMetrics(78), ctypes.windll.user32.GetSystemMetrics(79)
    inp = Input(type=0)
    inp.mi.dx, inp.mi.dy = int((x - left) * 65535 / (w - 1)), int((y - top) * 65535 / (h - 1))
    inp.mi.flags = 0x0001 | 0x8000 | 0x4000                    # move, absolute, whole virtual desktop
    send(inp)


def park(game):
    """Rest the mouse on an empty strip, so a tooltip from the cell under it does not cover the Claim button."""
    move(*game.to_screen(*PARK))


def over_grid(game):
    import win32api
    x, y = win32api.GetCursorPos()
    (x1, y1), (x2, y2) = game.to_screen(GRID_X[0] - 50, GRID_Y[0] - 70), game.to_screen(GRID_X[-1] + 50, GRID_Y[-1] + 70)
    return x1 <= x <= x2 and y1 <= y <= y2


def click(x, y, right=False):
    import win32api
    for attempt in range(2):                                   # once more: a hand on the mouse can nudge it in the 0.15 s
        move(x, y)
        time.sleep(0.15)
        cx, cy = win32api.GetCursorPos()
        if abs(cx - x) <= 3 and abs(cy - y) <= 3:
            break
        if user_touched():
            raise Disturbed()
    else:                                                      # never press the button somewhere we did not aim
        raise InputBlocked("the cursor went to (%d, %d) instead of (%d, %d)" % (cx, cy, x, y))
    guard()
    for flag in ((0x0008, 0x0010) if right else (0x0002, 0x0004)):     # right or left button down, then up
        inp = Input(type=0)
        inp.mi.flags = flag
        send(inp)
        time.sleep(0.06)


_stop_watch = []                               # the thread that keeps an eye on F12 between the lister's own checks


def watch_stop_key():
    """Catch F12 however short the tap and hold the stop until the next job. The lister only looks between reads, waits
    and clicks, and a tap was up again by then; a tap while the lister had the game in front also counted as the user using
    the keyboard, so it handed the front back and carried on ("f12 does not stop the agent", 2026-10-22 17:37)."""
    global stop_flag
    while True:
        if ctypes.windll.user32.GetAsyncKeyState(STOP_KEY) & 0x8000:
            if not stop_flag:                   # in the log, so a press that did not stop it can be told from none
                print("F12 pressed, stopping once this item is done")
            stop_flag = True
        time.sleep(0.02)


def stop_pressed():
    if not _stop_watch:
        _stop_watch.append(threading.Thread(target=watch_stop_key, daemon=True))
        _stop_watch[0].start()
    return stop_flag or bool(ctypes.windll.user32.GetAsyncKeyState(STOP_KEY) & 0x8000)


# ------------------------------------------------------------------ reading the screen
_reader = None
_reader_lock = threading.Lock()  # the window preloads the reader while Start may also ask for it


BIG_READ = 400_000                             # pixels: after a read this big the reader's graphics memory is handed back


def reader():
    global _reader
    with _reader_lock:
        if _reader is None:
            import easyocr
            models = os.path.join(BUNDLE, "easyocr")
            shipped = {"model_storage_directory": models, "download_enabled": False} if os.path.isdir(models) else {}
            _reader = easyocr.Reader(["en"], gpu=True, verbose=False, **shipped)   # the processor when no graphics card    # about 100 ms a read on the graphics card, 1 s without
            _reader.readtext = freeing(_reader.readtext)
    return _reader


def freeing(readtext):
    """readtext that hands back the graphics memory a big read took. Kept, it grew to 3.8 GB (2026-10-23, after reads
    of the Sell dialog area); with the game and Windows on the same 8 GB card everything crawled, one shop sale took 11
    minutes and a list read 2.5."""
    def read(image, *args, **kwargs):
        try:
            return readtext(image, *args, **kwargs)
        finally:
            if getattr(image, "size", 0) > BIG_READ:
                import torch
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
    return read


def read_text(img, box, digits=False):
    x1, y1, x2, y2 = box
    if img[max(0, y1):y2, max(0, x1):x2].size == 0:   # a box off the edge (a popup squeezed against the screen side)
        return ""
    crop = cv2.resize(cv2.cvtColor(img[max(0, y1):y2, max(0, x1):x2], cv2.COLOR_BGR2GRAY), None, fx=2, fy=2,
                      interpolation=cv2.INTER_CUBIC)
    kw = {"allowlist": digits if isinstance(digits, str) else "0123456789"} if digits else {}
    return " ".join(t for _, t, c in reader().readtext(crop, detail=1, **kw) if c > 0.2)


def refusal(frames):
    """What the game says for a moment over the list dialog when it will not list an item ("This key is partially
    damaged and cannot be listed for auction.", said of a Dried Flower Knot), or ""."""
    for img in frames[::3]:
        text = read_text(img, REFUSED_BOX)
        if "cannot" in text.lower():
            return text
    return ""


def dialog_open(img):
    return bool(re.search(r"list.*sale", read_text(img, TITLE_BOX), re.I))


def auction_showing(img):
    return bool(re.search(r"auction", read_text(img, TITLE_BAR_BOX), re.I))


def close_list(game):
    """Close the List for Sale dialog with Esc, pressing again while a fresh look still shows it. One Esc after a
    price was typed left the Crusade Helmet's dialog up (2026-10-23 17:27), and the lister took the blurred screen
    behind it for a closed auction house and waited there for good. True once the dialog is gone."""
    for _ in range(TRIES):
        tap("esc")
        if wait_for(game, lambda i: not dialog_open(i), 1.5):
            return True
        time.sleep(0.3)
        if not dialog_open(game.grab()):        # look again first: an Esc on the auction house itself closes it
            return True
    return False


def sell_tab_showing(img):
    return bool(re.search(r"sale", read_text(img, COUNT_BOX), re.I))


def market_lowest(img):
    """The dialog's Market Lowest Price, or None when it says No Average Price (nobody else is selling one)."""
    if re.search(r"[a-z]{3}", read_text(img, MARKET_BOX), re.I):
        return None
    digits = re.sub(r"\D", "", read_text(img, MARKET_BOX, digits="0123456789,"))   # an O cannot drop out, a comma stays a comma
    return int(digits) if digits else None


def trend_lowest(img):
    """The price in the top row of the List for Sale dialog's Market Trend list, the one the game tags Lowest Price
    (700 for the user's Night Vigil Polearm and Shield, list_dialog_market_trend.png, where the Market Lowest Price box said
    No Average Price), or None when nobody else is selling one (no tag) or the dialog is that of an item with gems set
    in it (its left side lists the gems instead). Read from right of the coin up to the green tag. 0 when nobody else
    is selling one (no tag), None when it is not known (gems set in, or the number does not read)."""
    if gems_set_in(img):
        return None
    x1, y1, x2, y2 = TREND_ROW
    hsv = cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2HSV)
    green = (hsv[..., 0] >= 45) & (hsv[..., 0] <= 85) & (hsv[..., 1] >= 120) & (hsv[..., 2] >= 50)
    cols = np.nonzero(green.sum(axis=0) >= 12)[0]
    if not len(cols):
        return 0
    if cols[0] < 20:
        return None
    digits = re.sub(r"\D", "", read_text(img, (x1, y1, x1 + int(cols[0]) - 3, y2), digits="0123456789,"))
    return int(digits) if digits else None


def own_listing_at(name, price):
    """Whether one of the lister's own listings of this item is up at this price: the market's lowest copy is then
    its own, and undercutting it would only race its own price down."""
    import difflib
    return any(l.get("price") == price and difflib.SequenceMatcher(None, l.get("item", "").lower(), name.lower()).ratio() >= 0.75
               for l in read_json(LISTINGS, []))


def reference_price(img):
    digits = re.sub(r"\D", "", read_text(img, REFERENCE_BOX, digits="0123456789,"))
    return int(digits) if digits else None


_average_label = None


def popup_prices(img, x):
    """(Average Transaction Price, Value) from the hover popup of the warehouse cell centred at x, or None while the
    popup is not up (or the item has no average). Value is what the vendor pays, on the row below. The popup opens left
    of the cell at whatever height fits, so this finds the label in a strip down that side by its picture (reading the
    whole strip takes 1.6 s while the game holds the graphics card) and reads only the numbers past the coins."""
    global _average_label
    if _average_label is None:
        _average_label = cv2.imread(AVERAGE_LABEL, cv2.IMREAD_GRAYSCALE)
    x1, x2 = max(0, x - 640), x - 40
    scores = cv2.matchTemplate(cv2.cvtColor(img[:, x1:x2], cv2.COLOR_BGR2GRAY), _average_label, cv2.TM_CCOEFF_NORMED)
    _, best, _, (lx, ly) = cv2.minMaxLoc(scores)
    if best < AVERAGE_MATCH:
        return None
    right, y = x1 + lx + _average_label.shape[1], ly + _average_label.shape[0] // 2
    numbers = []
    for row in (y, y + VALUE_ROW):
        words = read_text(img, (right + 54, row - 14, min(right + 220, x2), row + 14), digits="0123456789,").split()
        # the first number only: past a narrow popup's edge the box takes in the stack count of the cell beside it
        # (Tenacious Flawless Peridot at 284 read as 2845 beside a stack of 5, Blast Moonstone read 1212 and 1215)
        first = words[0] + words[1] if len(words) > 1 and words[0].endswith(",") else words[0] if words else ""
        digits = re.sub(r"\D", "", first)
        numbers.append(int(digits) if digits else None)
    return tuple(numbers) if numbers[0] else None


_popup_read = [None, None, None]               # the picture and cell of the last popup read, and what it read


def popup_lines(img, x):
    """(lines, label) for the hover popup of the warehouse cell centred at x, read once a picture: each line ([corners],
    text) on the whole picture, and label the left and top of its Average Transaction Price, or None. The label fixes
    the popup's left side and bottom when it has one; otherwise the strip left of the cell is read, short of the List
    for Sale names (a Deft gem listed there is no reason to sell the hovered item)."""
    global _average_label
    if _popup_read[0] is img and _popup_read[1] == x:
        return _popup_read[2]
    if _average_label is None:
        _average_label = cv2.imread(AVERAGE_LABEL, cv2.IMREAD_GRAYSCALE)
    x1, x2 = max(0, x - 640), x - 40
    gray = cv2.cvtColor(img[:, x1:x2], cv2.COLOR_BGR2GRAY)
    _, best, _, (lx, ly) = cv2.minMaxLoc(cv2.matchTemplate(gray, _average_label, cv2.TM_CCOEFF_NORMED))
    if best >= AVERAGE_MATCH:
        left, top, label = x1 + max(0, lx - 60), max(0, ly - POPUP_TALL), (x1 + lx, ly)
        gray = gray[top:ly, left - x1:]
    else:
        left, top, label = max(x1, LISTED_PANEL[2]), 0, None
        gray = gray[:, left - x1:]
    lines = [([(px + left, py + top) for px, py in box], text)
             for box, text, c in reader().readtext(gray, detail=1) if c > 0.2]
    _popup_read[:] = [img, x, (lines, label)]
    return lines, label


def popup_name(img, x):
    """The item's name at the top of the hover popup of the warehouse cell centred at x, read without opening the
    item, or "" when it cannot be found. The name is the line or two under the "LAlt Lock and view" hint that sits on
    the popup, in line with the left of the Average Transaction Price label; the line under it that says what the item
    is ("Excellent Necklace", "Tier 2 Affix Gem") is smaller and further down, so it is left out (the user's pictures of a
    Dominance Amulet and a Retribution Ring, and price_check.jpg: name lines 30 px apart, that line 46 to 51 below)."""
    lines, label = popup_lines(img, x)
    hint = next((b for b, t in lines if re.search(r"lock\s*and", t, re.I)), None)
    if not label or hint is None:
        return ""
    below, left = max(p[1] for p in hint), label[0] - NAME_LEFT
    rows = sorted(min(p[1] for p in b) for b, t in lines
                  if abs(b[0][0] - left) <= 8 and below + 10 <= min(p[1] for p in b) <= below + HEAD_TALL)
    name = rows[:1]
    for top in rows[1:]:
        if top - name[-1] > NAME_PITCH:
            break
        name.append(top)
    # the reader can split a line into words ("Retribution" "Ring"): the rest of a line lies to the right, level with it
    return " ".join(t for top in name for _, t in sorted((b[0][0], t) for b, t in lines
                                                         if b[0][0] >= left - 8 and abs(min(p[1] for p in b) - top) <= 12))


def popup_gear(img, x):
    """Whether the hover popup of the warehouse cell centred at x is of gear, told by more than the name: it shows a
    Durability bar (gems and materials have none), or a line under the name names a slot or weapon ("Legendary
    Greatsword" under Mercy). Mercy and Rose Proclamation, usable gold gear, went up at 15:41 on 2026-11-22 as their
    names alone say nothing of gear."""
    if img is None:
        return False
    lines, label = popup_lines(img, x)
    return any(re.search(r"durabil", t, re.I) or (re.match(r"\s*(legendary|epic|rare)\s", t, re.I) and is_gear(t))
               for _, t in lines)


QUALITY_WORDS = ("holy", "legendary", "epic", "rare", "excellent", "fine", "common", "uncommon", "normal")


def popup_quality(img, x):
    """The quality the hover popup of the warehouse cell centred at x gives as the first word of the line under the
    name ("Holy Construction Material" under Vronn's Forging Hammer, the user's picture of 2026-11-26; "Legendary
    Greatsword" under Mercy; "Excellent Necklace"), or None when that line is not read or starts with no quality word
    (a gem's "Tier 2 Affix Gem"). Found as popup_name finds the name: that line is the first one more than NAME_PITCH
    below the line before it, so a name of its own starting "Holy" is not taken for the quality."""
    if img is None:
        return None
    lines, label = popup_lines(img, x)
    hint = next((b for b, t in lines if re.search(r"lock\s*and", t, re.I)), None)
    if not label or hint is None:
        return None
    below, left = max(p[1] for p in hint), label[0] - NAME_LEFT
    rows = sorted(min(p[1] for p in b) for b, t in lines
                  if abs(b[0][0] - left) <= 8 and below + 10 <= min(p[1] for p in b) <= below + HEAD_TALL)
    for before, top in zip(rows, rows[1:]):
        if top - before <= NAME_PITCH:
            continue
        text = " ".join(t for _, t in sorted((b[0][0], t) for b, t in lines
                                             if b[0][0] >= left - 8 and abs(min(p[1] for p in b) - top) <= 12))
        word = (re.findall(r"[a-z0-9]+", text.lower()) or [""])[0]
        if re.fullmatch(r"h[o0][l1i][yv]", word):                    # "HoIy", "Holv" as read
            return "holy"
        return word if word in QUALITY_WORDS else None
    return None


def popup_affixes(img, x, own=False):
    """The affix headings in the hover popup of the warehouse cell centred at x, each one the line over its "Lv.1"
    (a Tenacious - Flawless Peridot shows Tenacious and Seamless). Only headings: a description could name Wealth
    without the item having it. With own, only the item's own, not those of gems set in its slots: a gem's "Lv.1" sits
    GEM_SLOT_IN or more right of the Average Transaction Price label (see popup_gems), the item's own nearer (52 px,
    Distant Ward on the user's Crusade Breastplate); none when the label is not found."""
    lines, label = popup_lines(img, x)
    if own and not label:
        return []
    heads = []
    for lv, text in lines:
        if not re.match(r"\s*l[vy]\W*[\dil]?\s*$", text, re.I):      # "Lv.1", or "Lv1", "LV.l" as read
            continue
        if own and lv[0][0] - label[0] >= GEM_SLOT_IN:
            continue                                                 # a gem's, in a slot
        heads += [t for b, t in lines if abs(b[0][0] - lv[0][0]) < 30 and 0 <= lv[0][1] - b[2][1] < 40]
    return heads


def unlisted_affix(affixes):
    """The first of these affix headings that is not one of KEEP_GEM_AFFIXES, as text, or "". the user (2026-10-26, with a
    picture of a Crusade Breastplate with Distant Ward): "if a your character item has an affix not in the affix list,
    make the lister list it on the ah". A heading read a letter off ("Stolc") still counts as the one it is closest to,
    and one shorter than 4 letters is taken for a misread."""
    heads = [same_affix(h.strip().lower()) for h in affixes if re.fullmatch(r"\s*[a-z][a-z ]{3,}", h, re.I)]
    return next((h.title() for h in heads if not difflib.get_close_matches(h, LISTED_AFFIXES, 1, 0.8)), "")


def shop_affix(text):
    """The Deft or Wealth in this text as a word of its own (not inside another word), or None."""
    words = re.findall(r"[a-z]+", text.lower())
    return next((a for a in SHOP_AFFIXES if a in words), None)


def popup_gems(img, x):
    """How many gems the hover popup of the warehouse cell centred at x shows set in the item's slots, or None with no
    Average Transaction Price label to measure from. A gem in a slot shows its picture, then its affix over "Lv.1", so
    that "Lv.1" sits GEM_SLOT_IN or more right of the label (108 and 110 px on a Mandrake Silver Ring, gem_popup.jpg,
    and the user's Retribution Ring), where a gem's own affixes sit at 46. An empty slot has none ("Tier I Moonstone Slot -
    Empty" on the user's Dominance Amulet)."""
    lines, label = popup_lines(img, x)
    if not label:
        return None
    return sum(1 for lv, text in lines if re.match(r"\s*l[vy]\W*[\dil]?\s*$", text, re.I) and lv[0][0] - label[0] >= GEM_SLOT_IN)


def gem_tier(img, x, name=""):
    """The tier of the gem in the hover popup of the warehouse cell centred at x, from the line under its name ("Tier 2
    Affix Gem"): 1, 2 and so on, 0 for a gem whose line is not read (its name ends in a GEM_WORDS word), or None for an
    item that is no gem. Only a line that starts with Tier: gear has "Sockets All Tier I Gems" and "Tier I Moonstone
    Slot - Empty" further down, and the second is left out by its Slot."""
    lines, _ = popup_lines(img, x)
    for _, text in lines:
        m = re.match(r"\s*tier\W*(\w+)\b(?!.*\bslot)(.*)", text, re.I)
        if m and re.search(r"\b(%s)\s*$" % "|".join(GEM_WORDS), m.group(2), re.I):
            n = m.group(1).lower()
            return int(n) if n.isdigit() else {"i": 1, "l": 1, "ii": 2, "z": 2, "iii": 3}.get(n, 0)
    words = re.findall(r"[a-z]+", name.lower())
    return 0 if words and (words[-1] in GEM_WORDS or words[-1].startswith("rh")) else None   # "Rhombus" is read cut short


def gem_named(name):
    """Whether this name is a gem's: its last word is a GEM_WORDS word, or any word but "gem" is (a name read in pieces
    ends in a piece of an affix: "Sm Peridot iting", "Side Side Amethyst by"). Not the Gem Lizard Dagger."""
    words = re.findall(r"[a-z]+", (name or "").lower())
    return bool(words) and (words[-1] in GEM_WORDS or any(w in GEM_WORDS and w != "gem" for w in words))


def name_affixes(name):
    """The affixes a gem's name gives ("Aegis-Strife Agate": aegis and strife), each as the list names it, or None when
    a word of the name is no affix the list knows ("Tenacious - Flawless Peridot", "Pursuit Amethyst") or nothing is
    left. Pieces of one affix the name was read in are put back together ("Sto ic", "Sm Peridot iting", "Side Side ...
    by"), and a word a letter off still counts (Iron Helm is Iron Helmet)."""
    words = [w for w in re.findall(r"[a-z]+", (name or "").lower()) if w not in GEM_WORDS]
    if not words:
        return None
    known = tuple(KEEP_GEM_AFFIXES) + tuple(SHOP_AFFIXES) + tuple(AFFIX_SAME)
    bare = {k.replace(" ", ""): k for k in known}           # "Skypiercing" is Sky Piercer
    found = {0: []}
    for i in range(len(words)):
        if i not in found:
            continue
        for j in range(i + 1, min(len(words), i + 3) + 1):
            chunk = words[i:j]
            hit = next((k for k in known if sorted(k.split()) == sorted(chunk)), None)
            text = "".join(chunk)
            close = difflib.get_close_matches(text, bare, 1, 0.8)
            if not hit and close and abs(len(close[0]) - len(text)) <= 2:   # not one affix and a word more
                hit = bare[close[0]]
            if hit and j not in found:
                found[j] = found[i] + [same_affix(hit)]
    return found.get(len(words))


def kept_gem(affixes, tier, name=""):
    """The affixes the user keeps this gem for, as text, or "" when it goes on as before (tier None: no gem). the user
    (2026-12-03): "the gem has to hold an affix that is checked. if the gem has any affix not in the checked list, then
    it gets sold": a gem stays only when every affix heading on it is ticked in the window's Don't sell gems box, so a
    Tier 2 gem with one ticked affix and one other is sold. (Before, one kept affix was enough unless a Tier 2 gem also
    had one outside KEEP_GEM_AFFIXES.) A heading read one letter off ("Stolc") still counts as the affix it is closest
    to, and one shorter than 4 letters is taken for a misread, as in unlisted_affix."""
    if tier is None and not gem_named(name):
        return ""
    heads = [same_affix(h.strip().lower()) for h in affixes if re.fullmatch(r"\s*[a-z][a-z ]{3,}", h, re.I)]   # "Distant Ward" too
    keep = keep_gem_affixes()
    names = [difflib.get_close_matches(h, keep, 1, 0.8) for h in heads]
    if heads and all(names):
        return " and ".join(n[0].title() for n in names)
    # the user (2026-12-27): "why is lister selling my runes to shop?" When the popup's headings did not read, its name
    # still says (Strife Agate, Dominion Moonstone x6 and Vitality Amethyst x2 went to the shop that way). Either one
    # saying every affix is ticked keeps it: a gem kept by mistake is still in the warehouse, one sold is gone
    names = [difflib.get_close_matches(a, keep, 1, 0.8) for a in name_affixes(name) or []]
    if names and all(names):
        return " and ".join(n[0].title() for n in names)
    return ""


def base_price(img, guess, average=None, name=""):
    """(price to cut from, where it came from, the price to list at as it is or None, the lowest other seller's price:
    0 when nobody else is selling one, None when not known): the cheapest copy on the market,
    the top row of the dialog's Market Trend list (user request, 2026-12-06: "new rule instead of using the reference price use
    the lowest price in the market see list in left menu"). That list holds only copies of the very same item with the
    same affixes (user request, 2026-12-12), unlike the Market Lowest Price box (599 against the list's 744 on a Dragonhunter
    Javelin), so it is taken however far it is from the guess (the user: "get rid of this rule", the PRICE_SANITY check on
    it). The game's guess in the price field (the Reference Price) only when the list does not read or the dialog has
    gems set in it. Nobody else selling one gives others 0 and the caller does not list it. When that cheapest copy is
    the lister's own listing of it, the new one goes up at the same price instead of under it."""
    market = market_lowest(img)
    lowest = trend_lowest(img)
    shown = "average transaction %s, market lowest %s, game's guess %d" % (average or "none", market or "none", guess)
    if lowest:
        if name and own_listing_at(name, lowest):
            return (lowest, "%s, the market's lowest %d is the lister's own listing, so matching it" % (shown, lowest),
                    lowest, None)
        return lowest, "%s, the market's lowest %d, starting from that" % (shown, lowest), None, lowest
    if lowest is None:
        return guess, "%s, the market's lowest did not read, starting from the guess" % shown, None, None
    return guess, "%s, nobody else selling one" % shown, None, 0


def unit_price(img):
    digits = re.sub(r"\D", "", read_text(img, PRICE_BOX, digits=True))
    return int(digits) if digits else None


def gems_set_in(img):
    """True for the dialog of an item with gems set in it: the gems come out of it, and only the ticked ones go up
    beside it (the rest go back to the warehouse)."""
    x1, y1, x2, y2 = GEMS_EDGE
    b, g, r = img[y1:y2, x1:x2].reshape(-1, 3).mean(axis=0)
    return r - b > 25                           # 49 on that gold frame, 0 on the plain dialog


def listed_count(img):
    m = re.search(r"(\d+)\s*[/7]\s*(\d+)", read_text(img, COUNT_BOX))
    if not m or int(m.group(2)) < 10:                           # a misread total (11/1) must never look like a full list
        return None
    return int(m.group(1)), int(m.group(2))


def dialog_slots(img):
    """(slots used after listing this dialog, slot limit). An item with a gem takes two slots: the base item and the gem."""
    m = re.findall(r"\d+", read_text(img, SLOTS_BOX))
    return (int(m[0]), int(m[1])) if len(m) >= 2 and int(m[1]) >= 10 else None


def item_name(img):
    return read_text(img, NAME_BOX).strip() or "unknown item"


def quantity_shown(img):
    digits = re.sub(r"\D", "", read_text(img, QTY_BOX, digits=True))
    return int(digits) if digits else None


def quantity(img):
    n = quantity_shown(img)
    return n if n and n < 1000 else 1


_qty_caps = [None]                             # whether the game cuts a typed quantity down to the stack (None: not seen yet)


def max_quantity(game, start):
    """Raise the dialog's Quantity to all the game takes (user request, 2026-10-26: "max the stacks it can sell always"): a
    whole stack in one listing holds one slot, where Potent Healing Elixirs went up one per listing and held a slot
    each. The price typed stays per unit (75 at 5 shows Estimated Earnings of 337). Types a number past any stack for
    the game to cut down, as it holds a price at its minimum, and failing that presses + until the count stops rising.
    The quantity the dialog shows."""
    def typed(n):
        click(*game.to_screen(*QTY_CLICK))
        time.sleep(0.1)
        key("ctrl", True)
        tap("a")
        key("ctrl", False)
        for ch in str(n):
            tap(ch)
        click(*game.to_screen(*PRICE_CLICK))   # off the field, so the game takes the number in
        time.sleep(0.15)
    n = start
    if _qty_caps[0] is not False:
        typed(QTY_TRY)
        reads = []                             # the same number twice, so a read that drops a 9 is not taken
        wait_for(game, lambda i: reads.append(quantity_shown(i)) or (len(reads) >= 2 and reads[-1] == reads[-2]
                                                                     and reads[-1] not in (None, QTY_TRY)), 0.8)
        n = reads[-1] if reads else None
        if n and 1 < n < QTY_TRY and reads.count(n) >= 2:
            _qty_caps[0] = True
            return n
        if n == 1 and _qty_caps[0]:
            return 1                           # a single one: the game has cut a typed number down before
        if n != start:                         # it kept the number, or it does not read: back to the start
            if n == QTY_TRY:
                _qty_caps[0] = False           # + from now on
            typed(start)
            n = quantity_shown(game.grab()) or start
    step = 1                                   # one press finds a single item at its most, then five at a time
    for _ in range(40):
        for _ in range(step):
            click(*game.to_screen(*QTY_PLUS))
        time.sleep(0.05)
        now = quantity_shown(game.grab())
        if not now or now <= n or now >= QTY_TRY:
            break
        if _qty_caps[0] is None:
            _qty_caps[0] = False               # a typed number did not take, but + did
        n, step = now, 5
    return n


def retrievable(img):
    """Gold from sales waiting to be claimed, or None when it cannot be read."""
    groups = re.findall(r"\d[\d,]*", read_text(img, RETRIEVABLE_BOX))
    return max(int(g.replace(",", "")) for g in groups) if groups else None


def sales_record_showing(img):
    return bool(re.search(r"sales", read_text(img, SALES_HEAD_BOX), re.I))


def sales_record(img, skip=None):
    """Sales Record rows fully in view, newest first: {item, qty, gold, when, top}. gold is what came in after the fee.
    Each row is found from its date line, so this works with the list scrolled part way. skip(top) is true for a row
    not to read again."""
    x1, y1, x2, y2 = SALES_DATES
    crop = cv2.resize(cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY), None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    tops = []
    for box, text, conf in reader().readtext(crop, detail=1):
        if conf > 0.2 and re.search(r"20\d\d", text):
            t = round(y1 + (box[0][1] + box[2][1]) / 4 - 65)
            if 275 <= t <= y2 - 150 and all(abs(t - u) > 80 for u in tops):
                tops.append(t)
    rows = []
    for t in sorted(tops):
        if skip and skip(t):
            continue                                   # read on an earlier look
        name = read_text(img, (1523, t + 15, 2221, t + 92)).strip()
        gold = re.sub(r"\D", "", read_text(img, (2140, t + 102, 2266, t + 151), digits="0123456789,"))   # digits
        # only read the comma in 4,570 as a 5 (45570), so every sale over 999 went in the log ten times too big
        qty = re.sub(r"\D", "", read_text(img, (1444, t + 102, 1517, t + 151)))
        when = sale_time(read_text(img, (2240, t + 45, 2406, t + 109)))
        if name and re.match(r"\d{4}-", when):
            rows.append({"item": name, "qty": int(qty) if qty and int(qty) < 1000 else 1,
                         "gold": int(gold) if gold else None, "when": when, "top": t})
    return rows


def sale_key(row):
    return "%s|%s|%s" % (row["when"], row["gold"], row["qty"])


def sale_keys(rows):
    """Keys for Sales Record rows, newest first. A buyer who takes several listings of one item at once leaves rows that
    read the same down to the second (21:36:58 had about 9 Potent Healing Elixirs at 73), so the second and later of
    them get their count on the end of the key."""
    keys, count = [], {}
    for r in rows:
        k = sale_key(r)
        count[k] = count.get(k, 0) + 1
        keys.append(k if count[k] == 1 else "%s|%d" % (k, count[k]))
    return keys


def sales_moved(before, after):
    """How many pixels the Sales Record rows moved up between two pictures: 0 when they did not move, None when the
    move was not found. Rows that read the same look the same too, so a run of them fits at every row's height; a wheel
    turn moves less than a row, so the fit within the first row's height is the one."""
    x1, y1, x2, y2 = SALES_ROWS
    a = cv2.cvtColor(before[y1:y2, x1:x2:2], cv2.COLOR_BGR2GRAY)
    b = cv2.cvtColor(after[y1:y2, x1:x2:2], cv2.COLOR_BGR2GRAY)
    if float(np.abs(a.astype(np.int16) - b).mean()) < 1:
        return 0
    fit = cv2.matchTemplate(a[:SALES_ROW_GAP + 280], b[:280], cv2.TM_SQDIFF_NORMED)[:, 0]    # after's top 280 px
    return int(fit.argmin()) if fit.min() < 0.05 else None


def sale_time(text):
    """"Oct 16, 2026 10:11:40 AM" as "2026-10-16 10:11:40", or the text as read when it does not parse."""
    import datetime
    m = re.search(r"([A-Za-z]{3})\w*\s*(\d{1,2}),?\s*(\d{4})\s*(\d{1,2})[:.](\d{2})[:.](\d{2})\s*([AP])", text, re.I)
    if m:
        try:
            d = datetime.datetime.strptime("%s %s %s %s:%s:%s %sM" % m.groups(), "%b %d %Y %I:%M:%S %p")
            return d.strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    return text.strip()


def warehouse_showing(img):
    def bright(box):
        x1, y1, x2, y2 = box
        return float(np.percentile(cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY), 98))
    return bright(WAREHOUSE_TAB) > bright(INVENTORY_TAB)


def claim_showing(img):
    return bool(re.search(r"claim", read_text(img, CLAIM_BOX), re.I))


_lock = None


def locked(gray, x, y):
    """True when the cell centred at (x, y) shows the chain-link mark of an item that cannot be traded."""
    global _lock
    if _lock is None:
        _lock = cv2.imread(LOCK_ICON, cv2.IMREAD_GRAYSCALE)
    return cv2.matchTemplate(gray[y + 20:y + 58, x - 56:x - 14], _lock, cv2.TM_CCOEFF_NORMED).max() > LOCK_MATCH


_skip = {}                                     # (page, row, column): (how the cell looked, why) for cells that would not list
_empty_pages = {}                              # warehouse page: when it was found with nothing to list
_dead_pages = {}                               # warehouse page: when its tab did not open (not bought yet, say, or the user's mouse)


def warehouse_page(img, dx=0, dy=0):
    """Index of the warehouse page in view (its chest is gold, the others grey), or None when that does not read. dx, dy
    move the chests, STORE_SHIFT for the Storage Box screen."""
    reds = []
    for x, y in PAGE_TABS:
        b = img[y + dy - 18:y + dy + 15, x + dx - 16:x + dx + 16].astype(np.int16)
        reds.append(float((b[:, :, 2] - b[:, :, 0]).mean()))
    best = max(range(len(reds)), key=reds.__getitem__)
    return best if reds[best] > 40 and sorted(reds)[-2] < 20 else None


_seen_page = [None]


def page_of(img):
    """The warehouse page in view, or the last one read when a tooltip covers the page tabs."""
    page = warehouse_page(img)
    if page is None:
        return _seen_page[0]
    _seen_page[0] = page
    return page


def page_open_to_list(i):
    now = time.time()
    return now - _dead_pages.get(i, 0) > DEAD_PAGE_RETRY and now - _empty_pages.get(i, 0) > PAGE_RESCAN


_first_tab = [0.0, False]                      # when SETTINGS was last read, and its Start at the first tab box


def start_first_tab():
    """Whether the Start at the first warehouse tab box is ticked (off unless the user ticks it: "add check box to start from
    the first warehouse tab and work backwards", 2026-11-01; going forward from it since 2026-12-03, see page_order),
    read again every few seconds."""
    if time.time() - _first_tab[0] > 3:
        _first_tab[:] = [time.time(), bool(read_json(SETTINGS, {}).get("first_tab", False))]
    return _first_tab[1]


def page_order():
    """The warehouse pages in the order they are worked: from the last back to the first, or with the box ticked from
    the first chest forward, 1 to 8, then the Gem Warehouse (page 9). Ticked it was 1, then 9, 8 and down to 2 until
    the user: "i check start from first warehouse tab and its going from last" (2026-12-03, after page 1 went to page 9 at
    09:18)."""
    n = len(PAGE_TABS)
    return list(range(n)) if start_first_tab() else list(reversed(range(n)))


def first_page():
    """The page to list from first: pages are worked right to left (user request, 2026-10-28, "go backwards in the tab list";
    first to last from 2026-10-22), so the rightmost one that may hold something. With Start at the first tab ticked,
    the first one in page_order."""
    for i in page_order():
        if page_open_to_list(i):
            return i
    return None


def next_page(page):
    """The page after this one in page_order (round to the start after the end) that may hold something to list, or
    None. Only moves on from a page it can read."""
    order = page_order()
    if page is None or page not in order:
        return None
    at = order.index(page)
    for step in range(1, len(order)):
        i = order[(at + step) % len(order)]
        if page_open_to_list(i):
            return i
    return None


CELL_IN = 32       # half the square looked at in a warehouse cell: inside the white border the game draws round the
                   # last cell clicked, which made a passed-over cell look new and an empty one look full


def cell_patch(gray, r, c):
    x, y = GRID_X[c], GRID_Y[r]
    return cv2.resize(gray[y - CELL_IN:y + CELL_IN, x - CELL_IN:x + CELL_IN], (16, 16), interpolation=cv2.INTER_AREA).astype(np.float32)


STAY_SKIPPED = ("never list", "relist first", "no dialog", "did not go up", "wearable", "holy", "favorite", "legendary", "epic", "excellent", "queued")   # held by place alone: hover, the
                                                # click border and the grayed picture the game leaves in an emptied cell
                                                # change how these look (the wearable rings were all opened again on
                                                # each refill, 2026-10-24)
STAY_FOR = 20 * 60                              # after which a cell held by place is tried once more
NO_MARKET_RECHECK = 2 * 3600                    # an item nobody else was selling is looked at again after this long


# the user (2026-12-06): "make it skip those, it doesn't need to mouseover or click on them, it waistes too much time".
# Locked (greyed, chain-marked) cells were already passed over from the page picture; what took the time was every
# item kept by a box (each hovered for 2 s) and every one the game will not open a dialog for (the chests, 9 s each),
# all looked at again after each restart, as the cells passed over lived only in memory. They are kept in SKIPPED
# now, for a day. A change to the window's keep and sell boxes sends the kept ones back for a fresh look (they stayed
# passed over while they looked the same, so ticking Sell legendary items left the legendary ones unlisted)
SKIPPED = os.path.join(HERE, "lister_skipped.json")
SKIP_ITEM = ("no dialog",)                     # passed over for the item alone, whatever the boxes say
SKIP_BOXES = ("never list", "jar", "wearable", "holy", "favorite", "legendary", "epic", "excellent", "kept gem")
SKIP_KEEP_FOR = 24 * 3600
_skip_mark = [None]                            # the boxes the cells in _skip were passed over under


def boxes_mark():
    """The window's keep and sell boxes as one string, to tell when one has changed."""
    return json.dumps({k: v for k, v in read_json(SETTINGS, {}).items() if k not in ("first_tab",)}, sort_keys=True)


def check_skipped():
    """Read SKIPPED once, and send cells passed over by a box back for a fresh look when the boxes have changed."""
    mark = boxes_mark()
    if _skip_mark[0] is None:
        got = read_json(SKIPPED, {})
        same = got.get("boxes") == mark
        for page, r, c, why, when, patch in got.get("cells", []):
            if time.time() - when < SKIP_KEEP_FOR and (why in SKIP_ITEM or same) and (page, r, c) not in _skip:
                _skip[(page, r, c)] = (np.array(patch, np.float32), why, when)
    elif mark != _skip_mark[0]:
        for cell in [k for k, v in _skip.items() if v[1] in SKIP_BOXES]:
            del _skip[cell]
    _skip_mark[0] = mark


def save_skipped():
    write_json(SKIPPED, {"boxes": _skip_mark[0] or boxes_mark(),
                         "cells": [[page, r, c, why, round(when), patch.round(1).tolist()]
                                   for (page, r, c), (patch, why, when) in _skip.items() if why in SKIP_ITEM + SKIP_BOXES]})


def skip_cell(img, r, c, why):
    """Pass over this cell for as long as the same item sits in it."""
    patch = cell_patch(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), r, c)
    _skip[(page_of(img), r, c)] = (patch, why, time.time())
    if why in SKIP_ITEM + SKIP_BOXES:
        save_skipped()


_kept = []                                     # [(item, look)] from KEPT_LOOKS, read once


def cell_look(img, r, c):
    """The whole picture in a cell, in colour: the picture tells a kept item from others of its rarity, which share
    the background (the user: "elixirs have this green icon", but a green shield and a green tool have it too)."""
    x, y = GRID_X[c], GRID_Y[r]
    return cv2.resize(img[y - CELL_IN:y + CELL_IN, x - CELL_IN:x + CELL_IN], (16, 16), interpolation=cv2.INTER_AREA).astype(np.float32)


def kept_looks():
    if not _kept:
        _kept.extend((k["item"], np.array(k["look"], np.float32)) for k in read_json(KEPT_LOOKS, []))
        _kept.append(("", None))               # read, even when empty
    # one the user no longer keeps is passed by (elixirs, while the Sell elixirs box is ticked) but stays noted for when
    # they keeps it again
    return [k for k in _kept if k[1] is not None and never_list(k[0])]


def looks_kept(img, r, c):
    """The item the user keeps that this cell looks like, or None."""
    look = cell_look(img, r, c)
    for item, was in kept_looks():
        if float(np.abs(look - was).mean()) < KEPT_MATCH:
            return item
    return None


def remember_kept(img, r, c, item):
    """Note how an item the user keeps looks, so cells that look the same are passed over without opening them."""
    if looks_kept(img, r, c):
        return
    look = cell_look(img, r, c)
    _kept.append((item, look))
    write_json(KEPT_LOOKS, [{"item": i, "look": l.round(1).tolist()} for i, l in _kept if l is not None])


def holds_item(gray, r, c):
    """Whether a warehouse cell holds an item that can be listed: one that went up leaves it dark, or grayed (locked)."""
    x, y = GRID_X[c], GRID_Y[r]
    return np.percentile(gray[y - CELL_IN:y + CELL_IN, x - CELL_IN:x + CELL_IN], 95) > SELLABLE_P95 and not locked(gray, x, y)


GRAY_TOP = (50, 42)                             # the strip of a warehouse cell above its item, rows above the centre
GRAY_TOP_COLOUR, GRAY_TOP_BRIGHT = 15, 30       # gray: colour 0, brightness 14 there; tinted cells colour 74 and up


def gray_cell(img, r, c):
    """Whether this warehouse cell has the gray background the user sells to the shop ("make it sell to shop these gray
    items as well", gray_items.png): nearly colourless and dark round the item, white smoke in the bottom-left corner.
    Every other rarity is tinted (colour 20 and up round the item, the lighter gray of the potions included), and a
    locked or empty cell is no item to sell. Measured from the user's eight: colour 3 to 4, brightness 23, smoke 36 to 40.
    Gems are gray too, and are never sold to the shop for it (user request, 2026-12-27): the callers leave them out."""
    x, y = GRID_X[c], GRID_Y[r]
    hsv = cv2.cvtColor(img[y - 40:y + 40, x - 38:x + 38], cv2.COLOR_BGR2HSV).astype(np.float32)
    ring = np.ones(hsv.shape[:2], bool)
    ring[12:68, 12:64] = False                 # round the item, not on it
    corner = hsv[56:78, 2:22]
    if (hsv[ring][:, 1].mean() < GRAY_COLOUR and 16 <= hsv[ring][:, 2].mean() <= 32
            and np.percentile(corner[..., 2], 90) >= 28 and corner[..., 1].mean() < GRAY_COLOUR):
        return True
    # a big item spills over that ring: a Charred Tarred Rope (brown, filling its cell) was listed at 33 on 2026-12-08
    # (the user: "gray items not sold to the shop but listed in ah, first item is gray, normal"). The strip of the cell above
    # the item is clear of it: saturation 0 on the user's eight, 74 and up on every gold, purple, blue and red cell of
    # warehouse_grayed.png and gray_listed_rope.png (medians, so an item reaching into it does not count)
    top = cv2.cvtColor(img[y - GRAY_TOP[0]:y - GRAY_TOP[1], x - 38:x + 38], cv2.COLOR_BGR2HSV).reshape(-1, 3)
    return float(np.median(top[:, 1])) <= GRAY_TOP_COLOUR and float(np.median(top[:, 2])) <= GRAY_TOP_BRIGHT


def red_x(img, r, c):
    """Whether the game draws its big red X over this warehouse cell: gear the character cannot wear. Measured on the user's
    picture and the saved ones: the X is 200 to 265 bright red pixels lying along two diagonals (0.72 to 0.76 of them
    within 5 px); a red Onyx is 1,000 and more in a block (0.19 to 0.32), a fire skull 50 to 90."""
    x, y = GRID_X[c], GRID_Y[r]
    p = img[y - 45:y + 45, x - 42:x + 42].astype(np.int16)
    b, g, red = p[..., 0], p[..., 1], p[..., 2]
    ys, xs = np.nonzero((red > 150) & (red - g > 100) & (red - b > 100))
    if not 150 <= len(xs) <= 450:
        return False
    return float((np.abs(np.abs(xs - xs.mean()) - np.abs(ys - ys.mean())) <= 5).mean()) >= 0.6


# the hue round the item of each tinted rarity (OpenCV's 0 to 180), measured 2026-11-22 on no_dialog.jpg and the user's two
# Storage Box pictures: gold (Legendary) 11 to 15, purple (Epic) 132 to 145, blue (Excellent) 102 to 103, green (Rare,
# the user 2026-12-08) 63 to 74, and 51 to 52 behind a green item's row on the Sell tab. The orange and red of some materials
# (6 and 7) is none of these
CELL_COLOURS = {"gold": (9, 22), "green": (40, 85), "blue": (95, 112), "purple": (125, 155)}


def cell_colour(img, r, c):
    """The rarity colour of this warehouse cell's background ("gold", "purple", "blue", "green"), or None for gray and
    anything else. Read as gray_cell does, round the item and not on it: the middle hue of the strongly coloured pixels,
    when there are enough (63 to 99 percent of the ring on unbound gear, 27 on a bound purple helmet, 16 on gray)."""
    x, y = GRID_X[c], GRID_Y[r]
    hsv = cv2.cvtColor(img[y - 40:y + 40, x - 38:x + 38], cv2.COLOR_BGR2HSV)
    ring = np.ones(hsv.shape[:2], bool)
    ring[12:68, 12:64] = False
    px = hsv[ring]
    tinted = px[px[:, 1] > 60]
    if len(tinted) < 0.2 * len(px):
        return None
    hue = float(np.median(tinted[:, 0]))
    return next((k for k, (lo, hi) in CELL_COLOURS.items() if lo <= hue <= hi), None)


def is_gear(name):
    """Whether this name is of gear: its last word names a slot or a weapon, one letter off at most in a long word. The
    reader at times takes g and s for c (Ctarcazino Rinc), so the words are compared with those three as one letter."""
    import difflib
    fold = str.maketrans("gs", "cc")
    words = [w.translate(fold) for w in re.findall(r"[a-z]+", name.lower())]
    gear = {g.translate(fold) for g in GEAR_WORDS}
    if not words or any(w in {n.translate(fold) for n in NOT_GEAR} for w in words):
        return False
    last = words[-1]
    return last in gear or (len(last) >= 6 and any(
        len(g) >= 6 and difflib.SequenceMatcher(None, last, g).ratio() >= 0.85 for g in gear))


def jewelry(name):
    """None when this name is not of jewelry, else whether kept: a word of JEWELRY_KEEP in its name, a letter or
    two off in these long words, with g and s read as c as in is_gear."""
    import difflib
    fold = str.maketrans("gs", "cc")
    words = [w.translate(fold) for w in re.findall(r"[a-z]+", name.lower())]
    if not is_gear(name):
        return None
    last, jewels = words[-1], {j.translate(fold) for j in JEWELRY_WORDS}
    if last not in jewels and not (len(last) >= 6 and any(
            len(j) >= 6 and difflib.SequenceMatcher(None, last, j).ratio() >= 0.85 for j in jewels)):
        return None
    return any(difflib.SequenceMatcher(None, w, k.translate(fold)).ratio() >= 0.8 for w in words[:-1] for k in JEWELRY_KEEP)


def sellable_cells(img, skip=()):
    check_skipped()
    cells = []
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    page = page_of(img)
    for r, y in enumerate(GRID_Y):
        for c, x in enumerate(GRID_X):
            if (page, r, c) in skip:
                continue
            full = holds_item(gray, r, c)
            patch = cell_patch(gray, r, c)
            if (page, r, c) in _skip:
                was, why, when = _skip[(page, r, c)]
                if why == "relist first" and not _holding[0]:
                    pass                               # slots to spare: a held item may go up meanwhile, still noted
                elif why == "no market" and time.time() - when >= NO_MARKET_RECHECK:
                    del _skip[(page, r, c)]            # someone may be selling one by now
                elif why == "queued" and time.time() - when >= STAY_FOR:
                    del _skip[(page, r, c)]            # the game has put it up by now, so what is there is another item
                    # or the same one back from a delist (two peridots taken off at 11:51 sat unlisted in their old
                    # cells, held by their look, 2026-10-24)
                elif (why in STAY_SKIPPED and time.time() - when < STAY_FOR) or float(np.abs(patch - was).mean()) < 10:
                    continue
                else:
                    del _skip[(page, r, c)]            # a different item is there now
            # a cell is passed over unopened only when its whole picture is close to one you keep, never by the look
            # cell_patch takes: items of one rarity share a background and all look alike that way (a kept Arcane
            # Elixir Catalyst hid the Crusader Leather Armors, Crusader Hood, Enlightenment Pants, Magica Hammer and Yew
            # Longbow for over an hour)
            if full and not looks_kept(img, r, c):
                cells.append((r, c))
    return cells


def new_price(p, cut=None):
    return max(1, int(p * (1 - (CUT if cut is None else cut))))


# ------------------------------------------------------------------ status and sales log
_status = {}


def write_json(path, data):
    """Write through a temporary file so a reader never sees half a file."""
    tmp = "%s.%d.tmp" % (path, os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        for _ in range(10):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:                     # the overlay or the window is reading it this moment
                time.sleep(0.02)
    except OSError:
        pass


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def status(state, text, wait=None, **more):
    """Tell the overlay and the window what the lister is doing. wait: seconds until the next check."""
    _status.update(more)
    _status.update(state=state, text=text, next=time.time() + wait if wait else None, pid=os.getpid(), at=time.time())
    write_json(STATUS, _status)


def log_sale(event, item="", qty="", suggested="", price="", gold="", when=None):
    """One row of sales_log.csv: listed, sold, not sold or claimed. when: the time it happened, if not now."""
    import csv
    new = not os.path.exists(SALES)
    try:
        with open(SALES, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time", "event", "item", "quantity", "suggested price", "listed price", "gold"])
            w.writerow([when or time.strftime("%Y-%m-%d %H:%M:%S"), event, item, qty, suggested, price, gold])
    except OSError as e:
        print("could not write the sales log: %s" % e)


def sales_today():
    """(items sold today, gold from them) from the sales log."""
    import csv
    n = gold = 0
    today = time.strftime("%Y-%m-%d")
    try:
        with open(SALES, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row["time"].startswith(today) and row["event"] == "sold":
                    n += int(row["quantity"] or 1)
                    gold += int(row["gold"] or 0)
    except (OSError, ValueError, KeyError):
        pass
    return n, gold


# ------------------------------------------------------------------ the loop
def wait_for(game, test, seconds):
    end = time.time() + seconds
    while time.time() < end:
        if test(game.grab()):
            return True
        time.sleep(0.05)
    return False


def in_front(game):
    import win32gui
    return win32gui.GetForegroundWindow() == game.rect["hwnd"]


def idle(seconds, until=None):
    """Wait, but wake early when the stop button or F12 is used, or when until() turns true."""
    end = time.time() + seconds
    while time.time() < end and not stop_pressed():
        if until and until():
            return
        time.sleep(0.25)


def wait(seconds, state, text, until=None):
    status(state, text, seconds)
    idle(seconds, until)


def sale_boxes(game):
    img = game.grab()
    return [cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY).astype(np.int16) for x1, y1, x2, y2 in (CLAIM_BOX, COUNT_BOX)]


def watch(game, seconds, state, text, until=None):
    """wait() while the list is full, but look at the Claim button and the "List for Sale 15/15" count every SALE_LOOK
    seconds and return as soon as either changes. Comparing pixels takes 0.06 s; reading the text would hold the
    graphics card the game is using."""
    before = sale_boxes(game)
    status(state, text)
    end = time.time() + seconds
    while time.time() < end and not stop_pressed():
        idle(min(SALE_LOOK, end - time.time()), until)
        if stop_pressed() or (until and until()):
            return
        if any(int((np.abs(a - b) > 40).sum()) > SALE_CHANGE for a, b in zip(before, sale_boxes(game))):
            return


def fmt(count):
    return "%d/%d" % count if count else "?"


def take_front_when_quiet(game, why):
    """Bring the game forward once nobody has used the mouse or keyboard for QUIET seconds. True when it is in front."""
    status("quiet", "brings the game forward once the mouse and keyboard are still")
    while not stop_pressed() and not in_front(game):
        if quiet_for() >= QUIET:
            print("bringing the game forward (%s)" % why)
            return take_front(game)
        time.sleep(0.25)
    return in_front(game)


_pause_taking = False                          # it took the front and the auction house was closed: leave the game be
_covered_until = 0                             # do not take the front just to look behind another window before this


def peek(img):
    """Read the game while it is not in front: "idle" (nothing to do), "work", "dialog" (a list dialog left open), or
    "unknown" (no Sell tab in view)."""
    if re.search(r"list.*sale|purchase", read_text(img, TITLE_BOX), re.I):    # a list or a Purchase dialog left open
        return "dialog"
    if not auction_showing(img) or not sell_tab_showing(img):
        return "unknown"
    if (CLAIM_SALES and claim_showing(img)) or _record_due or expiry_due():
        return "work"
    if time.time() >= _stale_due[0]:           # a full list with no sales let listings sit 20 minutes and more unsold
        return "stale"                          # (2026-10-24), past the user's STALE_AFTER
    count = listed_count(img)
    if count and count[0] >= count[1]:
        return "idle"
    if warehouse_showing(img) and not sellable_cells(img) and next_page(warehouse_page(img)) is None:
        return "idle"                                  # free slots, but nothing to list on any warehouse page
    return "work"


def from_background(game):
    """The game is not in front: watch it from behind and take the front when there is work and nobody is busy."""
    global _pause_taking, _covered_until
    back = lambda: in_front(game)
    img = game.grab()
    look = peek(img)
    if look == "idle":
        _pause_taking = False
        count = listed_count(img)
        watch(game, CHECK_EVERY, "watching", "list %s, watching from the background every second" % fmt(count), back)
        return
    if look == "unknown" and _pause_taking:
        wait(CHECK_EVERY, "background", "the auction house was closed, waiting for it to be opened", back)
        return
    if look == "dialog" and time.time() < _covered_until:     # tried and it would not close: try again now and then
        wait(min(CHECK_EVERY, _covered_until - time.time()), "background", "a list dialog is open, closing it soon", back)
        return
    if look == "unknown" and time.time() < _covered_until:
        wait(min(CHECK_EVERY, _covered_until - time.time()), "background", "another window covers the game", back)
        return
    if look in ("unknown", "dialog"):
        _covered_until = time.time() + COVERED_EVERY
    if look == "dialog":
        _pause_taking = False
    if not take_front_when_quiet(game, {"work": "something sold or a slot is free", "dialog": "to close a list dialog left "
                                        "open", "stale": "listings are due to go up again for less"}.get(
                                            look, "to look behind the window covering it")):
        if not stop_pressed() and not in_front(game):
            print("could not bring the game forward")
            wait(CHECK_EVERY, "background", "could not bring the game forward", back)


_delist = 0                                    # listings the running job still has to take off
_record_due = False                            # something was claimed and the Trading Record has not been read since


_unclaimed = 0                                 # gold waiting to be claimed when last seen, while the user does the claiming


def sale_seen():
    """Something sold: read the Trading Record next, and an item with a gem may fit in the slot it freed."""
    global _record_due
    _record_due = RECORD_SALES
    for cell in [k for k, v in _skip.items() if v[1] == "slots"]:
        del _skip[cell]
        _empty_pages.pop(cell[0], None)


def claim(game, img):
    gold = retrievable(img)
    print("something sold (%s gold to claim), claiming it" % ("{:,}".format(gold) if gold else "?"))
    status("working", "claiming a sale")
    click(*game.to_screen(*CLAIM_CLICK))
    park(game)
    if wait_for(game, lambda i: not claim_showing(i), 2.0):
        log_sale("claimed", gold=gold or "")
        sale_seen()


def note_unclaimed(img):
    """With CLAIM_SALES off: True when there is new gold waiting to be claimed (a sale). The Claim button is the user's."""
    global _unclaimed
    if not claim_showing(img):
        _unclaimed = 0                                 # the user claimed it
        return False
    gold = retrievable(img)
    if not gold or gold <= _unclaimed:                 # an unreadable amount must not set off a Trading Record read each pass
        return False
    print("something sold (%s gold waiting, left for you to claim)" % "{:,}".format(gold))
    _unclaimed = gold
    sale_seen()
    return True


def back_to_sell(game):
    """The Sell tab with the Warehouse in view: the game opens Sell on the Inventory, and the items to list are in the
    Warehouse."""
    click(*game.to_screen(*SELL_TAB_CLICK))
    park(game)
    if wait_for(game, sell_tab_showing, 2.0) and not warehouse_showing(game.grab()):
        click(*game.to_screen(*WAREHOUSE_CLICK))
        park(game)
        wait_for(game, warehouse_showing, 2.0)
    grid_settled(game)


def open_page(game, i):
    """Click warehouse page tab i and wait for its grid to draw. True when it opened, False when the tab did not light
    up, None when something else opened over the auction house and would not close (stop then)."""
    def panel(img):
        x1, y1, x2, y2 = LISTED_PANEL
        return cv2.resize(cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY), (139, 108)).astype(np.int16)
    before = panel(game.grab())
    click(*game.to_screen(*PAGE_TABS[i]))
    park(game)
    if wait_for(game, lambda img: warehouse_page(img) == i, 2.0):
        grid_settled(game)
        return True
    after = game.grab()
    if auction_showing(after) and float(np.abs(panel(after) - before).mean()) < 8:
        return False
    print("  something opened over the auction house after that click, closing it with Esc")
    tap("esc")
    if wait_for(game, lambda img: auction_showing(img) and float(np.abs(panel(img) - before).mean()) < 8, 2.0):
        return False
    print("  it did not close, stopping")
    return None


def grid_settled(game, seconds=2.0, dx=0, dy=0):
    """Wait until the warehouse grid stops changing. Right after a tab switch it is still being drawn, and a cell read
    then can look sellable when it is not."""
    x1, y1, x2, y2 = GRID_X[0] + dx - 45, GRID_Y[0] + dy - 45, GRID_X[-1] + dx + 45, GRID_Y[-1] + dy + 45
    last, end = None, time.time() + seconds
    while time.time() < end:
        now = cv2.cvtColor(game.grab()[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY).astype(np.int16)
        if last is not None and float(np.abs(now - last).mean()) < 1:
            return True
        last = now
        time.sleep(0.15)
    return False


def wheel(game, x, y, notches):
    """Turn the mouse wheel over (x, y) of the game. Negative scrolls down."""
    import win32api
    sx, sy = game.to_screen(x, y)
    move(sx, sy)
    time.sleep(0.1)
    cx, cy = win32api.GetCursorPos()
    if abs(cx - sx) > 3 or abs(cy - sy) > 3:
        if user_touched():
            raise Disturbed()
        raise InputBlocked("the cursor went to (%d, %d) instead of (%d, %d)" % (cx, cy, sx, sy))
    guard()
    inp = Input(type=0)
    inp.mi.flags = 0x0800                                      # wheel
    inp.mi.data = (notches * 120) & 0xFFFFFFFF
    send(inp)


def match_listing(sale):
    """The lister's own listing this sale came from, taken out of LISTINGS, or {} for an item listed by hand."""
    import difflib
    listings = read_json(LISTINGS, [])
    try:
        sold_at = time.mktime(time.strptime(sale["when"], "%Y-%m-%d %H:%M:%S"))
    except (KeyError, ValueError):
        sold_at = time.time()
    best, pick = 0, None
    for i, mine in enumerate(listings):
        if sold_at < mine["at"] - 60:
            continue                                   # it sold before this listing was made
        name = difflib.SequenceMatcher(None, mine["item"].lower(), sale["item"].lower()).ratio()
        if sale["gold"] and mine.get("price"):
            expect = mine["price"] * sale["qty"] * (1 - FEE)
            if abs(sale["gold"] - expect) > max(2, expect * 0.01):
                continue                               # a different price: not this listing
            score = 1 + name if name >= 0.35 or mine["item"] == "unknown item" else 0
        else:
            score = name if name >= 0.75 else 0        # the gold did not read: the name has to be close
        if score > best:                               # ties go to the older listing
            best, pick = score, i
    if pick is None:
        return {}
    mine = listings.pop(pick)
    if mine.get("qty", 1) > sale["qty"]:       # part of a stack sold: the rest is still up
        listings.insert(pick, dict(mine, qty=mine["qty"] - sale["qty"]))
    write_json(LISTINGS, listings)
    return mine


def drop_listing(item, price):
    """Take a listing the lister made out of LISTINGS once it is delisted, so it is not logged as not sold later. The
    listing taken out, or {} when none matched."""
    import difflib
    listings = read_json(LISTINGS, [])
    # a stack's row can show the whole stack's price
    scores = [(difflib.SequenceMatcher(None, m["item"].lower(), item.lower()).ratio(), i) for i, m in enumerate(listings)
              if price is None or price in (m.get("price"), (m.get("price") or 0) * m.get("qty", 1))]
    if scores and max(scores)[0] >= 0.35:
        mine = listings.pop(max(scores)[1])
        write_json(LISTINGS, listings)
        return mine
    return {}


def attention_showing(img):
    return bool(re.search(r"attent", read_text(img, ATTENTION_BOX), re.I))


def row_listing(img, by):
    """(item, price) of the listing row whose Delist button is centred at height by."""
    name_box = (LISTED_NAME_BOX[0], by - 78, LISTED_NAME_BOX[2], by - 3)
    # the price is the digits right of the gold coin, found by its colour: a box fixed for three digits read 1,350 as
    # 350, and four listings taken off at 13:04 on 2026-10-22 lost their thousands that way
    hsv = cv2.cvtColor(img[by - 13:by + 42, LISTED_COIN_FROM:LISTED_PRICE_BOX[2]], cv2.COLOR_BGR2HSV)
    coin = np.where(((hsv[..., 0] >= 10) & (hsv[..., 0] <= 35) & (hsv[..., 1] > 90) & (hsv[..., 2] > 110)).sum(axis=0) >= 3)[0]
    # the digits pass for gold too, so the coin is only the first run of gold columns (25 px wide, the digits start 9 px
    # after it). Taking every gold column put the crop right of the digits: every listing read "at None" from about
    # 2026-11-11, so delisted items were not listed again for less and waited for the 30 minute warehouse look
    gap = np.where(np.diff(coin) > 3)[0]
    if len(gap):
        coin = coin[:gap[0] + 1]
    left = LISTED_COIN_FROM + int(coin.max()) + 6 if len(coin) else LISTED_PRICE_BOX[0]
    if left > LISTED_PRICE_BOX[2] - 30:        # gold to the edge, no coin as such: an empty crop stopped the job at
        left = LISTED_PRICE_BOX[0]             # 12:50:52 on 2026-10-25, 15 seconds after the user started it
    crop = cv2.resize(cv2.cvtColor(img[by - 13:by + 42, left:LISTED_PRICE_BOX[2]], cv2.COLOR_BGR2GRAY), None, fx=2, fy=2,
                      interpolation=cv2.INTER_CUBIC)
    # left to right: the reader can split "1,190" in two and hand the pieces back as "190 1"
    pieces = sorted(reader().readtext(crop, detail=1, allowlist="0123456789,"), key=lambda p: min(q[0] for q in p[0]))
    digits = re.sub(r"\D", "", "".join(t for _, t, c in pieces if c > 0.2))
    return read_text(img, name_box).strip() or "unknown item", int(digits) if digits else None


def delist_row(game, img, at=None, relist=True):
    """Take a listing off the auction house, the top one unless at is its Delist button, confirming that the deposit
    is lost. True when the count went down. Its price goes in RELIST so the listing step can list it again from that
    price instead of the average; not with relist False (a green one, which goes to the shop instead)."""
    count = listed_count(img)
    item, price = row_listing(img, at[1] if at else LISTED_NAME_BOX[3] + 3)

    def fewer(i):
        now = listed_count(i)
        return bool(now and count and now[0] < count[0])
    for attempt in range(2):                   # the game can drop a click made just after the last question closed
        click(*game.to_screen(*(at or DELIST_CLICK)))
        park(game)
        if wait_for(game, attention_showing, 2.0):
            click(*game.to_screen(*CONFIRM_CLICK))
            park(game)
            break
        if fewer(game.grab()):                 # off without a question (a listing that timed out may go so): a second
            break                              # click here would take off the row that moved up into its place
        time.sleep(0.5)
    gone = wait_for(game, fewer, 3.0)
    img = game.grab()
    if not gone:
        # once more on the settled screen: with the graphics card full one read can outlast the wait, and two delists
        # that worked (2026-10-21 16:13 and 16:35, the count down in delist.jpg) were called failed
        gone = fewer(img)
    cv2.imwrite(os.path.join(HERE, "delist.jpg"), img)
    if not gone:
        return False
    log_sale("delisted", item, "", "", price or "")
    mine = drop_listing(item, price)
    if price and mine.get("price"):
        price = mine["price"]                  # one unit's, when the row showed a whole stack's
    if relist and price and not never_list(item) and not jar_kept(item):   # one you keep, or a jar,
        # does not go back up, so no slot is held for it
        write_json(RELIST, read_json(RELIST, []) + [[item, price, time.time(), mine.get("average")]])
    _empty_pages.clear()                       # it comes back to the warehouse: look at every page again, also when its
    # price did not read (on 2026-11-19 nine items taken off at 11:47 sat in the warehouse for the 30 minute look)
    print("  delisted %s at %s" % (item, price))
    return True


_delist_look = []
_stale_due = [0.0]                             # when to look for listings up STALE_AFTER next


def listing_rows(img):
    """Centres of the Delist buttons of the listings in full view, top to bottom. Found rather than counted, as the
    list sits 18 px lower while Claim shows."""
    if not _delist_look:
        _delist_look.append(cv2.imread(DELIST_BUTTON, cv2.IMREAD_GRAYSCALE))
    look = _delist_look[0]
    x1, y1, x2, y2 = ROWS_X[0], LISTED_PANEL[1], ROWS_X[1], LISTED_PANEL[3]
    res = cv2.matchTemplate(cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY), look, cv2.TM_CCOEFF_NORMED)
    rows = []
    while True:
        _, v, _, (x, y) = cv2.minMaxLoc(res)
        if v < 0.6:
            break
        res[max(0, y - 80):y + 80, :] = -1
        bx, by = x1 + x + look.shape[1] // 2, y1 + y + look.shape[0] // 2
        if by - 78 >= y1 and by + 42 <= y2:      # its name, time and price are in view too
            rows.append((bx, by))
    return sorted(rows, key=lambda r: r[1])


def minutes_left(img, bx, by):
    """The time a listing has left ("23h 16m") in minutes, or None when it does not read cleanly."""
    text = read_text(img, (bx - 12, by - 75, bx + 110, by - 26))
    m = re.search(r"(\d+)\s*h\s*(\d+)\s*m", text) or re.search(r"^\D*()(\d+)\s*m", text)
    if not m or int(m.group(1) or 0) >= LISTING_HOURS or int(m.group(2)) >= 60:
        return None
    return int(m.group(1) or 0) * 60 + int(m.group(2))


def timed_out(img, bx, by):
    """Whether the listing row whose Delist button is centred at (bx, by) reads "Transaction timed out." where its time
    left goes: its time ran out and it holds a slot until it is taken off (Emissary Mask and Venomfang Dagger sat so,
    read as "time left not read", from 2026-11-19 11:39 on; the user's picture of 13:23)."""
    text = read_text(img, (bx - 85, by - 75, bx + 150, by - 26)).lower()
    return bool(re.search(r"tim\w*\s*\w*\s*out|timed", text))


def queued_row(img, price):
    """Whether a row of the list reads "Queued" at this price. The game holds some listings back for a while (three
    peridots priced under the market's lowest, 2026-10-24 11:37): the row says Queued where the time left goes, the
    count stays put and the item still shows in the warehouse, then it goes up timed from when List was pressed."""
    return any("queued" in read_text(img, (bx - 12, by - 75, bx + 110, by - 26)).lower() and row_listing(img, by)[1] == price
               for bx, by in listing_rows(img))


def at_floor(item, price):
    """Whether this listing went up at the game's minimum or at what a vendor pays, so listing it again could not lower
    its price."""
    import difflib

    def alike(a, b):
        return max(difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio(),
                   difflib.SequenceMatcher(None, a.lower().translate(LOOK_ALIKE), b.lower().translate(LOOK_ALIKE)).ratio())
    # a stack's row shows the whole stack's price and FLOOR holds one unit's: Fine Wood x2 at its floor of 117 read 234,
    # so it was taken off and listed at 117 again, losing the deposit (13:43 on 2026-11-19). Part of a stack can sell:
    # Charred Dragonslayer's Banner x3 at 375 read 750 at 19:27 on 2026-11-20, so any whole number of units counts
    units = {price} | {m["price"] for m in read_json(LISTINGS, []) if price and m.get("price") and m.get("qty", 1) > 1
                       and price % m["price"] == 0 and price // m["price"] <= m["qty"] and alike(m["item"], item) >= 0.6}
    return bool(price) and any(p in units and alike(i, item) >= 0.6 and not swapped(i, item) for i, p in read_json(FLOOR, []))


def panel_look(img):
    x1, y1, x2, y2 = LISTED_PANEL
    return cv2.resize(cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY), (139, 108)).astype(np.int16)


# user request, 2026-11-27: "dont delist items that the lister is not suppose to list, im listing them myself". Only a listing
# the lister put up itself comes off: on 2026-11-26 22:31 and 2026-11-27 08:03 rows such as Bloodwrath General Bracers
# at 615 and Pants at 624 came off, which the lister had listed at 364 and 381. The sales log holds every listing the
# lister made, so a row is the lister's when one went up in the last OWN_WITHIN at the row's price (or a whole stack of
# them at it) under a name close to the row's (OWN_NAME, as at_floor reads names). A row whose price did not read is
# left up, as are the items the user keeps (never_list), whoever listed them
OWN_WITHIN = (LISTING_HOURS + 1) * 3600
OWN_WITHIN_TIMED_OUT = 7 * 24 * 3600            # a timed out row has sat on after its 24 hours, how long is not shown
OWN_NAME = 0.5
# A listing of the lister's can show in the game at another price than the one typed and read back in the field
# (Emissary Gauntlets listed at 333 at 13:47 on 2026-12-03 showed 264 with 16h 55m left at 20:52, Eagle God Armor at 1110
# at 18:15 showed 697), so it passed for the user's and was never put up again for less. The time left on the row dates it:
# one listed within OWN_TIME of a listing the lister made under a close name (OWN_NAME_TIMED) is the lister's too
OWN_TIME = 180
OWN_NAME_TIMED = 0.75
_hand_noted = set()                              # the rows already said to be the user's this run, so each is said once
# A listing that went up under every other seller's price (or with nobody else selling one) stays up past STALE_AFTER:
# taking it off to list again for less only raced its own price down (user request, 2026-12-11: "it should stop dropping"). Every
# CHEAPEST_RECHECK it comes off so the list dialog shows the market again, and it goes back up under the current lowest
# by the user's margin: the same price while the market has not moved, lower once someone undercuts it, higher once the
# cheaper ones have sold
CHEAPEST_RECHECK = 2 * 3600
_cheapest_noted = set()


def cheapest_listing(item, price):
    """The other sellers' lowest price when this listing of the lister's went up (0 for nobody else), when the listing
    was under it, else None. Matched in LISTINGS as drop_listing matches."""
    import difflib
    scores = [(difflib.SequenceMatcher(None, m["item"].lower(), item.lower()).ratio(), m) for m in read_json(LISTINGS, [])
              if price in (m.get("price"), (m.get("price") or 0) * m.get("qty", 1))]
    if not scores or max(scores, key=lambda t: t[0])[0] < 0.35:
        return None
    m = max(scores, key=lambda t: t[0])[1]
    market = m.get("market")
    if market is None or not m.get("price") or (market and m["price"] >= market):
        return None
    return market


def lister_listings(within):
    """[(item, quantity, price, when)] of the listings the lister made in the last within seconds, off sales_log.csv."""
    import csv
    since, made = time.time() - within, []
    try:
        with open(SALES, newline="", encoding="utf-8") as f:
            for row in csv.reader(f):
                if len(row) < 6 or row[1] != "listed" or not row[5].isdigit():
                    continue
                try:
                    when = time.mktime(time.strptime(row[0], "%Y-%m-%d %H:%M:%S"))
                except ValueError:
                    continue
                if when >= since:
                    made.append((row[2], int(row[3]) if row[3].isdigit() else 1, int(row[5]), when))
    except OSError as e:
        print("  could not read the sales log (%s): every listing is taken for yours and left up" % e)
    return made


def own_listing(item, price, made, listed_at=None):
    """Whether the listing row (item, price) is one the lister put up, among made (lister_listings): at its price, or
    put up at listed_at (when the row's time left says it was listed) give or take OWN_TIME."""
    import difflib
    for name, qty, each, when in made:
        a, b = name.lower(), item.lower()
        alike = max(difflib.SequenceMatcher(None, a, b).ratio(),
                    difflib.SequenceMatcher(None, a.translate(LOOK_ALIKE), b.translate(LOOK_ALIKE)).ratio())
        if price and not (price % each or not 1 <= price // each <= max(1, qty)) and alike >= OWN_NAME:
            return True
        if listed_at and abs(when - listed_at) <= OWN_TIME and alike >= OWN_NAME_TIMED:
            return True
    return False


def stale_listings(game):
    """Take off the listings that have been up STALE_AFTER without selling, so the listing step puts them up again 10
    percent cheaper (the user). Every row is read, as a new listing takes the place of one that sold rather than going to
    the bottom. One at the game's minimum or the vendor floor stays up, as listing it again would only lose the
    deposit. Only the lister's own listings come off (own_listing): what the user listed by hand, and any item the user keeps
    (never_list), stays up (user request, 2026-11-27) until it times out. A row that reads "Transaction timed out." sells no
    more and only holds a slot, so it comes off whoever listed it (user request, 2026-12-14: "make it delist transactions that
    have timed out", with four of them in timed_out_rows.png); one the user listed goes back to the warehouse with no price
    to go back up at, and is treated there as any other item. With more listings than rows in view, the list is
    scrolled to look below. It is also scrolled when the count above the list does not read: two peridots listed at
    13:47 sat below the six rows in view through the looks at 14:25 and 14:50 and came off only at 14:59, 72 minutes
    up, once everything above them had sold (2026-10-24). Each look says what it read, and leaves its last picture in
    stale_look.jpg, so a listing missed again shows why.
    False when a delist did not go through (the game refuses while the warehouse is full)."""
    due, scrolled, ok, passed = STALE_AFTER, 0, True, set()
    seen, unread, img, hand = set(), set(), None, set()
    made, made_long = lister_listings(OWN_WITHIN), None
    while not stop_pressed():
        park(game)
        img = game.grab()
        rows, acted = listing_rows(img), False
        for bx, by in rows:
            left = minutes_left(img, bx, by)
            item, price = row_listing(img, by)
            expired = left is None and timed_out(img, bx, by)
            if left is None and not expired:
                unread.add((item, price))
                continue
            seen.add((item, price, left))
            age = LISTING_HOURS * 3600 - (left or 0) * 60
            if expired and made_long is None:
                made_long = lister_listings(OWN_WITHIN_TIMED_OUT)
            listed_at = time.time() - age if left is not None else None
            own = not never_list(item) and own_listing(item, price, made_long if expired else made, listed_at)
            if not own and not expired:
                hand.add((item, price))
                if (item, price) not in _hand_noted:
                    _hand_noted.add((item, price))
                    print("  %s at %s is %s, leaving it up" % (
                        item, price,
                        "one you keep" if never_list(item) else
                        "not one the lister listed (its price did not read)" if not price else
                        "not one the lister listed (your own)"))
                continue
            green = (green_row(img, bx, by) and green_name_ok(item) and "green (rare)") or (
                gray_row(img, bx, by) and not gem_named(item) and "gray (normal)")
            if green:                           # user request, 2026-12-08: "sell green items to shop", "gray items not sold to
                # the shop but listed in ah"
                print("  %s at %s is %s, taking it off to sell to the shop" % (item, price, green))
            elif expired:
                print("  %s at %s reads \"Transaction timed out\", taking it off %s" % (
                    item, price, "to list again" if own else "(one you keep, back to the warehouse)" if never_list(item)
                    else "(the user's own listing, back to the warehouse)"))
            elif age < STALE_AFTER:
                due = min(due, STALE_AFTER - age)
                continue
            elif at_floor(item, price):
                if (item, price) not in passed:
                    print("  %s has been up %d minutes at its lowest price of %d (the game's minimum or what a vendor "
                          "pays), leaving it up" % (item, age // 60, price))
                    passed.add((item, price))
                continue
            elif age < CHEAPEST_RECHECK and cheapest_listing(item, price) is not None:
                if (item, price) not in _cheapest_noted:
                    market = cheapest_listing(item, price)
                    print("  %s at %s went up as the cheapest on the market (%s), leaving it up; it is looked at again "
                          "%d hours after it went up" % (item, price, "nobody else selling one" if not market else
                                                         "the next lowest was %d" % market, CHEAPEST_RECHECK // 3600))
                    _cheapest_noted.add((item, price))
                continue
            elif cheapest_listing(item, price) is not None:
                print("  %s at %s has been up %d minutes as the cheapest, taking it off to look at the market again" % (
                    item, price, age // 60))
            else:
                print("  %s at %s has been up %d minutes without selling, taking it off to list again for less" % (
                    item, price, age // 60))
            if not delist_row(game, img, (bx, by), relist=own and not green):
                print("  the Delist button did not take it off (picture in delist.jpg; the game refuses while the "
                      "warehouse is full), looking again in 10 minutes")
                due, ok = 600, False
            acted = True
            break
        if acted and ok:
            continue                            # the rows below moved up: look again
        count = listed_count(img)
        if ok and rows and (not count or count[0] > len(rows)) and scrolled < 12:
            before = panel_look(img)
            wheel(game, 1000, 800, -3)
            park(game)
            time.sleep(0.4)
            if float(np.abs(panel_look(game.grab()) - before).mean()) < 3:
                break                           # the list does not scroll any further
            scrolled += 1
            continue
        break
    if img is not None:
        cv2.imwrite(os.path.join(HERE, "stale_look.jpg"), img)
    print("  looked at %d listings (scrolled %d times), %d of them yours or kept and left up, %d with time left not "
          "read%s" % (len(seen) + len(unread), scrolled, len(hand), len(unread),
                      (": " + ", ".join("%s at %s" % u for u in sorted(unread, key=str))) if unread else ""))
    if scrolled:
        wheel(game, 1000, 800, 10 * scrolled)
        park(game)
        time.sleep(0.4)
    _stale_due[0] = time.time() + max(60, due)
    return ok


LOOK_ALIKE = str.maketrans("yhpnelsgk", "vbdraiccc")    # letters the reader mixes up ("Mythic Panel" reads "Mvtbic Darai")


def relist_price(name, average, cut, fresh=None):
    """The price a delisted copy of this item was listed at, taken out of RELIST, or None. The list row and the dialog
    rarely read a name the same way, so a fair name match also needs the old price to fit the average less the cut
    (how the lister priced them). One name can cover kinds that sell far apart (Retribution Ring at about 190 and about
    520: a cheap one went up at 424 off a dear one's 472), so a copy whose average is far from the one the delisted
    listing was priced from is another kind. Unless the average fell and the old price is still below the fresh one
    the caller starts from: a Focus Onyx taken off at 87 came back with its average down from 115 to 67 and went up
    again at 120 off the game's guess (2026-10-24 12:32), while the cheap Retribution Ring started below the dear one's
    472 and so still leaves it to its own item."""
    import difflib
    waiting = [w for w in read_json(RELIST, []) if time.time() - w[2] < RELIST_WAIT]
    best, pick = 0, None
    scores = [difflib.SequenceMatcher(None, w[0].lower(), name.lower()).ratio() for w in waiting]
    for i, w in enumerate(waiting):
        item, price, score = w[0], w[1], scores[i]
        was = w[3] if len(w) > 3 else None
        if was and average and (average / was > 1.33 or (average / was < 0.75 and not (fresh and price < fresh))):
            continue
        fits = average and abs(price - new_price(average, cut)) <= max(2, price * 0.03)
        # a misread name still matches when it is far closer to one waiting item than to any other ("Ctarcazino Rinc")
        runner_up = max([s for j, s in enumerate(scores) if waiting[j][0] != item] or [0])
        looks = difflib.SequenceMatcher(None, item.lower().translate(LOOK_ALIKE), name.lower().translate(LOOK_ALIKE)).ratio()
        # every letter there once the words are put back in order ("Throw Axe ing" scored 0.72 against Throwing Axe and
        # three axes taken off at 18 went back up at 50)
        whole = glued(item, name)
        rank = max(score, whole) + (0.5 if fits else 0)
        if (score >= 0.75 or looks >= 0.92 or whole >= 0.92 or (max(score, looks) >= 0.6 and fits) or (score >= 0.55 and score - runner_up >= 0.25))                 and (whole >= 0.92 or not swapped(item, name)) and rank > best:
            best, pick = rank, i
    if pick is None:
        return None
    price = waiting.pop(pick)[1]
    write_json(RELIST, waiting)
    return price


def never_list(name):
    """An item the user keeps. Matched word by word, as the reader misspells names ("potent Healinc Flivir"). A short word
    (such as "key", kept until 2026-10-19) has to be the same length with one letter off at most (or end in s), as a
    looser match catches "eye"."""
    import difflib

    def like(word, keep):
        if len(keep) > 3:
            return difflib.SequenceMatcher(None, word, keep).ratio() >= 0.65
        if len(word) == len(keep) + 1 and word.endswith("s"):
            word = word[:-1]
        if word.translate(LOOK_ALIKE) == keep.translate(LOOK_ALIKE):      # "Key" has read as "Kav"
            return True
        return len(word) == len(keep) and sum(a != b for a, b in zip(word, keep)) <= 1
    words = re.findall(r"[a-z]+", name.lower())
    has = lambda entry: all(any(like(word, part) for word in words) for part in entry.split())  # Soulcomb Net is no
    # Heather Nectar
    off = sell_anyway()                        # unticked in the window's Don't sell these items box
    if any(has(sell) for sell in LIST_ANYWAY):
        return False
    if any(difflib.SequenceMatcher(None, " ".join(words), keep).ratio() >= 0.8 for keep in NEVER_LIST_WHOLE if keep not in off):
        return True
    if any(has(keep) for keep in NEVER_LIST if keep not in off and (keep != "key" or not sell_keys())):
        return True
    # the Arcane Elixir Catalyst is no elixir (the user: "thats a catalyst not an elixir"). Soothing elixirs go by a box of
    # their own (user request, 2026-12-05: "add check box for soothing elixirs", with a Superb Soothing Elixir), every other
    # elixir by Sell elixirs
    if has("elixir") and not has("catalyst"):
        return not (sell_soothing() if has("soothing") else sell_elixirs())
    return False


_wearable = [0.0, True]                        # when SETTINGS was last read, and its Sell all equipment box


def sell_wearable():
    """Whether the Sell all equipment box in the window is ticked (on unless the user unticks it: "make it sell all
    equipment ... including your character", 2026-10-28), read again every few seconds. Ticked, gear the your character
    Knight can wear is listed like any other; jewelry stays under its own keep rule."""
    if time.time() - _wearable[0] > 3:
        _wearable[:] = [time.time(), bool(read_json(SETTINGS, {}).get("wearable", True))]
    return _wearable[1]


# user request, 2026-11-22: "dont sell usable purple and gold gear", "add a check mark for sell gold,purple,blue gear", "applies
# to only usable, always sell non usable gear". A box for each in the window, and where it starts: gold and purple kept
SELL_COLOURS = {"gold": False, "purple": False, "blue": True}
_colours = [0.0, dict(SELL_COLOURS)]           # when SETTINGS was last read, and its box for each colour


def sell_colour(colour):
    """Whether the window's Sell usable gear box for this colour is ticked, read again every few seconds."""
    if time.time() - _colours[0] > 3:
        got = read_json(SETTINGS, {})
        _colours[:] = [time.time(), {k: bool(got.get("sell_%s_gear" % k, d)) for k, d in SELL_COLOURS.items()}]
    return _colours[1].get(colour, True)


def kept_colour(img, r, c, name, gear=False):
    """The colour when this is gear the character can wear (no red X) of a colour whose Sell box is unticked, which the user
    keeps whatever its affixes: not listed, not sold to the shop. None otherwise, gear with a red X always included.
    Jewelry too (user request, 2026-12-06: "i think the lister has been selling my gold jewelry", "dont sell gold necklaces, sell
    gear your character can wear gold is unchecked", "gold is legendary"): a Shadow Amberflux Ring went for 1,246 and
    Frostspeaker and Raven War Pendants went up, as every ring, necklace, amulet and pendant was listed whatever its
    colour (2026-10-28, before these boxes) unless the Sell legendary items box kept it."""
    if not name or not (gear or is_gear(name)) or red_x(img, r, c):
        return None
    colour = cell_colour(img, r, c)
    return colour if colour in SELL_COLOURS and not sell_colour(colour) else None


def ticked_affixes(affixes):
    """The item's own affix headings that are ticked in the window's Don't sell box (keep_gem_affixes), as text ("Stoic
    and Valor"), or "". A heading read a letter off still counts as the affix it is closest to; one shorter than 4
    letters is taken for a misread, as in unlisted_affix."""
    heads = [same_affix(h.strip().lower()) for h in affixes if re.fullmatch(r"\s*[a-z][a-z ]{3,}", h, re.I)]
    keep = keep_gem_affixes()
    hits = [difflib.get_close_matches(h, keep, 1, 0.8) for h in heads]
    return " and ".join(dict.fromkeys(h[0].title() for h in hits if h))


def kept_by_affix(img, r, c, name, gear, affixes):
    """The ticked affixes (ticked_affixes) on this gear your character can wear (no red X, jewelry too), or "".
    user request, 2026-12-04: "new rule when selling your character gear dont sell affixes in affixes list", "the ones that are
    checked", "even though sell gear box is checked": such gear is kept, not listed and not sold to the shop, whatever
    its colour's Sell box says."""
    if not (gear or (name and is_gear(name))) or red_x(img, r, c):
        return ""
    return ticked_affixes(affixes)


def wearable_kept(img, r, c, name, gear=False):
    """Whether the Green and gray box (key "wearable", once Sell all equipment) keeps this one: gear with no red X, of a
    colour without a box of its own, while that box is unticked."""
    return bool((gear or is_gear(name)) and not sell_wearable() and cell_colour(img, r, c) not in SELL_COLOURS
                and not red_x(img, r, c))


# user request, 2026-11-26: "dont sell holy items, add a checkbox for quality", with a picture of Vronn's Forging Hammer: red
# name, "Holy Construction Material" under it. Holy is the quality above Legendary (gold), its cell red. Every holy item
# is kept, gear or not, while the window's Sell holy items box is unticked, as it starts
SELL_HOLY = False
_holy = [0.0, SELL_HOLY]                       # when SETTINGS was last read, and its Sell holy items box
# a holy cell, read as cell_colour does: hue 6 round the item (OpenCV's 0 to 180) on 97 to 99 percent of the ring, on
# the user's picture (two fire hearts) and no_dialog.jpg (two Gem of the Gods), against 11 to 14 for gold. A red item on a
# gold cell reads 8 to 9 (its glow), so only a cell red all round counts, and only when the popup gave no quality
HOLY_HUE, HOLY_RING = 7, 0.8


def sell_holy():
    """Whether the window's Sell holy items box is ticked, read again every few seconds."""
    if time.time() - _holy[0] > 3:
        _holy[:] = [time.time(), bool(read_json(SETTINGS, {}).get("sell_holy", SELL_HOLY))]
    return _holy[1]


def holy_cell(img, r, c):
    """Whether this warehouse cell is holy red all round the item (HOLY_HUE, HOLY_RING)."""
    x, y = GRID_X[c], GRID_Y[r]
    hsv = cv2.cvtColor(img[y - 40:y + 40, x - 38:x + 38], cv2.COLOR_BGR2HSV)
    ring = np.ones(hsv.shape[:2], bool)
    ring[12:68, 12:64] = False
    px = hsv[ring]
    tinted = px[px[:, 1] > 60]
    return len(tinted) >= HOLY_RING * len(px) and float(np.median(tinted[:, 0])) <= HOLY_HUE


def kept_holy(img, r, c, hover=None, x=None):
    """Whether the user keeps this item as holy: the Sell holy items box is unticked and the hover popup's quality line says
    Holy, or, when no quality was read off the popup, the cell is holy red (holy_cell)."""
    if sell_holy():
        return False
    quality = popup_quality(hover, x) if hover is not None else None
    return quality == "holy" if quality else holy_cell(img, r, c)


# user request, 2026-12-03: "add check box for sell favorite items. favorite items have this bookmark in top right of its icon,
# default to not checked". The bookmark is a gold ribbon over the top right corner of the cell: hue 16 to 20 (OpenCV's 0
# to 180), saturation 140 to 170, brightness 100 to 125, 29 to 38 px right of the cell's centre and 44 to 56 px above
# it. On the saved warehouse pictures it reads 0.97 on all 9 bookmarked cells (throwing knives, pearl, silver ingot,
# leather, books in no_dialog.jpg) and 0.01 at most elsewhere, gold cells included
SELL_FAVORITES = False
_favorites = [0.0, SELL_FAVORITES]             # when SETTINGS was last read, and its Sell favorite items box
FAVORITE_BOX = (29, -56, 39, -44)              # x1, y1, x2, y2 from the cell's centre
FAVORITE_PART = 0.7


def sell_favorites():
    """Whether the window's Sell favorite items box is ticked, read again every few seconds."""
    if time.time() - _favorites[0] > 3:
        _favorites[:] = [time.time(), bool(read_json(SETTINGS, {}).get("sell_favorites", SELL_FAVORITES))]
    return _favorites[1]


def favorite_cell(img, r, c):
    """Whether this warehouse cell has the favorite bookmark at its top right."""
    x, y = GRID_X[c], GRID_Y[r]
    x1, y1, x2, y2 = FAVORITE_BOX
    hsv = cv2.cvtColor(img[y + y1:y + y2, x + x1:x + x2], cv2.COLOR_BGR2HSV)
    gold = (hsv[..., 0] >= 14) & (hsv[..., 0] <= 24) & (hsv[..., 1] >= 120) & (hsv[..., 2] >= 80)
    return gold.size > 0 and float(gold.mean()) >= FAVORITE_PART


def kept_favorite(img, r, c):
    """Whether the user keeps this item as a favorite: bookmarked, and the Sell favorite items box unticked."""
    return not sell_favorites() and favorite_cell(img, r, c)


# user request, 2026-12-03: "add sell legendary items as a checkbox, its the gold background", with a picture of the warehouse
# holding gold items. Unticked, as the holy and favorite boxes start, every legendary item is kept, gear or not; ticked,
# they go on as before (usable gold gear still by its own Gold box). Legendary is read off the hover popup's quality line
# ("Legendary Greatsword"); when that line does not read, a gold cell (cell_colour: on the user's picture every gold and dark
# gold cell, the scrolls included, read hue 11 to 13). A gem goes by the gem list whatever its cell
SELL_LEGENDARY = False
_legendary = [0.0, SELL_LEGENDARY]             # when SETTINGS was last read, and its Sell legendary items box


def sell_legendary():
    """Whether the window's Sell legendary items box is ticked, read again every few seconds."""
    if time.time() - _legendary[0] > 3:
        _legendary[:] = [time.time(), bool(read_json(SETTINGS, {}).get("sell_legendary", SELL_LEGENDARY))]
    return _legendary[1]


def kept_legendary(img, r, c, hover=None, x=None, name=""):
    """Whether the user keeps this item as legendary: the Sell legendary items box is unticked, it is no gem, and the hover
    popup's quality line says Legendary or, when no quality was read off the popup, its cell is gold."""
    if sell_legendary():
        return False
    words = re.findall(r"[a-z]+", (name or "").lower())
    if (words and words[-1] in GEM_WORDS) or (hover is not None and gem_tier(hover, x, name or "") is not None):
        return False
    quality = popup_quality(hover, x) if hover is not None else None
    return quality == "legendary" if quality else cell_colour(img, r, c) == "gold"


# user request, 2026-12-06: "add check box for sell epic items (purple)", "and sell excellent item (blue)". Like the Sell
# legendary items box: unticked, every item of that rarity is kept, gear or not (a gem goes by the gem list). Read off
# the hover popup's quality line ("Epic Greatsword", "Excellent Necklace"; "Rare" is green, the user 2026-12-08) and, when that line does not read, the cell's colour. Both ticked to start, so nothing changes until one is
# unticked; ticked, usable gear of the colour still goes by its own box under Sell gear the character can wear
SELL_RARITY = {"epic": True, "excellent": True}
RARITY_WORDS = {"epic": ("epic",), "excellent": ("excellent",)}
RARITY_COLOURS = {"epic": "purple", "excellent": "blue"}
_rarity = [0.0, dict(SELL_RARITY)]             # when SETTINGS was last read, and the two boxes


def sell_rarity(kind):
    """Whether the window's Sell epic items or Sell excellent items box is ticked, read again every few seconds."""
    if time.time() - _rarity[0] > 3:
        got = read_json(SETTINGS, {})
        _rarity[:] = [time.time(), {k: bool(got.get("sell_" + k, d)) for k, d in SELL_RARITY.items()}]
    return _rarity[1].get(kind, True)


def kept_rarity(img, r, c, hover=None, x=None, name=""):
    """"legendary", "epic" or "excellent" when the user keeps this item by its rarity, its Sell box unticked, else ""."""
    if kept_legendary(img, r, c, hover, x, name):
        return "legendary"
    off = [k for k in SELL_RARITY if not sell_rarity(k)]
    if not off:
        return ""
    words = re.findall(r"[a-z]+", (name or "").lower())
    if (words and words[-1] in GEM_WORDS) or (hover is not None and gem_tier(hover, x, name or "") is not None):
        return ""
    quality = popup_quality(hover, x) if hover is not None else None
    colour = None if quality else cell_colour(img, r, c)
    return next((k for k in off if (quality in RARITY_WORDS[k] if quality else colour == RARITY_COLOURS[k])), "")


# user request, 2026-12-08: "sell green items to shop, they are 'rare' items", with three green Charred items (Spiritwood Pin,
# Ornate Wooden Box, Needle Case) holding auction slots at 64 to 128 that a vendor pays 57 a unit for. Green goes to the
# shop as gray does, after every keep rule. Not gems, whose worth is in their affixes, and not keys or elixirs, which
# keep their own boxes (unticked there, they go up: a Fine Einherjar Grave Ship Key went up at 674 against 377 at a vendor)
GREEN_NOT_SHOP = ("key", "keys", "elixir", "elixirs")
ROW_GREEN = (40, 85)                            # the hue behind a green listing row (51 to 52; gold 9 to 17, blue 101, purple 142)


def gray_item(img, r, c, hover=None, x=None):
    """Whether this warehouse item is gray (Normal in the game, the user 2026-12-08): the popup's quality line when it reads,
    else the cell (gray_cell)."""
    quality = popup_quality(hover, x) if hover is not None else None
    return quality == "normal" if quality else gray_cell(img, r, c)


GRAY_ROW = (0.4, 40)                            # a gray listing row: under 40 percent coloured, colour under 40 (the user's
# picture of 2026-12-08: 19 percent and 17 behind the Charred Tarred Rope, 82 percent and 107 up behind every other row)


def gray_row(img, bx, by):
    """Whether the listing row whose Delist button is centred at (bx, by) is of a gray item, read where green_row reads."""
    hsv = cv2.cvtColor(img[by - 95:by + 45, bx - 1225:bx - 1100], cv2.COLOR_BGR2HSV).reshape(-1, 3)
    return (hsv[:, 1] > 60).mean() < GRAY_ROW[0] and float(np.median(hsv[:, 1])) < GRAY_ROW[1]


def green_name_ok(name):
    """Whether a green item of this name may go to the shop (not a key, an elixir or a gem)."""
    words = re.findall(r"[a-z]+", (name or "").lower())
    return not any(w in GREEN_NOT_SHOP for w in words) and not (words and words[-1] in GEM_WORDS)


def green_item(img, r, c, hover=None, x=None, name=""):
    """Whether this warehouse item is green (Rare) and goes to the shop: the popup's quality line when it reads, else the
    cell's colour, as kept_rarity tells them."""
    if not green_name_ok(name) or (hover is not None and gem_tier(hover, x, name or "") is not None):
        return False
    quality = popup_quality(hover, x) if hover is not None else None
    return quality == "rare" if quality else cell_colour(img, r, c) == "green"


def green_row(img, bx, by):
    """Whether the listing row whose Delist button is centred at (bx, by) is of a green item: the colour behind its
    picture, at the row's left end (measured on the user's picture of 2026-12-08, stale_look.jpg and delist.jpg)."""
    hsv = cv2.cvtColor(img[by - 95:by + 45, bx - 1225:bx - 1100], cv2.COLOR_BGR2HSV).reshape(-1, 3)
    tinted = hsv[hsv[:, 1] > 60]
    return len(tinted) >= 0.5 * len(hsv) and ROW_GREEN[0] <= float(np.median(tinted[:, 0])) <= ROW_GREEN[1]


_gem_affixes = [0.0, ()]                       # when SETTINGS was last read, and the gem affixes the user keeps


def keep_gem_affixes():
    """The gem affixes ticked in the window's Don't sell gems with these affixes box, read again every few seconds.
    Until 2026-12-03 the box said Sell gems with these affixes, a ticked one sold. the user had unticked them all by then
    (keep every one), so keep_gem_affixes started with every affix, Tenacious too: the same gems kept, now shown ticked.
    With nothing saved the first twelve (DEFAULT_KEPT_AFFIXES) are kept."""
    if time.time() - _gem_affixes[0] > 3:
        kept = read_json(SETTINGS, {}).get("keep_gem_affixes", list(DEFAULT_KEPT_AFFIXES))
        _gem_affixes[:] = [time.time(), tuple(a for a in KEEP_GEM_AFFIXES if a in kept)]
    return _gem_affixes[1]


_keys = [0.0, True]                            # when SETTINGS was last read, and its Sell keys box


def sell_keys():
    """Whether the Sell keys box in the window is ticked (on unless the user unticks it: "add keys to sell list, add
    checkbox to ui", 2026-10-29; keys were kept from "add keys and axes to do not list list"), read again every few
    seconds. Unticked, keys are kept as before; axes stay kept either way."""
    if time.time() - _keys[0] > 3:
        _keys[:] = [time.time(), bool(read_json(SETTINGS, {}).get("keys", True))]
    return _keys[1]


_elixirs = [0.0, False]                        # when SETTINGS was last read, and its Sell elixirs box


def sell_elixirs():
    """Whether the Sell elixirs box in the window is ticked (off unless the user ticks it), read again every few seconds so
    a click takes hold during a run."""
    if time.time() - _elixirs[0] > 3:
        _elixirs[:] = [time.time(), bool(read_json(SETTINGS, {}).get("elixirs", False))]
    return _elixirs[1]


SELL_SOOTHING = False                          # soothing elixirs are kept until the Sell soothing elixirs box is ticked
_soothing = [0.0, SELL_SOOTHING]               # when SETTINGS was last read, and that box


def sell_soothing():
    """Whether the Sell soothing elixirs box in the window is ticked, read again every few seconds."""
    if time.time() - _soothing[0] > 3:
        _soothing[:] = [time.time(), bool(read_json(SETTINGS, {}).get("sell_soothing", SELL_SOOTHING))]
    return _soothing[1]


# the user (2026-12-05): "add dropdown for other dont sell lists". The never-sell list (NEVER_LIST, NEVER_LIST_WHOLE and the
# rule that keeps every jar) shows in the window as a Don't sell these items dropdown of boxes, all ticked to start;
# an entry unticked there is listed like any other item. Keys and elixirs keep their own Sell boxes
NEVER_NAMES = {"axe": "Axes", "tactical": "Tactical items", "eye true sight": "Eye of True Sight", "jar": "Any jar"}
_sell_anyway = [0.0, frozenset()]              # when SETTINGS was last read, and the entries unticked there


def never_entries():
    """The never-sell list's entries, as the dropdown shows them (keys left out: the Sell keys box has them)."""
    return [k for k in NEVER_LIST if k != "key"] + list(NEVER_LIST_WHOLE) + ["jar"]


def never_name(key):
    return NEVER_NAMES.get(key, key.title())


def sell_anyway():
    """The never-sell entries unticked in the window's Don't sell these items box, read again every few seconds."""
    if time.time() - _sell_anyway[0] > 3:
        _sell_anyway[:] = [time.time(), frozenset(read_json(SETTINGS, {}).get("sell_anyway", []))]
    return _sell_anyway[1]


def jar_kept(name):
    """Whether this is a jar (Firegrease Jar, Lure Jar, misread "Jer" or "Jor") and Any jar is ticked."""
    return "jar" not in sell_anyway() and bool(re.search(r"\bj[aeo]r\b", name, re.I))


def swapped(a, b):
    """Whether each name has a word the other lacks (Enlightenment Bracers and Enlightenment Greaves): two different
    items, as a misread garbles or drops a word but rarely turns it into another."""
    import difflib
    wa, wb = (re.findall(r"[a-z]+", n.lower().translate(LOOK_ALIKE)) for n in (a, b))
    lone = lambda xs, ys: any(max([difflib.SequenceMatcher(None, x, y).ratio() for y in ys] or [0]) < 0.6 for x in xs)
    return lone(wa, wb) and lone(wb, wa)


def glued(a, b):
    """How alike two names are run together without spaces, the words of either taken in any order. The list row reads
    a name that wraps onto a second line with the pieces out of order ("Throw Axe ing" for Throwing Axe, "Ranged Sm
    Peridot iting" for Ranged Smiting Peridot)."""
    import difflib
    import itertools
    wa, wb = (re.findall(r"[a-z]+", n.lower().translate(LOOK_ALIKE)) for n in (a, b))
    best = 0
    for xs, ys in ((wa, wb), (wb, wa)):
        if len(xs) <= 5:                        # 120 orders at most
            whole = "".join(ys)
            best = max([best] + [difflib.SequenceMatcher(None, "".join(p), whole).ratio() for p in itertools.permutations(xs)])
    return best


_holding = [False]                              # whether the cells held back for the delisted items are kept back now
_not_back = set()                               # delisted items a whole look through the warehouse did not find


def relist_waiting(count=None):
    """True while delisted items still have to go back up and the free slots would not hold them all. Other items wait
    their turn until then (for RELIST_HOLD at most, in case a name never matches), or they would take the slots the
    delisting freed. With more slots free than items waiting, the others go up meanwhile. One that a look through every
    page did not find is not waited for: a dear Dominance Amulet (vendor pays 160) comes back as the cheap kind (vendor
    pays 70), and the slots stood empty for the whole RELIST_HOLD."""
    waiting = [w for w in read_json(RELIST, []) if time.time() - w[2] < RELIST_HOLD and not never_list(w[0])
               and not shop_affix(w[0]) and tuple(w[:3]) not in _not_back] if RELIST_FIRST else []   # a Deft Peridot goes to the shop now
    holding = bool(waiting) and not (count and count[1] - count[0] > len(waiting))
    held = [k for k, v in _skip.items() if v[1] == "relist first"]
    if _holding[0] and not holding:
        for cell in held:
            _empty_pages.pop(cell[0], None)
    _holding[0] = holding
    if holding:
        return True
    if not waiting:
        for cell in held:
            del _skip[cell]
    return False


def expires(mine):
    return mine["at"] + LISTING_HOURS * 3600 + 300


def expiry_due():
    """A listing the lister made has run out of time, and the Trading Record has not been read since. With RECORD_SALES
    off such listings just leave LISTINGS: without the Trading Record a sold one is never taken out, so it cannot be
    logged as not sold."""
    if not RECORD_SALES:
        listings = read_json(LISTINGS, [])
        if any(expires(m) < time.time() for m in listings):
            write_json(LISTINGS, [m for m in listings if expires(m) >= time.time()])
        return False
    looked = read_json(SEEN, {}).get("looked", 0)
    return any(looked < expires(m) < time.time() for m in read_json(LISTINGS, []))


def sales_to_top(game):
    """Scroll the Sales Record to its newest row. The game keeps the scroll position from the last visit, which can be
    far down the list, so scroll until the list stops moving."""
    x1, y1, x2, y2 = SALES_DATES
    last = None
    for turn in range(25):
        wheel(game, *SALES_LIST_MIDDLE, 60)            # about 15 rows a turn
        park(game)
        time.sleep(0.4)
        now = cv2.cvtColor(game.grab()[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY).astype(np.int16)
        if last is not None and float(np.abs(now - last).mean()) < 1:
            return
        last = now


def record_sales(game, deep=False):
    """Read the Trading Record, write the sales not seen before to the sales log, then go back to the Sell tab. Listings
    that ran out of time without a sale go in the log as not sold. deep: scroll to the end instead of stopping at the
    first sale already in the log."""
    global _record_due
    print("reading the Trading Record")
    status("working", "writing down what sold")
    click(*game.to_screen(*TRADING_TAB_CLICK))
    park(game)
    if not wait_for(game, sales_record_showing, 2.5):
        print("  the Trading Record did not open")
        back_to_sell(game)
        return
    sales_to_top(game)                                 # the newest sales are at the top
    seen = read_json(SEEN, {})
    known = set(seen.get("keys", []))
    found, down, before = [], 0, None                  # (height in the whole list, row): rows are told apart by place
    for turn in range(160 if deep else 40):            # more sales since the last look than fit in view: scroll for them
        img = game.grab()
        if before is not None:
            moved = sales_moved(before, img)
            if moved is None:
                print("  could not tell how far the Sales Record scrolled, stopping there")
                break
            if not moved:
                break                                  # the end of the list
            down += moved
        fresh = sales_record(img, skip=lambda t: any(abs(down + t - at) <= SALES_ROW_GAP // 2 for at, _ in found))
        found = sorted(found + [(down + r["top"], r) for r in fresh], key=lambda f: f[0])
        if not deep and any(k in known for k in sale_keys([r for _, r in found])):
            break
        wheel(game, *SALES_LIST_MIDDLE, -SALES_SCROLL)
        park(game)
        time.sleep(0.5)
        before = img
    cv2.imwrite(os.path.join(HERE, "trading_record.png"), game.grab())
    back_to_sell(game)
    rows = [r for _, r in found]
    new = sorted(((k, r) for k, r in zip(sale_keys(rows), rows) if k not in known), key=lambda kr: kr[1]["when"])
    for k, r in new:
        mine = match_listing(r)
        log_sale("sold", r["item"], r["qty"], mine.get("suggested", ""), mine.get("price", ""), r["gold"] or "", when=r["when"])
        print("  sold %s: %s x%d for %s gold%s" % (r["when"][11:], r["item"], r["qty"], r["gold"],
                                                ", listed at %d" % mine["price"] if mine else ""))
    if not new:
        print("  no new sales in the Trading Record")
    looked = time.time()
    write_json(SEEN, {"keys": (seen.get("keys", []) + [k for k, r in new])[-300:], "looked": looked})
    _record_due = False
    listings = read_json(LISTINGS, [])
    gone = [m for m in listings if expires(m) < looked]
    for m in gone:
        log_sale("not sold", m["item"], m["qty"], m["suggested"], m["price"],
                 when=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(m["at"] + LISTING_HOURS * 3600)))
        print("  did not sell in %d hours: %s x%d at %d" % (LISTING_HOURS, m["item"], m["qty"], m["price"]))
    if gone:
        write_json(LISTINGS, [m for m in listings if m not in gone])


def run(game, limit, cut=None, keep=False, now=False, deep=False, delist=0):
    """List items. With keep=True never finish: watch for sales, claim them and fill the free slots again.
    now=True brings the game forward straight away instead of waiting for the mouse and keyboard to be still."""
    global _target, _record_due, _delist
    _target = game.rect["hwnd"]
    _record_due = (deep and "deep") or (keep and RECORD_SALES)    # catch up on what sold while no job was running
    _delist = delist                            # listings to take off first, counted down across a hand on the mouse
    try:
        if not in_front(game):
            if now:
                take_front(game)
            elif not take_front_when_quiet(game, "starting"):
                return
        blocked = []                            # when input last failed to reach the game
        while not stop_pressed():
            try:
                if in_front(game):
                    park(game)
                return listing_loop(game, limit, cut, keep)
            except Disturbed:
                if not keep:
                    print("the mouse or keyboard was used, stopping")
                    return
                print("the mouse or keyboard was used, handing the front back")
                give_back(game)
            except NotInFront:
                if not keep:
                    print("the game stopped being the front window, stopping")
                    return
                if _pulled:
                    print("another window took the front")
                    globals()["_pulled"] = None
            except InputBlocked as e:
                # once is usually a hand on the mouse a moment too early to tell apart; three times in ten minutes is not
                blocked = [t for t in blocked if t > time.time() - 600] + [time.time()]
                if not keep or len(blocked) >= 3:
                    raise
                print("the input did not reach the game (%s), handing the front back and trying again" % e)
                give_back(game)
        print("stopped")
    except InputBlocked as e:
        print("the input did not reach the game (%s), stopping. If the game runs as administrator the lister has to "
              "as well." % e)
    finally:
        try:
            give_back(game)
        except Exception:
            pass
        _target = None
        status("idle", "no job running")


def listing_loop(game, limit, cut, keep):
    global _pause_taking, _pulled, _delist
    skip = set()                                # cells passed over until the next sale (too few free slots)
    done = 0
    last = None
    tries = {}                                  # clicks in a row on one button that did not change the screen
    seen_sell = False                           # switch to the Sell tab once; after that leaving it means the user is busy
    said_empty = False
    first_look = True
    after_gems = None                           # (page, cell, name, average) of the item whose gems just came out

    def again(what):
        tries[what] = tries.get(what, 0) + 1
        if tries[what] > TRIES:
            print("the %s did not respond to %d clicks, stopping" % (what, TRIES))
            return False
        return True

    while not stop_pressed():
        if not in_front(game):
            if not keep:
                print("the game is not the front window, stopping")
                break
            if _pulled:
                print("another window took the front")
                _pulled = None
            tries.pop("list dialog", None)
            from_background(game)
            continue
        if not keep and done >= limit and not _delist:
            print("reached the limit of %d items" % limit)
            break
        if over_grid(game):
            park(game)                          # the tooltip of the cell under the mouse hides cells and the page tabs
            time.sleep(0.25)
        img = game.grab()
        if attention_showing(img):              # a delist question a stopped job left open: keep that listing up
            print("cancelling a delist question left open")
            click(*game.to_screen(*CANCEL_CLICK))
            park(game)
            wait_for(game, lambda i: not attention_showing(i), 2.0)
            continue
        if first_look and _menu_at[0]:
            # a right-click menu the user's mouse cut short left open (2026-10-25 09:16, Fearless Pants with its gems half
            # out): it takes the clicks that open the list dialog, so the next two items were passed over as "no
            # dialog". Esc only when two of its entries read, as Esc with no menu up is Back in the auction house
            at, _menu_at[0] = _menu_at[0], None
            if len(menu_read(img, *at)) >= 2:
                print("closing a right-click menu left open")
                tap("esc")
                time.sleep(0.4)
                continue
        title = read_text(img, TITLE_BOX)
        listing = bool(re.search(r"list.*sale", title, re.I))
        if re.search(r"purchase", title, re.I) and (first_look or _pulled) and "purchase dialog" not in tries:
            tries["purchase dialog"] = 1       # its Purchase button is Space: never leave it up (the gem watch opens it)
            print("closing a Purchase dialog left open")
            close_purchase(game)
            continue
        if listing and (first_look or _pulled) and "list dialog" not in tries:
            # a list dialog a stopped job, or a cancel cut short by the user's mouse, left open: the item is listed afresh.
            # Once each time it holds the front (close_list presses Esc up to three times)
            tries["list dialog"] = 1
            print("closing a list dialog left open")
            if not close_list(game):
                print("  it is still open after %d presses of Esc (picture in stuck_dialog.jpg)" % TRIES)
                cv2.imwrite(os.path.join(HERE, "stuck_dialog.jpg"), game.grab())
            first_look = False
            continue
        first_look = False
        if listing or not auction_showing(img) or (seen_sell and not sell_tab_showing(img)):
            if not keep:
                print("the Sell tab of the auction house is not showing, stopping")
                break
            if _pulled:
                # a Sell dialog over the auction house while the lister holds the front is one a shop sale left up: it
                # sat there from 13:13 to past 16:00 on 2026-10-21, with the lister waiting for the auction house
                shown = auction_showing(img)
                d = None if shown else sell_dialog(img)
                cancel, what = (d["cancel"], "a Sell dialog") if d else (None, None)
                if not d and not shown:
                    # a Split Items window: a click on a stack's cell landed on Split in a right-click menu that came
                    # up late (2026-10-22 13:11, Agility Dexterity Peridot x4), and the lister sat behind it the same way
                    cancel, what = split_dialog(img), "a Split Items window"
                if cancel and tries.get("Sell dialog Cancel", 0) < TRIES:
                    tries["Sell dialog Cancel"] = tries.get("Sell dialog Cancel", 0) + 1
                    print("cancelling %s left open" % what)
                    click(*game.to_screen(*cancel))
                    park(game)
                    wait_for(game, auction_showing, 2.0)
                    continue
                print("a list dialog will not close, leaving the game alone" if listing else
                      "the auction house is not open, leaving the game alone until it is (picture in not_open.jpg)")
                if not listing:                 # what closed it: it sat closed from 23:02 to 06:53 on 2026-10-26 with
                    cv2.imwrite(os.path.join(HERE, "not_open.jpg"), img)        # nothing to tell why
                _pause_taking = True
                give_back(game)
                continue
            if last != "away":
                print("waiting: the auction house Sell tab is not showing")
            last = "away"
            wait(20, "away", "open the auction house Sell tab", lambda: not in_front(game))
            # with the game in front and the user on the move they is playing: each look here is a grab of the whole window and
            # three text reads on the graphics card the game draws with, a hitch every 20 s mid match (user request, 2026-10-24
            # 16:31: "lag spike mid match"). Look again only once the mouse and keyboard have been still for QUIET s
            idle(3600, lambda: not in_front(game) or quiet_for() >= QUIET)
            continue
        _pause_taking = False
        tries.pop("Sell dialog Cancel", None)
        tries.pop("list dialog", None)
        tries.pop("purchase dialog", None)
        if not sell_tab_showing(img):
            if not again("Sell tab"):
                break
            print("switching to the Sell tab")
            click(*game.to_screen(*SELL_TAB_CLICK))
            wait_for(game, sell_tab_showing, 2.0)
            continue
        seen_sell = True
        tries.pop("Sell tab", None)
        if _delist:                             # take listings off from the top first, to be listed again
            count = listed_count(img)
            if count and count[0] == 0:
                print("nothing left to delist")
                _delist = 0
            elif not delist_row(game, img):
                print("the Delist button did not take the listing off, stopping (picture in delist.jpg; the game "
                      "refuses while the warehouse is full)")
                break
            else:
                _delist -= 1
                last = None                     # the count going down is the delisting, not a sale
                if not _delist:
                    print("delisting done")
            continue
        if keep and CLAIM_SALES and claim_showing(img):
            if not again("Claim button"):
                break
            claim(game, img)
            skip.clear()
            continue
        tries.pop("Claim button", None)
        if keep and not CLAIM_SALES and note_unclaimed(img):
            skip.clear()
        if keep and (_record_due or expiry_due()):
            record_sales(game, deep=_record_due == "deep")
            last = None                         # the count from before this read must not look like a new sale after it
            continue
        if keep and time.time() >= _stale_due[0]:
            status("working", "looking for listings up %d minutes without selling" % (STALE_AFTER // 60))
            stale_listings(game)
            last = None                         # a delisting lowers the count: not a sale
            continue
        if not warehouse_showing(img):
            if not again("Warehouse tab"):
                break
            print("switching to the Warehouse tab")
            click(*game.to_screen(*WAREHOUSE_CLICK))
            park(game)
            wait_for(game, warehouse_showing, 2.0)
            time.sleep(0.3)                     # the tab lights up a moment before the grid swaps over
            continue
        tries.pop("Warehouse tab", None)
        count = listed_count(img)
        if keep and not CLAIM_SALES and count and isinstance(last, tuple) and count[0] < last[0] and not _record_due:
            last = count
            sale_seen()                         # a listing left the list: count it even when the user claimed in between
            continue
        if count and count[0] >= count[1]:
            if not keep:
                print("list is full (%d/%d)" % count)
                break
            if last != count:
                print("list is full (%d/%d), watching for sales" % count)
            last = count
            give_back(game)
            watch(game, CHECK_EVERY, "watching", "list full %s, watching for sales every second" % fmt(count),
                  lambda: not in_front(game))
            continue
        if keep and last != count:
            print("free slots: %s" % ("%d of %d used" % count if count else "unknown"))
            said_empty = False
        last = count
        relist_waiting(count)                   # once the delisted items are back up, free the cells held back for them
        page, want = warehouse_page(img), first_page()
        if page is not None and want is not None and page_order().index(want) < page_order().index(page):
            print("going to warehouse page %d first (pages are worked %s)" % (
                want + 1, "from the first forward" if start_first_tab() else "from the last back"))
            status("working", "looking at warehouse page %d (list %s)" % (want + 1, fmt(count)))
            opened = open_page(game, want)
            if opened is None:
                break
            if not opened:
                print("  page %d did not open, leaving it alone for %d minutes" % (want + 1, DEAD_PAGE_RETRY // 60))
                _dead_pages[want] = time.time()
            continue
        todo = sellable_cells(img, skip)
        if not todo:
            page = warehouse_page(img)
            if page is not None:
                _empty_pages[page] = time.time()
            nxt = next_page(page)
            if nxt is not None:
                print("nothing to list on warehouse page %d, going to page %d" % (page + 1, nxt + 1))
                status("working", "looking at warehouse page %d (list %s)" % (nxt + 1, fmt(count)))
                opened = open_page(game, nxt)
                if opened is None:
                    break
                if not opened:
                    print("  page %d did not open, leaving it alone for %d minutes" % (nxt + 1, DEAD_PAGE_RETRY // 60))
                    _dead_pages[nxt] = time.time()
                said_empty = False
                continue
            if not keep:
                print("no more sellable items on any warehouse page")
                break
            if _holding[0]:                     # every page was looked at since the last delisting (it clears
                # _empty_pages): what is still waiting came back as another kind, so stop holding slots for it
                gone = [w for w in read_json(RELIST, []) if time.time() - w[2] < RELIST_HOLD]
                print("  not found on any warehouse page as the kind that was taken off, so no longer holding slots "
                      "for: %s" % ", ".join("%s at %s" % (w[0], w[1]) for w in gone))
                _not_back.update(tuple(w[:3]) for w in gone)
                relist_waiting(count)
                continue
            if not said_empty:
                print("free slots, but nothing more to list on any warehouse page (looks again in %d minutes)" % (
                    PAGE_RESCAN // 60))
            said_empty = True
            give_back(game)
            wait(CHECK_EVERY, "no items", "list %s, nothing more to list on any warehouse page" % fmt(count),
                 lambda: not in_front(game))
            continue
        grid = img
        # the item whose gems just came out goes up next, without its checks again: they were made before the gems came
        # out (user request, 2026-10-25). Only on the page and in the cell it was in, else it is looked at afresh
        straight = after_gems if after_gems and after_gems[0] == page_of(grid) and after_gems[1] in todo else None
        after_gems = None
        r, c = straight[1] if straight else todo[0]
        print("item at row %d column %d%s" % (r + 1, c + 1, ", its gems out, so straight up" if straight else ""))
        status("working", "listing an item (list %s)" % fmt(count))
        move(*game.to_screen(GRID_X[c], GRID_Y[r]))             # hover first: the popup holds the Average Transaction Price
        average = value = None
        hover = None
        if wait_for(game, lambda i: popup_prices(i, GRID_X[c]) is not None, 1.5):
            hover = game.grab()                                 # the mouse is on its way to the click anyway: the item's
            average, value = popup_prices(hover, GRID_X[c]) or (None, None)     # Value is read with no gems in it
        gear = popup_gear(hover, GRID_X[c])       # the popup says gear where the name does not (Mercy)
        if straight:
            affix, average = None, average or straight[3]
        else:
            shot = hover if hover is not None else game.grab()
            heads = popup_affixes(shot, GRID_X[c])
            affix = shop_affix(" ".join(heads))
            # the user (2026-10-25): gear is told by the red X on its picture, without opening it. The name comes off the
            # hover popup, as gems and materials have no X either; one the popup does not give is opened as before
            name = popup_name(hover, GRID_X[c]) if hover is not None else ""
            if kept_holy(grid, r, c, hover, GRID_X[c]):
                print("  %s: a holy item, its Sell holy items box is unticked, passing over it without opening it"
                      % (name or "unnamed"))
                skip_cell(grid, r, c, "holy")
                continue
            if kept_favorite(grid, r, c):
                print("  %s: a favorite (bookmarked), its Sell favorite items box is unticked, passing over it without "
                      "opening it" % (name or "unnamed"))
                skip_cell(grid, r, c, "favorite")
                continue
            rarity = kept_rarity(grid, r, c, hover, GRID_X[c], name)
            if rarity:
                print("  %s: %s %s item, its Sell %s items box is unticked, passing over it without opening it" % (
                    name or "unnamed", "an" if rarity[0] in "ae" else "a", rarity, rarity))
                skip_cell(grid, r, c, rarity)
                continue
            kept = jewelry(name) if name else None
            own_affixes = popup_affixes(shot, GRID_X[c], own=True)
            other = unlisted_affix(own_affixes)     # one outside the user's list: up it goes
            ticked = kept_by_affix(grid, r, c, name, gear, own_affixes)
            if ticked:
                print("  %s: gear your character can wear with %s, ticked in the affix list, so it is kept whatever "
                      "its Sell box says, passing over it without opening it" % (name or "unnamed", ticked))
                skip_cell(grid, r, c, "wearable")
                continue
            colour = kept_colour(grid, r, c, name, gear) if not kept else None     # jewelry too
            wearable = kept is None and name and wearable_kept(grid, r, c, name, gear)
            if kept or colour or (wearable and not other):
                print("  %s: %s, passing over it without opening it" % (name, "Dominance or Retribution jewelry, kept"
                      if kept else "%s gear your character can wear, its Sell box is unticked" % colour if colour
                      else "gear your character can wear (no red X on it)"))
                skip_cell(grid, r, c, "wearable")
                continue
            if wearable:
                print("  %s: gear your character can wear, but its %s affix is not in your list, so it goes on" % (
                    name, other))
            # the rest of the checks made on the list dialog's name, made on the popup's instead so nothing is opened
            # only to be closed again ("it is still clicking on each thumbnail", user request, 2026-10-25)
            if jar_kept(name):
                print("  %s: a jar, passing over it without opening it" % name)
                skip_cell(grid, r, c, "jar")
                continue
            if name and never_list(name):
                print("  %s: kept by the never-list, passing over it without opening it" % name)
                skip_cell(grid, r, c, "never list")
                remember_kept(grid, r, c, name)
                continue
            tier = gem_tier(shot, GRID_X[c], name)
            keep_for = kept_gem(heads, tier, name)    # before the shop: a Deft one may be kept
            if keep_for:
                print("  %s: a gem with %s, kept, passing over it without opening it" % (name or "a gem", keep_for))
                skip_cell(grid, r, c, "kept gem")
                continue
            affix = affix or (shop_affix(name) if name else None)
            # a gem not kept goes up, gray or not (user request, 2026-12-27: "why is lister selling my runes to shop?"):
            # the gray rule of 2026-12-08 is for gray items like the Charred Tarred Rope, not gems
            gem = tier is not None or gem_named(name)
            shade = None if affix or not name or gem else "gray" if gray_item(grid, r, c, hover, GRID_X[c]) else (
                "green (rare)" if green_item(grid, r, c, hover, GRID_X[c], name) else None)
            if name and (affix or shade):
                print("  %s: %s, selling it to the shop without opening it" % (name, "a %s affix" % affix.title() if affix else shade))
                if _shop_off[0] or not sell_to_shop(game, r, c, name, value):
                    skip_cell(grid, r, c, "shop")
                continue
        click(*game.to_screen(GRID_X[c], GRID_Y[r]))
        if not wait_for(game, dialog_open, 2.5):
            time.sleep(0.5)                                     # the game can drop a click made just after a dialog closed
            click(*game.to_screen(GRID_X[c], GRID_Y[r]))
            if not wait_for(game, dialog_open, 2.5):
                print("  the list dialog did not open, passing over this item (picture in no_dialog.jpg)")
                cv2.imwrite(os.path.join(HERE, "no_dialog.jpg"), game.grab())
                skip_cell(grid, r, c, "no dialog")
                continue
        time.sleep(0.15)
        wait_for(game, lambda i: unit_price(i) is not None, 1.5)     # the price can draw a moment after the dialog
        img = game.grab()
        p = unit_price(img)
        if p is None:
            print("  could not read the price, passing over this item (picture in no_price.jpg)")
            cv2.imwrite(os.path.join(HERE, "no_price.jpg"), img)
            tap("esc")
            skip_cell(grid, r, c, "no price")
            wait_for(game, lambda i: not dialog_open(i), 1.5)
            continue
        name, qty = item_name(img), quantity(img)
        if straight:
            if name == "unknown item":
                name = straight[2]
            if gems_set_in(img):                # read off the dialog already open, no second right-click
                print("  %s: its gems did not come out (no room in the warehouse?), passing over it" % name)
                skip_cell(grid, r, c, "gems")
                close_list(game)
                continue
        else:
            if jar_kept(name):              # the user's call: never list jars (Firegrease Jar, Lure Jar, ...)
                print("  %s: a jar, passing over it" % name)
                tap("esc")
                skip_cell(grid, r, c, "jar")
                wait_for(game, lambda i: not dialog_open(i), 1.5)
                continue
            if name == "unknown item":               # the user's keep rules cannot be checked (six Lure Jars went up this way)
                cv2.imwrite(os.path.join(HERE, "unknown_name.jpg"), img[NAME_BOX[1] - 60:NAME_BOX[3] + 60, NAME_BOX[0] - 60:NAME_BOX[2] + 200])
                print("  could not read the name, passing over this item (picture in unknown_name.jpg)")
                tap("esc")
                skip_cell(grid, r, c, "no name")
                wait_for(game, lambda i: not dialog_open(i), 1.5)
                continue
            if never_list(name):
                print("  %s: kept by the never-list, passing over it" % name)
                tap("esc")
                skip_cell(grid, r, c, "never list")
                remember_kept(grid, r, c, name)
                wait_for(game, lambda i: not dialog_open(i), 1.5)
                continue
            if kept_holy(grid, r, c, hover, GRID_X[c]):
                print("  %s: a holy item, its Sell holy items box is unticked, passing over it" % name)
                skip_cell(grid, r, c, "holy")
                close_list(game)
                continue
            if kept_favorite(grid, r, c):
                print("  %s: a favorite (bookmarked), its Sell favorite items box is unticked, passing over it" % name)
                skip_cell(grid, r, c, "favorite")
                close_list(game)
                continue
            rarity = kept_rarity(grid, r, c, hover, GRID_X[c], name)
            if rarity:
                print("  %s: %s %s item, its Sell %s items box is unticked, passing over it" % (
                    name, "an" if rarity[0] in "ae" else "a", rarity, rarity))
                skip_cell(grid, r, c, rarity)
                close_list(game)
                continue
            ticked = kept_by_affix(grid, r, c, name, gear, own_affixes) if qty == 1 else ""
            if ticked:
                print("  %s: gear your character can wear with %s, ticked in the affix list, so it is kept whatever "
                      "its Sell box says, passing over it" % (name, ticked))
                skip_cell(grid, r, c, "wearable")
                close_list(game)
                continue
            kept = jewelry(name) if qty == 1 else None
            colour = kept_colour(grid, r, c, name, gear) if not kept and qty == 1 else None     # jewelry too
            wearable = kept is None and qty == 1 and wearable_kept(grid, r, c, name, gear)   # the X and colour read off the
            # warehouse before the dialog blurred it. Before the shop and the gems: kept by the never-list whatever their
            # affixes, unless one is outside their list (other, off the popup); a colour they keeps, whatever its affixes
            if kept or colour or (wearable and not other):
                print("  %s: %s, passing over it" % (name, "Dominance or Retribution jewelry, kept" if kept
                      else "%s gear your character can wear, its Sell box is unticked" % colour if colour
                      else "gear your character can wear (no red X on it)"))
                skip_cell(grid, r, c, "wearable")
                close_list(game)
                continue
            if wearable:
                print("  %s: gear your character can wear, but its %s affix is not in your list, so it goes on" % (
                    name, other))
            if kept is False:
                print("  %s: jewelry of a colour whose Sell box is ticked, so it goes on" % name)
            tier = gem_tier(shot, GRID_X[c], name)
            keep_for = kept_gem(heads, tier, name)    # the popup gave no name, the dialog does
            if keep_for:
                print("  %s: a gem with %s, kept, passing over it" % (name, keep_for))
                skip_cell(grid, r, c, "kept gem")
                close_list(game)
                continue
            affix = affix or shop_affix(name)
            shade = None if affix or tier is not None or gem_named(name) else "gray" if gray_cell(grid, r, c) else (
                "green (rare)" if green_item(grid, r, c, name=name) else None)
            if affix or shade:                      # the user's call: these go to the shop, never up
                print("  %s: %s, selling it to the shop instead" % (name, "a %s affix" % affix.title() if affix else shade))
                tap("esc")
                wait_for(game, lambda i: not dialog_open(i), 1.5)
                if _shop_off[0] or not sell_to_shop(game, r, c, name, value):
                    skip_cell(grid, r, c, "shop")
                continue
            # the user (2026-11-18): "make it not remove the gems, sell items with gems socketed in them together, this is
            # faster". So an item with gems set in it is listed whole, as it is (the game puts each gem up beside it)
        slots = dialog_slots(img)
        if slots and slots[0] > slots[1]:
            print("  listing this needs %d slots but the limit is %d (an item with a gem takes two), %s" % (
                slots + ("passing over it until something sells" if keep else "stopping",)))
            tap("esc")
            if not keep:
                break
            skip_cell(grid, r, c, "slots")
            wait_for(game, lambda i: not dialog_open(i), 1.5)
            continue
        base, where, same, others = base_price(img, p, average, name)
        old = relist_price(name, average, cut, base)
        if others == 0:                         # user request, 2026-12-12: "if no one is selling one, dont sell it"
            print("  %s: %s, so it is not listed (looked at again in %d hours)%s" % (
                name, where, NO_MARKET_RECHECK // 3600, ", taken off at %d" % old if old else ""))
            tap("esc")
            skip_cell(grid, r, c, "no market")
            wait_for(game, lambda i: not dialog_open(i), 1.5)
            continue
        fair = lambda v: p / PRICE_SANITY <= v <= p * PRICE_SANITY
        if old and qty > 1 and not fair(old) and fair(old / qty):
            old = round(old / qty)                  # the list row showed the whole stack's price
        if old and old < 1000 and not fair(old):
            # the list row can lose the thousands ("1,242" read as 242), and a Gold Ship Sculpture went back up at the
            # same 1,242 every 15 minutes, losing the deposit each time: take the lister's own listing of it whose
            # price ends in the digits read
            import difflib
            whole = [l["price"] for l in read_json(LISTINGS, []) if (l.get("price") or 0) > 1000
                     and l["price"] % 1000 == old and fair(l["price"])
                     and difflib.SequenceMatcher(None, l["item"].lower(), name.lower()).ratio() >= 0.6]
            if whole:
                old = whole[-1]
        if old and (others or same):
            # the market read: a listing taken off goes back up by it alone, under the current lowest by the user's margin,
            # never off its own old price (user request, 2026-12-11: "it should stop dropping", after a Gem Lizard Dagger went
            # 828, 786, 746, 708, 672 in an hour on 2026-12-09 with the next seller at 872; 2026-12-12: "i want u to
            # list items under the current lowst market price by the margin i set")
            where = "taken off at %d, listing again by the market (%s)" % (old, where)
        elif old and fair(old):                 # the market did not read: the old way, never above where a fresh
            # listing starts (a Retribution Ring of the kind that sells near 260 went back up at 381, off a price it got
            # from the kind that sells near 520)
            base, where = min(old, base), "taken off at %d, listing again for less (%s)" % (old, where)
        elif old:                               # most likely a misread price: go by the game's guess, still listing it now
            where = "taken off at %d, too far from the game's guess of %d to go by, so %s" % (old, p, where)
        elif relist_waiting(count):
            print("  %s was not delisted, and the delisted items go back up first: passing over it for now" % name)
            tap("esc")
            skip_cell(grid, r, c, "relist first")
            wait_for(game, lambda i: not dialog_open(i), 1.5)
            continue
        gems = gems_set_in(img)
        target = same if same and base == same else new_price(base, cut)
        if value:
            where += ", vendor pays %d" % value
            # never bring in less after the fee than a vendor pays (the user's call: a Gold Ship Sculpture at 1,005 brought in
            # 904 against the vendor's 898). The popup's Value is taken as the whole stack's, the lower floor if it is not
            least = math.ceil(round(value / (qty * (1 - FEE)), 6))
            if target < least:
                where += ", and %d would bring in less, so no lower than %d" % (target, least)
                target = least
                floor = read_json(FLOOR, [])
                if [name, target] not in floor:     # left up if it does not sell: listing it again could not lower it
                    write_json(FLOOR, floor + [[name, target]])
        # the whole stack (gear never stacks). qty stays the count the dialog opened at, for the floor above and the
        # keep rules: Value 9 on a Potent Healing Elixir is one elixir's
        units = qty if gems or is_gear(name) else max_quantity(game, qty)
        print("  %s x%d: %s, listing at %d" % (name, units, where, target))   # the dialog's left side is the Market
        # Trend (other sellers' prices), not other items queued: a note about queued items read those coins
        click(*game.to_screen(*PRICE_CLICK))
        time.sleep(0.1)
        key("ctrl", True)
        tap("a")
        key("ctrl", False)
        for ch in str(target):
            tap(ch)
        if not wait_for(game, lambda i: unit_price(i) == target, 1.5):      # read until it matches: the caret blinks over digits
            # grab first and read after: with slow reads each look came late and all three caught the caret, read as a
            # 1 on the end (232 read 2321, 2026-10-23 17:16). Frames 0.15 s apart for 1.2 s include one without it
            frames = []
            for _ in range(8):
                frames.append(game.grab())
                time.sleep(0.15)
            reads = [unit_price(f) for f in frames]
            low = min([n for n in reads if n] or [0])           # the caret only adds a digit, so the lowest read is clean
            # the game holds some items at a minimum price: the field then steadily reads a number above ours, and never
            # above its own guess (a key typed twice would put it far above)
            if target in reads:
                pass
            elif low and reads.count(low) >= 2 and target < low <= p:
                print("  the game holds the price at its minimum of %d, listing at that" % low)
                target = low
                floor = read_json(FLOOR, [])
                if [name, target] not in floor:
                    write_json(FLOOR, floor + [[name, target]])
            else:
                print("  the price field does not read %d (it reads %s), cancelling this item (picture in bad_price.jpg)" % (target, reads))
                cv2.imwrite(os.path.join(HERE, "bad_price.jpg"), game.grab())
                skip.add((page_of(grid), r, c))
                close_list(game)
                continue
        if stop_pressed():
            tap("esc")
            break
        def press_list():
            """Press List and wait for the dialog to close, keeping the first second of frames: the game's reason for
            refusing a listing may show only briefly (Dried Flower Knot is refused at 600, its minimum)."""
            start = time.time()
            click(*game.to_screen(*LIST_BUTTON))
            park(game)
            return wait_for(game, lambda i: (time.time() - start < 1.2 and seen.append(i)) or not dialog_open(i), 3.0)
        seen = []
        ready = game.grab()                                         # the dialog as List is pressed
        closed = press_list()
        said = "" if closed else refusal(seen)
        held = None if closed or said else unit_price(game.grab())
        if not closed and held and target < held <= max(p, base):
            # some items only show their minimum once List is pressed: the field jumps up to it and the dialog stays
            # open (Dried Flower Knot typed at 594 went to 600), so List again at that
            print("  the game raised the price to its minimum of %d on List, listing at that" % held)
            target = held
            floor = read_json(FLOOR, [])
            if [name, target] not in floor:
                write_json(FLOOR, floor + [[name, target]])
            closed = press_list()
            said = "" if closed else refusal(seen)
        if not closed:
            # the game can refuse a price under its minimum, or an item it never lists: pass over this item instead of
            # stopping the whole run
            if said:
                print("  the game will not list it (\"%s\"), passing over it from now on" % said)
            else:
                print("  the dialog did not close after List, passing over this item (picture in not_listed.jpg, the "
                      "moments after List in not_listed_1.jpg and on)")
                cv2.imwrite(os.path.join(HERE, "not_listed.jpg"), game.grab())
                for n, frame in enumerate(seen[::max(1, len(seen) // 4)][:6]):
                    cv2.imwrite(os.path.join(HERE, "not_listed_%d.jpg" % (n + 1)), frame)
            skip_cell(grid, r, c, "never list" if said else "not listed")
            close_list(game)
            continue
        # when the count stays put, the cell it came from tells: one that went up as another sold left it empty (a
        # Fearless Boots at 218, 2026-10-20 21:48). The list cannot tell: a Fearless Boots with gems at 378 was "listed"
        # 20 times (21:37 to 21:45) while it stayed in the warehouse, as the two at 243 passed for its split listing
        shut, queued = time.time(), False
        if count and not wait_for(game, lambda i: (time.time() - shut < 2.0 and len(seen) < 30 and seen.append(i))
                                  or (listed_count(i) or count)[0] > count[0], 8.0) \
                and holds_item(cv2.cvtColor(game.grab(), cv2.COLOR_BGR2GRAY), r, c) \
                and not (queued := queued_row(game.grab(), target)):
            # the dialog can close without the item going up: a Mandrake Silver Ring was "listed" 42 times in a row
            # (2026-10-20 17:36 to 17:41) while the list stayed at 11/15 and no other item went up. The count can be
            # slow to rise, so it gets 8 seconds: an Emissary Gauntlets at 18:13 still showed 11/15 after 2.5 seconds
            # but had gone up, as the next listing made it 13/15
            print("  the dialog closed but the list stayed at %d/%d, so it did not go up: passing over this item for "
                  "%d minutes (picture in not_listed.jpg, the moments after List in not_listed_1.jpg and on)"
                  % (count + (STAY_FOR // 60,)))
            cv2.imwrite(os.path.join(HERE, "not_listed.jpg"), game.grab())
            cv2.imwrite(os.path.join(HERE, "not_listed_dialog.jpg"), ready)
            # the game's reason may show only for a moment, as List is pressed or just after the dialog closes (items
            # with gems at 378 to 651 were turned away this way, 2026-10-20 21:54 to 22:22, with slots to spare and
            # nothing shown in the frames after List)
            for n, frame in enumerate(seen[::max(1, len(seen) // 8)][:10]):
                cv2.imwrite(os.path.join(HERE, "not_listed_%d.jpg" % (n + 1)), frame)
            skip_cell(grid, r, c, "did not go up")
            continue
        done += 1
        print("  listed (the game shows it as Queued, still in the warehouse for now)" if queued else "  listed")
        _skip.pop((page_of(grid), r, c), None)  # a note left on this cell would hold back what lands in it next
        if queued:
            skip_cell(grid, r, c, "queued")     # its picture stays in the cell until the game puts it up
        log_sale("listed", name, units, base, target)
        listings = read_json(LISTINGS, [])
        listings.append({"item": name, "qty": units, "price": target, "suggested": base,
                         # no average for an item with gems: it comes back bare, with an average far below the one that
                         # counted its gems, and relist_price took it for another kind (a Crusade Sabatons taken off at
                         # 195 off a 361 average came back at 238 and went up again at 214, holding two slots meanwhile)
                         "average": None if gems else average,
                         "market": others,   # the lowest other seller then (0: nobody else), for cheapest_listing
                         "at": time.time()})
        write_json(LISTINGS, listings)
        time.sleep(0.2)
    if stop_pressed():
        print("stopped")
    print("listed %d item(s)" % done)
    return done


# ------------------------------------------------------------------ window
def beside_game():
    """Top left corner for the window: on a monitor the game is not on, when there is one."""
    import win32api
    game = find_window("Mistfall Hunter")
    screens = [m[2] for m in win32api.EnumDisplayMonitors()]
    for left, top, right, bottom in screens:
        if not game or not (left <= game["left"] + game["width"] // 2 < right and top <= game["top"] + game["height"] // 2 < bottom):
            return left + 120, top + 120
    return screens[0][0] + 120, screens[0][1] + 120


def window():
    """Control panel for the lister running as administrator in the background: start, stop, status, sales and log."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    import csv
    import tkinter as tk
    from tkinter import ttk

    root = tk.Tk()
    root.title("Mistfall Auction Lister")
    try:
        root.iconbitmap(os.path.join(ASSETS, "icon.ico"))
    except Exception:
        pass
    root.geometry("900x670+%d+%d" % beside_game())
    root.minsize(640, 420)
    pct, most = tk.StringVar(value="%g" % (CUT * 100)), tk.StringVar(value="5")
    keep = tk.BooleanVar(value=True)
    show = tk.BooleanVar(value=read_json(SETTINGS, {}).get("overlay", True))
    top = ttk.Frame(root, padding=(12, 10))
    top.pack(fill="x")
    ttk.Label(top, text="Lower the price by").grid(row=0, column=0, sticky="w")
    ttk.Spinbox(top, from_=0, to=89, width=5, textvariable=pct).grid(row=0, column=1, padx=6)
    ttk.Label(top, text="percent").grid(row=0, column=2, sticky="w")
    ttk.Checkbutton(top, text="Keep the list full (watch for sales)", variable=keep).grid(row=1, column=0, columnspan=3, sticky="w", pady=4)
    ttk.Label(top, text="Otherwise stop after").grid(row=2, column=0, sticky="w")
    ttk.Spinbox(top, from_=1, to=15, width=5, textvariable=most).grid(row=2, column=1, padx=6)
    ttk.Label(top, text="items").grid(row=2, column=2, sticky="w")

    def save_show():
        write_json(SETTINGS, dict(read_json(SETTINGS, {}), overlay=show.get()))
    ttk.Checkbutton(top, text="Show the countdown on the game", variable=show, command=save_show).grid(row=3, column=0, columnspan=3, sticky="w", pady=4)
    first_tab = tk.BooleanVar(value=read_json(SETTINGS, {}).get("first_tab", False))

    def save_first_tab():                      # the running lister reads it within a few seconds (start_first_tab)
        write_json(SETTINGS, dict(read_json(SETTINGS, {}), first_tab=first_tab.get()))
    ttk.Checkbutton(top, text="Start from the first warehouse tab and go forward (unticked: from the last, going back)",
                    variable=first_tab, command=save_first_tab).grid(
        row=7, column=0, columnspan=5, sticky="w", pady=4)
    wearable = tk.BooleanVar(value=read_json(SETTINGS, {}).get("wearable", True))

    def save_wearable():                       # the running lister reads it within a few seconds (sell_wearable)
        write_json(SETTINGS, dict(read_json(SETTINGS, {}), wearable=wearable.get()))
    gear_box = ttk.LabelFrame(top, text="Sell gear your character can wear (gear with a red X always sells)", padding=(8, 2))
    gear_box.grid(row=8, column=0, columnspan=5, sticky="w", pady=4)
    colour_vars = {k: tk.BooleanVar(value=read_json(SETTINGS, {}).get("sell_%s_gear" % k, d)) for k, d in SELL_COLOURS.items()}

    def save_colours():                        # the running lister reads it within a few seconds (sell_colour)
        write_json(SETTINGS, dict(read_json(SETTINGS, {}), **{"sell_%s_gear" % k: v.get() for k, v in colour_vars.items()}))
    for i, k in enumerate(SELL_COLOURS):
        ttk.Checkbutton(gear_box, text=k.title(), variable=colour_vars[k], command=save_colours).grid(
            row=0, column=i, sticky="w", padx=6)
    ttk.Checkbutton(gear_box, text="Green and gray", variable=wearable, command=save_wearable).grid(
        row=0, column=len(SELL_COLOURS), sticky="w", padx=6)
    # the user (2026-12-05): "Make drop down menu clickable boxes", then "add dropdown for other dont sell lists". Each long
    # list of boxes opens from a dropdown button as a panel that stays open while ticking (a menu closes on every click)
    lists = ttk.Frame(top)
    lists.grid(row=6, column=0, columnspan=5, sticky="w", pady=4)
    panels = []                                # each dropdown's close, so opening one shuts the other

    def dropdown(row, label, note, names, variables, save, cols):
        """A label, an "n of m ticked" button that opens a panel of boxes (names: key to text), and a note."""
        ttk.Label(lists, text=label).grid(row=row, column=0, sticky="w", pady=2)
        button = ttk.Button(lists, width=24)
        button.grid(row=row, column=1, sticky="w", padx=8, pady=2)
        ttk.Label(lists, text=note).grid(row=row, column=2, sticky="w", pady=2)
        state = {"win": None}

        def summary():
            button.config(text="%d of %d ticked  \u25be" % (sum(v.get() for v in variables.values()), len(variables)))

        def changed():
            save()
            summary()

        def close(event=None):
            if state["win"] is not None:
                state["win"].destroy()
                state["win"] = None

        def set_all(on):
            for v in variables.values():
                v.set(on)
            changed()

        def toggle():
            if state["win"] is not None:        # the button opens and closes it
                close()
                return
            for shut in panels:
                shut()
            # a frame laid over the window's other boxes: the pop-up window it was showed nothing on a real click
            # (user request, 2026-12-06: "these drop down menus dont work"), and this one cannot fall behind or come loose
            body = state["win"] = ttk.Frame(root, padding=(10, 8), relief="solid", borderwidth=1)
            rows = -(-len(names) // cols)
            for i, (key, text) in enumerate(names.items()):     # down each column
                ttk.Checkbutton(body, text=text, variable=variables[key], command=changed).grid(
                    row=i % rows, column=i // rows, sticky="w", padx=6, pady=1)
            foot = ttk.Frame(body)
            foot.grid(row=rows, column=0, columnspan=cols, sticky="ew", pady=(8, 0))
            ttk.Button(foot, text="Tick all", command=lambda: set_all(True)).pack(side="left")
            ttk.Button(foot, text="Untick all", command=lambda: set_all(False)).pack(side="left", padx=6)
            ttk.Button(foot, text="Done", command=close).pack(side="right")
            root.update_idletasks()
            body.place(x=button.winfo_rootx() - root.winfo_rootx(),
                       y=button.winfo_rooty() - root.winfo_rooty() + button.winfo_height())
            body.lift()
        button.config(command=toggle)
        panels.append(close)
        summary()

    root.bind("<Escape>", lambda e: [shut() for shut in panels], add="+")
    kept_now = read_json(SETTINGS, {}).get("keep_gem_affixes", list(DEFAULT_KEPT_AFFIXES))
    affix_vars = {a: tk.BooleanVar(value=a in kept_now) for a in KEEP_GEM_AFFIXES}

    def save_affixes():                        # the running lister reads it within a few seconds (keep_gem_affixes)
        write_json(SETTINGS, dict(read_json(SETTINGS, {}), keep_gem_affixes=[a for a, v in affix_vars.items() if v.get()]))
    dropdown(0, "Don't sell gems with these affixes", "(a gem with any affix not ticked is sold)",
             {a: AFFIX_SHOWN.get(a, a.title()) for a in KEEP_GEM_AFFIXES}, affix_vars, save_affixes, 4)
    # the user (2026-12-06): "sell keys elixirs soothing elixisrs should also be in checkbox drop down". Their Sell boxes
    # are boxes in this dropdown now, ticked to keep, and still the "keys", "elixirs" and "sell_soothing" settings
    sold_anyway = read_json(SETTINGS, {}).get("sell_anyway", [])
    boxed = {"(keys)": ("Keys", "keys", True), "(elixirs)": ("Elixirs", "elixirs", False),
             "(soothing)": ("Soothing elixirs", "sell_soothing", SELL_SOOTHING)}
    never_vars = {k: tk.BooleanVar(value=not read_json(SETTINGS, {}).get(key, d)) for k, (_, key, d) in boxed.items()}
    never_vars.update({k: tk.BooleanVar(value=k not in sold_anyway) for k in never_entries()})

    def save_never():                          # the running lister reads it within a few seconds (sell_anyway and so on)
        write_json(SETTINGS, dict(read_json(SETTINGS, {}), sell_anyway=[k for k in never_entries() if not never_vars[k].get()],
                                  **{key: not never_vars[k].get() for k, (_, key, _) in boxed.items()}))
    names = {k: text for k, (text, _, _) in boxed.items()}
    names.update({k: never_name(k) for k in never_entries()})
    dropdown(1, "Don't sell these items", "(ticked: kept; untick one to sell it)", names, never_vars, save_never, 3)
    # the user (2026-12-06): "put these in check box drop down, reorder so red is on top". The Sell legendary, epic,
    # excellent, holy and favorite items boxes, rarest first; ticked still means sold, and the settings are the same
    kinds = {"holy": ("Holy items (red)", "sell_holy", SELL_HOLY),
             "legendary": ("Legendary items (gold)", "sell_legendary", SELL_LEGENDARY),
             "epic": ("Epic items (purple)", "sell_epic", SELL_RARITY["epic"]),
             "excellent": ("Excellent items (blue)", "sell_excellent", SELL_RARITY["excellent"]),
             "favorites": ("Favorite items (bookmarked)", "sell_favorites", SELL_FAVORITES)}
    kind_vars = {k: tk.BooleanVar(value=read_json(SETTINGS, {}).get(key, d)) for k, (_, key, d) in kinds.items()}

    def save_kinds():                          # the running lister reads them within a few seconds (sell_holy and so on)
        write_json(SETTINGS, dict(read_json(SETTINGS, {}), **{key: kind_vars[k].get() for k, (_, key, _) in kinds.items()}))
    dropdown(2, "Sell these items", "(ticked: sold; unticked: kept)", {k: text for k, (text, _, _) in kinds.items()},
             kind_vars, save_kinds, 1)
    buttons = ttk.Frame(top)
    buttons.grid(row=0, column=3, rowspan=6, padx=24, sticky="n")
    state_text = tk.StringVar(value="")
    totals = tk.StringVar(value="")
    ttk.Label(root, textvariable=state_text, padding=(12, 2), font=("Segoe UI", 11, "bold")).pack(fill="x")
    ttk.Label(root, textvariable=totals, padding=(12, 0)).pack(fill="x")
    tabs = ttk.Notebook(root)
    tabs.pack(fill="both", expand=True, padx=12, pady=10)
    sales_tab, log_tab = ttk.Frame(tabs), ttk.Frame(tabs)
    tabs.add(sales_tab, text="Sales")
    tabs.add(log_tab, text="Log")
    cols = [("time", "Time", 150), ("event", "Event", 80), ("item", "Item", 260), ("qty", "Qty", 45),
            ("suggested", "Suggested", 85), ("price", "Listed at", 85), ("gold", "Gold received", 105)]
    table = ttk.Treeview(sales_tab, columns=[c[0] for c in cols], show="headings")
    for name, head, width in cols:
        table.heading(name, text=head)
        table.column(name, width=width, anchor="w" if name in ("time", "event", "item") else "e")
    bar = ttk.Scrollbar(sales_tab, orient="vertical", command=table.yview)
    table.configure(yscrollcommand=bar.set)
    bar.pack(side="right", fill="y")
    table.pack(fill="both", expand=True)
    box = tk.Text(log_tab, state="disabled", wrap="word")
    box.pack(fill="both", expand=True)
    seen = {"sales": None, "log": None}

    flash = {"text": "", "until": 0}

    def note(text):
        """Show a message for a few seconds in place of the status."""
        flash.update(text=text, until=time.time() + 6)
        state_text.set(text)

    def start():
        try:
            cut, limit = float(pct.get()) / 100, int(most.get())
        except ValueError:
            note("Enter numbers for the percent and the item count.")
            return
        if not 0 <= cut < 0.9:
            note("The percent must be from 0 to 89.")
            return
        if not task_installed():
            if relaunch_as_admin(["--install", "--log", os.path.join(HERE, "live_run.log")]):
                note("Setting up: click Yes on the Windows prompt (once), then press Start again.")
            else:
                note("Windows did not set up the lister.")
            return
        if os.path.exists(STOP_FILE):
            os.remove(STOP_FILE)
        threading.Thread(target=send_job, args=({"max": limit, "keep": keep.get(), "cut": cut, "now": True, "sweep_gems": False,
                               "sell": True},),
                         daemon=True).start()
        note("Starting (the first start after a restart takes about 15 seconds)...")

    def stop():
        open(STOP_FILE, "w").close()
        note("Stopping...")

    def gems():
        if os.path.exists(STOP_FILE):
            os.remove(STOP_FILE)
        threading.Thread(target=send_job, args=({"gems": True},), daemon=True).start()
        note("Removing gems on every warehouse page (open the auction house Sell tab, hands off the mouse; F12 stops)...")

    ttk.Button(buttons, text="Start", command=start).pack(fill="x")
    ttk.Button(buttons, text="Stop", command=stop).pack(fill="x", pady=6)
    ttk.Button(buttons, text="Remove gems", command=gems).pack(fill="x")

    def gray_to_shop():                        # user request, 2026-12-06: "sell all gray items to shop"; 2026-12-08: green too
        if os.path.exists(STOP_FILE):
            os.remove(STOP_FILE)
        threading.Thread(target=send_job, args=({"shop": True, "gray_only": True},), daemon=True).start()
        note("Selling every gray and green item to the shop, page by page (open the auction house Sell tab, hands off the mouse; "
             "F12 stops)...")

    ttk.Button(buttons, text="Sell gray and green to shop", command=gray_to_shop).pack(fill="x", pady=6)

    def refresh_sales():
        try:
            stamp = os.path.getmtime(SALES)
        except OSError:
            return
        if stamp == seen["sales"]:
            return
        seen["sales"] = stamp
        try:
            with open(SALES, newline="", encoding="utf-8") as f:
                rows = list(csv.reader(f))[1:]
        except OSError:
            return
        table.delete(*table.get_children())
        for row in sorted(rows, key=lambda r: r[0] if r else "", reverse=True)[:500]:          # newest first, also for sales read late
            table.insert("", "end", values=row)
        today = [r for r in rows if r and r[0].startswith(time.strftime("%Y-%m-%d"))]
        n, gold = sales_today()
        totals.set("Today: sold %d item(s) for %s gold after the fee, listed %d, did not sell %d." % (
            n, "{:,}".format(gold), sum(r[1] == "listed" for r in today), sum(r[1] == "not sold" for r in today)))

    def refresh_log():
        path = os.path.join(HERE, "live_run.log")
        try:
            stamp = os.path.getmtime(path)
        except OSError:
            return
        if stamp == seen["log"]:
            return
        seen["log"] = stamp
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                lines = [ln for ln in f.readlines()[-400:] if "warn" not in ln.lower() and "self.sct" not in ln]
        except OSError:
            return
        box.config(state="normal")
        box.delete("1.0", "end")
        box.insert("end", "".join(lines[-200:]))
        box.see("end")
        box.config(state="disabled")

    def refresh():
        st = read_json(STATUS, {})
        if not server_running():
            text = "The lister is not running. Press Start."
        else:
            text = st.get("text", "") or st.get("state", "")
            if st.get("next"):
                text += ". Next check in %d:%02d." % divmod(max(0, int(st["next"] - time.time())), 60)
            text = text[:1].upper() + text[1:]
        state_text.set(flash["text"] if time.time() < flash["until"] else text)
        refresh_sales()
        refresh_log()
        root.after(500, refresh)

    refresh()
    def quit_app():
        """X exits the whole app: stop the job, shut the lister server down (like --quit), close the window."""
        try:
            open(STOP_FILE, "w").close()
            with open(JOB, "w", encoding="utf-8") as f:
                json.dump({"quit": True}, f)
        except OSError:
            pass
        root.destroy()
    root.protocol("WM_DELETE_WINDOW", quit_app)
    root.mainloop()


# ------------------------------------------------------------------ overlay on the game
def overlay_text(st, sold):
    """One line for the overlay, or "" to hide it (no job, or the auction house is not open)."""
    state = st.get("state")
    if state in (None, "idle", "away", "loading") or not server_running():
        return ""
    parts = ["Auction lister"]
    nxt = st.get("next")
    if state == "working":
        parts.append(st.get("text", "working"))
    elif state == "quiet":
        parts.append("takes the game forward when the mouse and keyboard are still")
    elif nxt:
        parts.append("next check in %d:%02d" % divmod(max(0, int(nxt - time.time())), 60))
    if state == "watching":
        parts.append("list " + st.get("text", "").split("list ", 1)[-1].split(",")[0].replace("full ", ""))
    elif state in ("no items", "background"):
        parts.append(st.get("text", ""))
    if sold[0]:
        parts.append("sold %d today for %s gold" % (sold[0], "{:,}".format(sold[1])))
    return "   |   ".join(p for p in parts if p)


def uncovered(w):
    """True when nothing covers the strip of the game under the overlay."""
    import win32gui
    for gx in (OVERLAY_AT[0] - 300, OVERLAY_AT[0], OVERLAY_AT[0] + 300):
        x = int(w["left"] + gx * w["width"] / REF_W)
        y = int(w["top"] + (OVERLAY_AT[1] + 45) * w["height"] / REF_H)
        try:
            if win32gui.GetAncestor(win32gui.WindowFromPoint((x, y)), 2) != w["hwnd"]:      # root window
                return False
        except Exception:
            return False
    return True


def overlay():
    """A click-through strip at the top centre of the game: what the lister does and when it looks next."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    import tkinter as tk
    import win32con
    import win32gui
    root = tk.Tk()
    root.overrideredirect(True)
    root.withdraw()
    root.configure(bg="#15120c")
    label = tk.Label(root, text="", fg="#e9c46a", bg="#15120c", font=("Segoe UI", 14), padx=18, pady=6)
    label.pack()
    root.update_idletasks()
    hwnd = win32gui.GetParent(root.winfo_id()) or root.winfo_id()
    win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE) |
                           win32con.WS_EX_LAYERED | win32con.WS_EX_TRANSPARENT | win32con.WS_EX_TOOLWINDOW |
                           win32con.WS_EX_NOACTIVATE | win32con.WS_EX_TOPMOST)
    win32gui.SetLayeredWindowAttributes(hwnd, 0, 225, win32con.LWA_ALPHA)
    state = {"shown": False, "sold": (0, 0), "sold_at": 0, "game": None, "game_at": 0, "idle_since": time.time()}

    def hide():
        if state["shown"]:
            win32gui.ShowWindow(hwnd, win32con.SW_HIDE)
            state["shown"] = False

    def tick_():
        now = time.time()
        if not server_running():
            if now - state["idle_since"] > 30:     # the server is gone
                root.destroy()
                return
        else:
            state["idle_since"] = now
        if now - state["sold_at"] > 10:
            state["sold"], state["sold_at"] = sales_today(), now
        if now - state["game_at"] > 5 or not state["game"]:
            state["game"], state["game_at"] = find_window("Mistfall Hunter"), now
        w = state["game"]
        text = overlay_text(read_json(STATUS, {}), state["sold"]) if read_json(SETTINGS, {}).get("overlay", True) else ""
        if not (text and w and win32gui.IsWindow(w["hwnd"]) and not win32gui.IsIconic(w["hwnd"]) and uncovered(w)):
            hide()
        else:
            if label.cget("text") != text:
                label.config(text=text)
                root.update_idletasks()
            width, height = label.winfo_reqwidth(), label.winfo_reqheight()
            x = int(w["left"] + OVERLAY_AT[0] * w["width"] / REF_W - width / 2)
            y = int(w["top"] + OVERLAY_AT[1] * w["height"] / REF_H - height / 2)
            win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, x, y, width, height,
                                  win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW)
            state["shown"] = True
        root.after(250, tick_)

    tick_()
    root.mainloop()


def look_at_trading_record(game):
    """Read the Trading Record into the sales log now (it also saves trading_record.png), then go back to the Sell tab."""
    global _target
    _target = game.rect["hwnd"]
    try:
        if not in_front(game) and not take_front_when_quiet(game, "to read the Trading Record"):
            return
        if auction_showing(game.grab()):
            record_sales(game)
        else:
            print("the auction house is not open")
    except NotInFront:
        print("the game stopped being the front window")
    finally:
        give_back(game)
        _target = None
        status("idle", "no job running")


def look_at_inventory(game):
    """Save a picture of the Sell tab's Inventory (inventory.jpg), then go back to the Warehouse."""
    global _target
    _target = game.rect["hwnd"]
    try:
        take_front(game)
        if not auction_showing(game.grab()):
            print("the auction house is not open")
            return
        click(*game.to_screen(1660, 218))
        park(game)
        time.sleep(1.0)
        cv2.imwrite(os.path.join(HERE, "inventory.jpg"), game.grab())
        print("saved inventory.jpg")
        click(*game.to_screen(*WAREHOUSE_CLICK))
        park(game)
        wait_for(game, warehouse_showing, 2.0)
        for i in range(len(PAGE_TABS)):              # and each warehouse page, as warehouse_page1.jpg and on
            if open_page(game, i):
                cv2.imwrite(os.path.join(HERE, "warehouse_page%d.jpg" % (i + 1)), game.grab())
        print("saved the warehouse pages")
    except (NotInFront, Disturbed, InputBlocked) as e:
        print("could not look at the inventory: %s" % (str(e) or type(e).__name__))
    finally:
        give_back(game)
        _target = None
        status("idle", "no job running")


PURCHASE_TAB_CLICK = (150, 142)                # "Purchase", left of Sell
PURCHASE_RARITY_BOX = (485, 205, 600, 255)     # "Rarity" above the Purchase tab's item cards (purchase_items.png)
PURCHASE_CARDS = (485, 280, 2480, 1340)        # the item cards: two columns of six, name on the left, lowest price right
PURCHASE_LIST_MIDDLE = (1480, 800)             # the mouse wheel scrolls the cards here


PURCHASE_SIDE_BOX = (60, 200, 470, 1300)       # the categories down the left: Weapon, Armor, Affix Gem, Item and theirs
PURCHASE_TOP_RARITY = (850, 229)               # the last (red) Rarity diamond, ticked in purchase_items.png


def purchase_showing(img):
    return bool(re.search(r"rarity", read_text(img, PURCHASE_RARITY_BOX), re.I))


def purchase_side(img, words):
    """Centre of the category on the left that reads words ("item"), or has a word of the pattern words, or None."""
    x1, y1, x2, y2 = PURCHASE_SIDE_BOX
    for box, text, conf in reader().readtext(cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY), detail=1):
        t = text.lower().strip()
        if conf > 0.3 and (t == words or (len(words) > 4 and re.search(words, t))):
            xs, ys = [p[0] for p in box], [p[1] for p in box]
            return round(x1 + (min(xs) + max(xs)) / 2), round(y1 + (min(ys) + max(ys)) / 2)
    return None


def top_rarity_ticked(img):
    """The ticked diamond has a white outline: about 200 white pixels round it, none when it is not ticked."""
    x, y = PURCHASE_TOP_RARITY
    return int((img[y - 21:y + 21, x - 20:x + 20].min(axis=2) > 200).sum()) > 50


def purchase_filter(game, sub):
    """Open Item, then its sub category sub ("wildfire" for Materials & Wildfire Relics), and tick the top rarity,
    as the user had it for Gem of the Gods. The Purchase tab comes up on Weapon, Sword and Shield."""
    img = game.grab()
    if not purchase_side(img, sub):
        at = purchase_side(img, "item")
        if not at:
            print("no Item category on the left")
            return False
        click(*game.to_screen(*at))
        park(game)
        time.sleep(1.5)
        img = game.grab()
    at = purchase_side(img, sub)
    if not at:
        print("no %s category under Item" % sub)
        return False
    click(*game.to_screen(*at))
    park(game)
    time.sleep(1.5)
    if not top_rarity_ticked(game.grab()):
        click(*game.to_screen(*PURCHASE_TOP_RARITY))
        park(game)
        time.sleep(1.5)
    return True


def purchase_card(img, item):
    """Centre of the name on the Purchase card that reads like item, or None when no card in view does."""
    x1, y1, x2, y2 = PURCHASE_CARDS
    best = None
    for box, text, conf in reader().readtext(cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY), detail=1):
        r = difflib.SequenceMatcher(None, text.lower(), item.lower()).ratio()
        if conf > 0.2 and r >= 0.75 and (best is None or r > best[0]):
            xs, ys = [p[0] for p in box], [p[1] for p in box]
            best = (r, round(x1 + (min(xs) + max(xs)) / 2), round(y1 + (min(ys) + max(ys)) / 2))
    return best[1:] if best else None


def purchase_dialog_open(img):
    """The Purchase dialog a card opens (purchase_detail.png). Its button is Space, so it must not be left up."""
    return bool(re.search(r"purchase", read_text(img, TITLE_BOX), re.I))


def close_purchase(game):
    """Close the Purchase dialog with Esc, looking again before each further Esc (one on the auction house closes it)."""
    for _ in range(TRIES):
        if not purchase_dialog_open(game.grab()):
            return True
        tap("esc")
        if wait_for(game, lambda i: not purchase_dialog_open(i), 1.5):
            print("closed the Purchase dialog")
            return True
    return False


def purchase_close(game):
    """Close a Purchase dialog left open (the 02:06 look on 2026-11-21 left one up) and go back to the Sell tab."""
    global _target
    _target = game.rect["hwnd"]
    try:
        while not stop_pressed() and quiet_for() < QUIET:
            time.sleep(0.25)
        if stop_pressed() or not take_front(game):
            return
        if close_purchase(game) and auction_showing(game.grab()):
            back_to_sell(game)
        else:
            print("the Purchase dialog did not close (picture in purchase_close.png)")
            cv2.imwrite(os.path.join(HERE, "purchase_close.png"), game.grab())
    except (NotInFront, Disturbed, InputBlocked) as e:
        print("could not close the Purchase dialog: %s" % (str(e) or type(e).__name__))
    finally:
        give_back(game)
        _target = None
        status("idle", "no job running")


def purchase_look(game, item):
    """Open the Purchase tab, click the card of item and save what that shows (purchase_tab.png, purchase_detail.png),
    buying nothing: a first look at the screen a buy goes through (user request, 2026-11-21: "have lister buy gem of the gods
    bottom right at 66k")."""
    global _target
    _target = game.rect["hwnd"]
    try:
        end = time.time() + 600                  # the user may be using the auction house by hand: wait for them, up to 10 minutes
        while True:
            while not stop_pressed() and quiet_for() < QUIET:
                time.sleep(0.25)
            if stop_pressed() or not take_front(game):     # even when in front, so a hand on the mouse stops it
                return
            img = game.grab()
            if dialog_open(img):                 # the listing run's Valor Agate dialog was left up at 01:54 on 2026-11-21
                print("closing a list dialog left open")
                close_list(game)
                img = game.grab()
            if purchase_dialog_open(img):
                print("closing a Purchase dialog left open")
                close_purchase(game)
                img = game.grab()
            if auction_showing(img):
                break
            give_back(game)
            if time.time() > end:
                print("the auction house was not open (or a dialog was over it) for 10 minutes, giving up")
                return
            idle(10)
        click(*game.to_screen(*PURCHASE_TAB_CLICK))
        park(game)
        if not wait_for(game, purchase_showing, 3.0):
            print("the Purchase tab did not open")
        time.sleep(1.0)
        if not purchase_filter(game, "materials|wildfire|relics"):   # its name scrolls: "nstruction Materials & Wildf"
            cv2.imwrite(os.path.join(HERE, "purchase_tab.png"), game.grab())
            return
        img = game.grab()
        cv2.imwrite(os.path.join(HERE, "purchase_tab.png"), img)
        at = purchase_card(img, item)
        for _ in range(3):
            if at or stop_pressed():
                break
            wheel(game, *PURCHASE_LIST_MIDDLE, -10)
            park(game)
            time.sleep(1.0)
            img = game.grab()
            at = purchase_card(img, item)
        if not at:
            cv2.imwrite(os.path.join(HERE, "purchase_tab.png"), img)
            print("no %s card on the Purchase tab (picture in purchase_tab.png)" % item)
            return
        print("found the %s card at %s, opening it" % (item, at))
        click(*game.to_screen(*at))
        park(game)
        time.sleep(2.0)
        cv2.imwrite(os.path.join(HERE, "purchase_detail.png"), game.grab())
        print("saved purchase_tab.png and purchase_detail.png, bought nothing")
        close_purchase(game)                 # Space presses its Purchase button: never leave it up
        back_to_sell(game)
    except (NotInFront, Disturbed, InputBlocked) as e:
        print("could not look at the Purchase tab: %s" % (str(e) or type(e).__name__))
    finally:
        give_back(game)
        _target = None
        status("idle", "no job running")


GEMS_ENTRY = "remove all gems"                 # the entry the user's Remove gems button presses in an item's right-click menu


def menu_entry(img, x, y, words):
    """Centre of the entry reading these words in the menu a right-click at (x, y) opened, or None (no such entry)."""
    import difflib
    x1, y1, x2, y2 = max(0, x - 600), max(0, y - 500), min(REF_W, x + 600), min(REF_H, y + 500)
    for box, text, conf in reader().readtext(cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY), detail=1):
        if conf > 0.2 and difflib.SequenceMatcher(None, text.lower(), words).ratio() >= 0.75:
            xs, ys = [p[0] for p in box], [p[1] for p in box]
            return x1 + (min(xs) + max(xs)) / 2, y1 + (min(ys) + max(ys)) / 2
    return None


def store_open(img):
    """True on the Warehouse screen that Tab opens in camp, on either of its tabs (Storage Box, Combat Bag)."""
    return bool(re.search(r"storage", read_text(img, STORE_TITLE_BOX), re.I))


def store_page(img):
    """The Storage Box page in view, or None when its grid is not showing."""
    return warehouse_page(img, *STORE_SHIFT)


def remove_gems(game):
    """the user's Remove gems button: on each warehouse page, right-click every item and press Remove All Gems where its menu
    has that entry. Works in the auction house warehouse or in the Storage Box; with neither up it opens the Storage Box
    with Tab and closes it with Tab when done (user request, 2026-10-23: the auction house does not have to be open). Stops when
    the user touches the mouse or keyboard, or on F12."""
    global _target
    _target = game.rect["hwnd"]
    looked = removed = 0
    tabbed = touched = False
    try:
        take_front(game)
        img = game.grab()
        if auction_showing(img):
            dx, dy = 0, 0
            on_screen = auction_showing
            if not warehouse_showing(img):
                click(*game.to_screen(*WAREHOUSE_CLICK))
                park(game)
                wait_for(game, warehouse_showing, 2.0)
        else:
            dx, dy = STORE_SHIFT

            def on_screen(img):
                return store_page(img) is not None
            if not on_screen(img) and not store_open(img):
                tap("tab")
                tabbed = True
                wait_for(game, store_open, 3.0)
            if not wait_for(game, on_screen, 1.0):      # up on its Combat Bag tab
                click(*game.to_screen(*STORE_TAB_CLICK))
                park(game)
            if not wait_for(game, on_screen, 2.0):
                print("the storage box did not open")
                return
        for i in page_order():                               # right to left, as the listing does (user request, 2026-10-28)
            if (dx, dy) == (0, 0):
                opened = open_page(game, i)
            else:
                click(*game.to_screen(PAGE_TABS[i][0] + dx, PAGE_TABS[i][1] + dy))
                park(game)
                opened = wait_for(game, lambda img: warehouse_page(img, dx, dy) == i, 2.0)
                if opened:
                    grid_settled(game, dx=dx, dy=dy)
                elif not on_screen(game.grab()):
                    opened = None
            if opened is None:
                print("the warehouse is gone, stopping")
                return
            if not opened:
                continue                               # a page not bought yet
            gray = cv2.cvtColor(game.grab(), cv2.COLOR_BGR2GRAY)
            full = [(r, c) for r, y in enumerate(GRID_Y) for c, x in enumerate(GRID_X)
                    if np.percentile(gray[y + dy - CELL_IN:y + dy + CELL_IN, x + dx - CELL_IN:x + dx + CELL_IN], 95)
                    > SELLABLE_P95]
            for r, c in full:
                if stop_pressed():
                    print("stopped")
                    return
                status("working", "removing gems: page %d, row %d, column %d" % (i + 1, r + 1, c + 1))
                at = (GRID_X[c] + dx, GRID_Y[r] + dy)
                menu = gems_menu(game, *at)
                if not menu:
                    continue                           # no menu came up, so nothing for Esc to close (Esc is Back)
                looked += 1
                if GEMS_ENTRY not in menu:
                    tap("esc")                         # close the menu, and see it gone before the next right-click
                    wait_for(game, lambda img: SHOP_ENTRY not in (menu_seen(img, *at) or {}), 0.5)
                    if not wait_for(game, on_screen, 1.0):
                        print("the warehouse closed, stopping")
                        return
                    continue
                click(*game.to_screen(*menu[GEMS_ENTRY]))
                if wait_for(game, attention_showing, 0.8):             # in case the game asks first
                    click(*game.to_screen(*CONFIRM_CLICK))
                removed += 1
                print("  removed the gems from page %d, row %d, column %d" % (i + 1, r + 1, c + 1))
                park(game)
                if not wait_for(game, on_screen, 1.5):
                    print("the warehouse closed, stopping")
                    return
    except (NotInFront, Disturbed, InputBlocked) as e:
        touched = True
        print("stopped removing gems: %s" % (str(e) or type(e).__name__))   # an exception is true even with no words
    finally:
        print("opened the menu of %d item(s), removed gems from %d" % (looked, removed))
        if tabbed and not touched:                     # close what Tab opened; not once the user has the game back
            try:
                tap("tab")
            except (NotInFront, Disturbed, InputBlocked):
                pass
        give_back(game)
        _target = None
        status("idle", "no job running")


_shop_off = [False]                             # set when a Sell to Shop went wrong: no more tries until the next job


MENU_ENTRIES = ("replace", SHOP_ENTRY, GEMS_ENTRY)    # an item's right-click menu, top to bottom (gems only with gems in)


def text_lines(img, box):
    """The lines of text in box, each [left, top, right, bottom, text] on the whole picture. The reader splits "Sell to
    Shop" into "Sell to" and "Shop", so a piece is joined to the one just left of it on the same line."""
    x1, y1, x2, y2 = max(0, box[0]), max(0, box[1]), min(REF_W, box[2]), min(REF_H, box[3])
    pieces = sorted(([min(p[0] for p in b), min(p[1] for p in b), max(p[0] for p in b), max(p[1] for p in b),
                      text] for b, text, conf in reader().readtext(cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY),
                                                                   detail=1) if conf > 0.2), key=lambda q: q[0])
    lines = []
    for q in pieces:
        left = next((l for l in lines if abs((l[1] + l[3]) - (q[1] + q[3])) < 30 and -10 < q[0] - l[2] < 40), None)
        if left:
            left[1:] = [min(left[1], q[1]), max(left[2], q[2]), max(left[3], q[3]), left[4] + " " + q[4]]
        else:
            lines.append(q)
    return [[l[0] + x1, l[1] + y1, l[2] + x1, l[3] + y1, l[4]] for l in lines]


def menu_read(img, x, y):
    """{entry: centre} for the entries of the menu a right-click at (x, y) opened, read once: an empty dict when no
    such menu is up (the hover popup coming up also changes the picture there)."""
    import difflib
    found = {}
    for l in text_lines(img, (x - 600, y - 500, x + 600, y + 500)):
        for words in MENU_ENTRIES:
            like = difflib.SequenceMatcher(None, l[4].lower(), words).ratio()
            if words not in found and like >= 0.75:
                found[words] = ((l[0] + l[2]) / 2, (l[1] + l[3]) / 2)
                if words in MENU_PICTURES and menu_picture(words) is None and like >= 0.9:   # read cleanly: keep its picture
                    left, top, right, bottom = (int(v) for v in l[:4])     # the reader can give its corners as floats
                    pic = cv2.cvtColor(img[max(0, top - 4):bottom + 4, max(0, left - 6):right + 6], cv2.COLOR_BGR2GRAY)
                    cv2.imwrite(MENU_PICTURES[words], pic)
                    _menu_pics[words] = pic
    return found


# "Sell to Shop", in the menu of every item, and "Remove all gems", as menu_read first read them cleanly. Not "Replace":
# the hover popup has an "F Replace" hint of its own (the user's picture of a Crusade Breastplate, 2026-10-26)
MENU_PICTURES = {SHOP_ENTRY: os.path.join(HERE, "menu_sell_to_shop.png"), GEMS_ENTRY: os.path.join(HERE, "menu_remove_gems.png")}
MENU_MATCH = 0.85                              # an entry this close to its picture is that entry
MENU_NEAR = (-340, -320, 480, 320)             # where a menu's entries can be from the cell right-clicked: it opens down
_menu_pics = {}                                # and right of the click, up near the bottom and left near the right edge


def menu_picture(words):
    """The saved picture of a menu entry, or None until menu_read has saved one."""
    shipped = os.path.join(ASSETS, os.path.basename(MENU_PICTURES[words]))
    for path in (MENU_PICTURES[words], shipped):
        if words not in _menu_pics and os.path.exists(path):
            _menu_pics[words] = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
    return _menu_pics.get(words)


def menu_seen(img, x, y):
    """{entry: centre} of the menu by the cell at (x, y), found by the saved pictures of its entries: a few hundredths of
    a second where menu_read takes most of one. None while a picture is not saved yet."""
    pics = {words: menu_picture(words) for words in MENU_PICTURES}
    if any(pic is None for pic in pics.values()):
        return None
    x1, y1 = max(0, x + MENU_NEAR[0]), max(0, y + MENU_NEAR[1])
    gray = cv2.cvtColor(img[y1:y + MENU_NEAR[3], x1:x + MENU_NEAR[2]], cv2.COLOR_BGR2GRAY)
    found = {}
    for words, pic in pics.items():
        _, best, _, (bx, by) = cv2.minMaxLoc(cv2.matchTemplate(gray, pic, cv2.TM_CCOEFF_NORMED))
        if best >= MENU_MATCH:
            found[words] = (x1 + bx + pic.shape[1] / 2, y1 + by + pic.shape[0] / 2)
    return found


def gems_menu(game, x, y):
    """right_menu for the user's Remove gems button (user request, 2026-10-26: "it needs to do this way faster"): the menu is told by
    the pictures of its entries (menu_seen) instead of being read, which took most of the 2.3 seconds an item. Read as
    right_menu does until the pictures are saved, and when they do not find the menu."""
    seen = menu_seen(game.grab(), x, y)
    if seen is None:
        return right_menu(game, x, y)
    def gone(img):
        return SHOP_ENTRY not in menu_seen(img, x, y)
    if SHOP_ENTRY in seen and not wait_for(game, gone, 0.4):   # one still up from the last item would be taken for this
        tap("esc")                             # one's; one closing goes by itself (Esc with none up is Back)
        wait_for(game, gone, 1.0)
    click(*game.to_screen(x, y), right=True)
    end = time.time() + 1.0
    while time.time() < end:
        menu = menu_seen(game.grab(), x, y)
        if SHOP_ENTRY in menu:
            if GEMS_ENTRY not in menu:         # one more look, in case the entries draw a moment apart
                time.sleep(0.05)
                menu.update(menu_seen(game.grab(), x, y))
            _menu_at[0] = (x, y)
            return menu
        time.sleep(0.03)
    for _ in range(2):                         # not found by its pictures (an entry lit up under the mouse): read it
        menu = menu_read(game.grab(), x, y)
        if menu:
            _menu_at[0] = (x, y)
            return menu
        time.sleep(0.2)
    return {}


def sell_dialog(img):
    """The Sell dialog that Sell to Shop opens (the user's picture sell_confirm.png: the item, a quantity starting at 1 with
    -5 -1 +1 +5, Total Price, "Confirm sale of the above items?", Cancel and Confirm), read once: {"confirm": centre,
    "cancel": centre, "total": gold or None}, or None when it is not up."""
    import difflib
    lines = text_lines(img, SELL_BOX)
    if not any(re.search(r"confirm\s*sale", l[4], re.I) for l in lines):
        return None

    def button(word):
        return next((((l[0] + l[2]) / 2, (l[1] + l[3]) / 2) for l in lines
                     if difflib.SequenceMatcher(None, l[4].strip().lower(), word).ratio() >= 0.8), None)
    label = next((l for l in lines if re.search(r"total\s*pri", l[4], re.I)), None)
    below = [l for l in lines if label and label[3] <= l[1] <= label[3] + 90 and re.fullmatch(r"[\d,. ]+", l[4].strip())]
    total = re.sub(r"\D", "", max(below, key=lambda l: l[0])[4]) if below else ""   # the coin sits left of the number
    return {"confirm": button("confirm"), "cancel": button("cancel"), "total": int(total) if total else None}


def split_dialog(img):
    """The centre of the Cancel button of a Split Items window (the stack, a count with -5 -1 +1 +5, Cancel and
    Confirm), read once, or None when it is not up. Cancel splits nothing."""
    import difflib
    lines = text_lines(img, SELL_BOX)
    if not any(re.search(r"split\s*item", l[4], re.I) for l in lines):
        return None
    return next((((l[0] + l[2]) / 2, (l[1] + l[3]) / 2) for l in lines
                 if difflib.SequenceMatcher(None, l[4].strip().lower(), "cancel").ratio() >= 0.8), None)


_menu_at = [None]                              # the warehouse cell last right-clicked, for a menu an interruption left up


def right_menu(game, x, y):
    """Right-click the warehouse cell centred at (x, y): {entry: centre} of the menu that came up, empty when none did
    (then nothing is open that Esc should close, and Esc in the auction house is Back)."""
    def near(img):
        return cv2.cvtColor(img[max(0, y - 300):y + 300, max(0, x - 400):x + 400], cv2.COLOR_BGR2GRAY).astype(np.int16)
    before = near(game.grab())
    click(*game.to_screen(x, y), right=True)
    # read even when the picture did not change in time: the menu can come up late, just after a dialog closed, and a
    # late one passed over took the next click on the cell (2026-10-22, Agility Dexterity Peridot: at 12:49 it opened
    # a Sell dialog, at 13:10 a Split Items window the lister then sat behind)
    wait_for(game, lambda img: float(np.abs(near(img) - before).mean()) > 3, 2.5)
    for _ in range(3):                         # the entries can draw a moment after the menu
        time.sleep(0.2)
        menu = menu_read(game.grab(), x, y)
        if menu:
            _menu_at[0] = (x, y)
            return menu
    return {}


def gems_out(game, x, y, check=True):
    """Right-click the warehouse cell centred at x, y and press Remove all gems when its menu has it. (menu, what
    happened): the menu, still open, once the item has no gems in it ("" when it had none), or None and why not.
    check=False leaves out the second right-click that sees the entry gone (user request, 2026-10-25: the item can go straight
    up, its list dialog shows any gem still in it), so no menu comes back after the gems come out."""
    menu = right_menu(game, x, y)
    if not menu:
        return None, "no menu came up for it"
    if GEMS_ENTRY not in menu:
        return menu, ""
    click(*game.to_screen(*menu[GEMS_ENTRY]))
    if wait_for(game, attention_showing, 0.8):             # in case the game asks first
        click(*game.to_screen(*CONFIRM_CLICK))
    park(game)
    time.sleep(0.5)
    if not check:
        if len(menu_read(game.grab(), x, y)) >= 2:         # the click did not take (the user's mouse): the menu is still up
            tap("esc")
            return None, "the menu stayed up after Remove all gems"
        return None, "took its gems out"
    menu = right_menu(game, x, y)
    if not menu:
        return None, "no menu came up after taking its gems out"
    if GEMS_ENTRY in menu:
        tap("esc")
        return None, "its gems did not come out (no room in the warehouse?)"
    return menu, "took its gems out"


def sell_to_shop(game, r, c, item, value=None):
    """the user's shop rule (gray, Deft and Wealth items) for the item in this warehouse cell: Remove all gems from its
    right-click menu, then Sell to Shop and Confirm in the Sell dialog, again for each one of a stack (the dialog
    starts at 1). True once the cell is empty. False with the item left in place when no menu comes up, the menu lacks
    the entry, or the gems stay in (sold, they would go with it). A sale that goes some other way than the user's picture
    also stops further tries until the next job, with a picture in shop.jpg."""
    x, y = GRID_X[c], GRID_Y[r]

    def cell(img):
        return cv2.cvtColor(img[y - 60:y + 60, x - 44:x + 44], cv2.COLOR_BGR2GRAY).astype(np.int16)
    park(game)                                 # the cell as it looks with nothing over it, to tell a stack going down
    time.sleep(0.3)                            # from a sale that did not happen
    before = cell(game.grab())
    menu, did = gems_out(game, x, y)
    if not menu:
        print("  %s, %s" % (did, "so it stays rather than go with them" if did.startswith("its gems") else "passing over it"))
        return False
    if did:
        print("  " + did)
    def stop(why, cancel=None):
        img = game.grab()
        cv2.imwrite(os.path.join(HERE, "shop.jpg"), img)
        print("  %s (picture in shop.jpg), so no more shop sales until the next job" % why)
        _shop_off[0] = True
        if not auction_showing(img):
            # close what is up (Cancel when the dialog was read, else Esc): it hides the auction house title, and the
            # lister then sits waiting for the auction house to open. It sat behind a Sell dialog its reads had missed
            # (2026-10-21 13:13) until the user closed it
            if cancel:
                click(*game.to_screen(*cancel))
            else:
                tap("esc")
            park(game)
            if not wait_for(game, auction_showing, 2.0):
                print("  something is still up over the auction house")

    def gone(img):                             # the Sell dialog covers the cell, so the cell only counts once the
        return auction_showing(img) and not holds_item(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), r, c)   # title shows

    sold = gold = 0
    while True:
        if SHOP_ENTRY not in menu:
            if menu:
                tap("esc")
            if not sold:
                print("  its menu has no Sell to Shop, passing over it")
            break
        click(*game.to_screen(*menu[SHOP_ENTRY]))
        park(game)
        # a read of the dialog takes 1 to 1.5 s, longer while the game draws, and the dialog fades in: the first live
        # one (2026-10-21 13:13, Fearless Bracers) was up in the picture taken after 4 s of reads had missed it
        seen = {}
        if not wait_for(game, lambda i: seen.update(d=sell_dialog(i)) or seen["d"] is not None, 8.0):
            img = game.grab()
            if not gone(img):
                seen["d"] = sell_dialog(img)                # once more, on the settled screen
            if seen["d"] is None and not gone(img):
                stop("no Sell dialog came up after Sell to Shop")
                break
            if seen["d"] is None:
                seen["d"] = {"total": None}                 # sold without asking
        if "confirm" not in seen["d"]:
            pass
        elif not seen["d"]["confirm"]:
            stop("could not find Confirm in the Sell dialog", seen["d"]["cancel"])
            break
        else:
            for attempt in range(2):           # the game can drop a click made just as a dialog opens
                click(*game.to_screen(*seen["d"]["confirm"]))
                park(game)
                if wait_for(game, lambda i: sell_dialog(i) is None, 3.0):
                    break
            else:
                stop("the Sell dialog stayed up after Confirm", seen["d"]["cancel"])
                break
        if wait_for(game, gone, 2.0):
            sold += 1
            gold += seen["d"]["total"] or value or 0
            break
        img = game.grab()
        if not auction_showing(img):
            stop("something is up over the auction house after the sale")
            break
        if int((np.abs(cell(img) - before) > 40).sum()) < 12:
            stop("it is still there, unchanged, after Confirm")
            break
        sold += 1                              # one of a stack went: the count on the cell changed
        gold += seen["d"]["total"] or value or 0
        before = cell(img)
        if sold >= SHOP_MOST:
            print("  sold %d of a stack, leaving the rest for next time" % sold)
            break
        menu = right_menu(game, x, y)          # more of a stack
    if sold:
        log_sale("sold to shop", item, sold, "", "", gold or "")
        print("  sold %s to the shop%s" % ("%d of them" % sold if sold > 1 else "it",
                                            " for %d gold" % gold if gold else ""))
    return sold > 0 and not holds_item(cv2.cvtColor(game.grab(), cv2.COLOR_BGR2GRAY), r, c)


def shop_sweep(game, gray_only=False):
    """the user's Sell to shop button: on each warehouse page, hover every item and send the gray ones, and the ones whose
    popup names a Deft or Wealth affix, to the shop, gems out first. Items the user keeps stay. Stops when the user touches the
    mouse or keyboard, or on F12. gray_only (the window's Sell gray to shop button, the user 2026-12-06: "get rid of sell on
    the auction house to sell all gray items to shop"): only gray cells, told from the page picture, so nothing else is
    hovered. Green (Rare) items go too, and with gray_only the green cells are hovered as well (user request, 2026-12-08)."""
    global _target
    _target = game.rect["hwnd"]
    looked = sold = 0
    try:
        take_front(game)
        if not auction_showing(game.grab()):
            print("the auction house is not open")
            return
        if not warehouse_showing(game.grab()):
            click(*game.to_screen(*WAREHOUSE_CLICK))
            park(game)
            wait_for(game, warehouse_showing, 2.0)
        for i in range(len(PAGE_TABS)):
            opened = open_page(game, i)
            if opened is None:
                return
            if not opened:
                continue
            seen = set()
            while True:                        # gems taken out land in empty cells: look again for those
                page = game.grab()
                gray = cv2.cvtColor(page, cv2.COLOR_BGR2GRAY)
                todo = [(r, c) for r in range(len(GRID_Y)) for c in range(len(GRID_X))
                        if (r, c) not in seen and holds_item(gray, r, c)]
                if not todo:
                    break
                for r, c in todo:
                    seen.add((r, c))
                    if stop_pressed():
                        print("stopped")
                        return
                    if looks_kept(page, r, c) or (gray_only and not gray_cell(page, r, c)
                                                  and cell_colour(page, r, c) != "green"):
                        continue
                    status("working", "looking for items to sell to the shop: page %d, row %d, column %d" % (
                        i + 1, r + 1, c + 1))
                    x, y = GRID_X[c], GRID_Y[r]
                    move(*game.to_screen(x, y))
                    wait_for(game, lambda img: popup_prices(img, x) is not None, 1.5)
                    hover = game.grab()
                    looked += 1
                    gray_one = gray_item(page, r, c, hover, x)
                    green_one = not gray_one and green_item(page, r, c, hover, x, popup_name(hover, x) or "")
                    affix = None if gray_one or green_one else shop_affix(" ".join(popup_affixes(hover, x)))
                    if not affix and not gray_one and not green_one:
                        continue
                    if kept_holy(page, r, c, hover, x):
                        print("page %d, row %d, column %d: a holy item, its Sell holy items box is unticked, leaving it"
                              % (i + 1, r + 1, c + 1))
                        continue
                    if kept_favorite(page, r, c):
                        print("page %d, row %d, column %d: a favorite (bookmarked), its Sell favorite items box is "
                              "unticked, leaving it" % (i + 1, r + 1, c + 1))
                        continue
                    rarity = kept_rarity(page, r, c, hover, x, popup_name(hover, x) or "")
                    if rarity:
                        print("page %d, row %d, column %d: a %s item, its Sell %s items box is unticked, leaving it"
                              % (i + 1, r + 1, c + 1, rarity, rarity))
                        continue
                    value = (popup_prices(hover, x) or (None, None))[1]
                    name = "unknown item"
                    click(*game.to_screen(x, y))                 # the list dialog has the name to log and check
                    if wait_for(game, dialog_open, 2.5):
                        name = item_name(game.grab())
                        tap("esc")
                        wait_for(game, lambda img: not dialog_open(img), 1.5)
                    print("page %d, row %d, column %d: %s, %s" % (i + 1, r + 1, c + 1, name,
                                                                  "a %s affix" % affix.title() if affix else
                                                                  "green (rare)" if green_one else "gray"))
                    if name == "unknown item":         # the user's keep rules cannot be checked
                        print("  could not read its name, leaving it")
                        continue
                    if never_list(name):
                        print("  kept by the never-list, leaving it")
                        continue
                    if green_one and not green_name_ok(name):
                        print("  a key, elixir or gem goes by its own box, not to the shop for being green, leaving it")
                        continue
                    if gray_one and (gem_named(name) or gem_tier(hover, x, name) is not None):
                        print("  a gem goes up or is kept by the gem affix box, never to the shop for being gray, leaving it")
                        continue
                    colour = kept_colour(page, r, c, name, popup_gear(hover, x))
                    if colour:
                        print("  %s gear your character can wear, its Sell box is unticked, leaving it" % colour)
                        continue
                    ticked = kept_by_affix(page, r, c, name, popup_gear(hover, x), popup_affixes(hover, x, own=True))
                    if ticked:
                        print("  gear your character can wear with %s, ticked in the affix list, leaving it" % ticked)
                        continue
                    keep_for = kept_gem(popup_affixes(hover, x), gem_tier(hover, x, name), name)
                    if keep_for:
                        print("  a gem with %s, kept, leaving it" % keep_for)
                        continue
                    if sell_to_shop(game, r, c, name, value):
                        sold += 1
                    elif _shop_off[0]:
                        return
                    if not auction_showing(game.grab()):
                        print("the auction house closed, stopping")
                        return
    except (NotInFront, Disturbed, InputBlocked) as e:
        print("stopped selling to the shop: %s" % (str(e) or type(e).__name__))
    finally:
        print("looked at %d item(s), sold %d to the shop" % (looked, sold))
        give_back(game)
        _target = None
        status("idle", "no job running")


# ------------------------------------------------------------------ running as administrator without a prompt each time
def hidden(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, creationflags=0x08000000)       # no console window


def pythonw():
    exe = sys.executable
    return exe[:-len("python.exe")] + "pythonw.exe" if exe.lower().endswith("python.exe") else exe


def task_installed():
    return hidden(["schtasks", "/Query", "/TN", TASK_NAME]).returncode == 0


def install_task(log):
    """Register a scheduled task that starts --serve as administrator. Windows asks once, when it is created."""
    cmd = self_command("--serve", "--log", log)
    ps = ("$a = New-ScheduledTaskAction -Execute '{exe}' -Argument '{args}' -WorkingDirectory '{here}';"
          "$p = New-ScheduledTaskPrincipal -UserId ($env:USERDOMAIN + '\\' + $env:USERNAME) -LogonType Interactive -RunLevel Highest;"
          "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
          "-ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew;"
          "Register-ScheduledTask -TaskName '{name}' -Action $a -Principal $p -Settings $s -Force | Out-Null").format(
        exe=cmd[0], args=subprocess.list2cmdline(cmd[1:]), here=HERE, name=TASK_NAME)
    r = hidden(["powershell", "-NoProfile", "-Command", ps])
    print("scheduled task '%s' %s" % (TASK_NAME, "created" if r.returncode == 0 else "not created: " + (r.stderr or r.stdout).strip()))


def server_running():
    import win32api
    import win32process
    try:
        pid = int(open(SERVER_PID).read())
        return win32process.GetExitCodeProcess(win32api.OpenProcess(0x1000, False, pid)) == 259      # still active
    except Exception:
        return False


def send_job(job):
    """Hand a job to the --serve process, starting it through the scheduled task if it is not up. True if handed over."""
    if not server_running() and not task_installed():
        return False
    with open(JOB + ".tmp", "w", encoding="utf-8") as f:
        json.dump(job, f)
    os.replace(JOB + ".tmp", JOB)
    for attempt in range(3):            # a server still on its way out makes the task ignore a start, so try again
        if server_running():
            break
        hidden(["schtasks", "/Run", "/TN", TASK_NAME])
        end = time.time() + 6
        while time.time() < end and not server_running():
            time.sleep(0.25)
    return True


def tray():
    """Notification area icon for the hidden server. Right-click it for Stop job and Quit lister (same as --stop and --quit)."""
    import win32api
    import win32con
    import win32gui
    notify = win32con.WM_USER + 20

    def show_window():
        """Bring the control panel forward, or open it if it was closed."""
        found = win32gui.FindWindow("TkTopLevel", "Mistfall Auction Lister")
        if found:
            if win32gui.IsIconic(found):
                win32gui.ShowWindow(found, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(found)
        else:
            subprocess.Popen(self_command(), cwd=HERE, creationflags=0x08000000)

    def on_message(hwnd, msg, wparam, lparam):
        if msg == notify and lparam == win32con.WM_LBUTTONUP:
            show_window()
        elif msg == notify and lparam == win32con.WM_RBUTTONUP:
            menu = win32gui.CreatePopupMenu()
            win32gui.AppendMenu(menu, win32con.MF_STRING, 1, "Stop current job")
            win32gui.AppendMenu(menu, win32con.MF_STRING, 2, "Quit lister")
            x, y = win32gui.GetCursorPos()
            win32gui.SetForegroundWindow(hwnd)
            win32gui.TrackPopupMenu(menu, win32con.TPM_LEFTALIGN, x, y, 0, hwnd, None)
        elif msg == win32con.WM_COMMAND:
            if wparam in (1, 2):
                open(STOP_FILE, "w").close()
            if wparam == 2:
                with open(JOB, "w", encoding="utf-8") as f:
                    json.dump({"quit": True}, f)
        elif msg == win32con.WM_DESTROY:
            win32gui.PostQuitMessage(0)
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

    wc = win32gui.WNDCLASS()
    wc.hInstance = win32api.GetModuleHandle(None)
    wc.lpszClassName = "MistfallAuctionListerTray"
    wc.lpfnWndProc = on_message
    hwnd = win32gui.CreateWindow(win32gui.RegisterClass(wc), "Mistfall Auction Lister", 0, 0, 0, 0, 0, 0, 0, wc.hInstance, None)
    icon = win32gui.LoadIcon(0, win32con.IDI_APPLICATION)
    win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, (hwnd, 0, win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP,
                                                 notify, icon, "Mistfall Auction Lister (click to open, right-click for menu)"))
    win32gui.PumpMessages()


def serve():
    """Stay up as administrator with the text reader loaded and run each job written to JOB, so a run starts at once."""
    global stop_flag
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    if server_running():
        print("a lister server is already running")
        return
    with open(SERVER_PID, "w") as f:
        f.write(str(os.getpid()))
    for leftover in (STOP_FILE,):
        if os.path.exists(leftover):
            os.remove(leftover)
    status("loading", "loading the text reader")
    shown = subprocess.Popen(self_command("--overlay"), cwd=HERE, creationflags=0x08000000)
    t = time.time()
    reader()
    print("server ready, text reader loaded in %.1f s" % (time.time() - t))
    status("idle", "no job running")

    def watch_stop():
        global stop_flag
        while True:
            if os.path.exists(STOP_FILE):
                try:
                    os.remove(STOP_FILE)
                except OSError:
                    pass
                stop_flag = True
            time.sleep(0.2)
    threading.Thread(target=watch_stop, daemon=True).start()
    threading.Thread(target=tray, daemon=True).start()
    try:
        while True:
            try:
                with open(JOB, encoding="utf-8") as f:
                    job = json.load(f)
                os.remove(JOB)
            except (OSError, ValueError):
                time.sleep(0.2)
                continue
            if job.get("quit"):
                print("server quitting")
                return
            stop_flag = False
            _shop_off[0] = False
            try:
                game = Game()
                if job.get("look"):
                    look_at_trading_record(game)
                    continue
                if job.get("inventory"):
                    look_at_inventory(game)
                    continue
                if job.get("purchase_look") or job.get("purchase_close"):
                    if job.get("purchase_look"):
                        purchase_look(game, job["purchase_look"])
                    else:
                        purchase_close(game)
                    if job.get("then") and not os.path.exists(JOB):     # the job to go back to afterwards
                        with open(JOB, "w", encoding="utf-8") as f:
                            json.dump(job["then"], f)
                    continue
                if job.get("gems"):
                    remove_gems(game)
                    continue
                if job.get("shop"):
                    shop_sweep(game, bool(job.get("gray_only")))
                    continue
                if job.get("sweep_gems"):
                    remove_gems(game)
                    if stop_flag or not job.get("sell", True):
                        continue
                cut = float(job.get("cut", CUT))
                if not 0 <= cut < 0.9:
                    raise ValueError("cut %s is outside 0 to 0.89" % cut)
                keep, limit = bool(job.get("keep")), int(job.get("max", 5))
                print("working: cut %d percent, %s. F12 stops." % (round(cut * 100), "keeping the list full" if keep else "up to %d item(s)" % limit))
                status("working", "starting", cut=round(cut * 100), keep=keep)
                run(game, limit, cut, keep, now=bool(job.get("now")), deep=bool(job.get("deep")), delist=int(job.get("delist", 0)))
            except SystemExit as e:
                print(e.code or "stopped")
            except Exception as e:
                import traceback
                print("error: %s" % e)
                print("".join(traceback.format_exc().splitlines(True)[-8:]).rstrip())
            print("server idle, waiting for the next job")
            status("idle", "no job running")
    finally:
        status("idle", "the lister is shut down")
        try:
            os.remove(SERVER_PID)
        except OSError:
            pass
        shown.terminate()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", help="read this 2560x1440 screenshot and report only, no input")
    ap.add_argument("--max", type=int, default=5, help="most items to list in one run (default 5)")
    ap.add_argument("--keep", action="store_true", help="keep the list full: watch for sales and list more")
    ap.add_argument("--go", action="store_true", help="run for real")
    ap.add_argument("--log", help="write what it does to this file, with times (a run started as administrator has no console)")
    ap.add_argument("--percent", type=float, default=CUT * 100, help="lower the suggested price by this percent (default %g)" % (CUT * 100))
    ap.add_argument("--install", action="store_true", help="create the scheduled task, so later runs need no admin prompt")
    ap.add_argument("--serve", action="store_true", help="stay up as administrator and run the jobs that --go hands over")
    ap.add_argument("--stop", action="store_true", help="stop the job the server is running (like F12)")
    ap.add_argument("--quit", action="store_true", help="stop the job and shut the server down")
    ap.add_argument("--deep", action="store_true", help="with --go --keep: first read the whole Trading Record into the sales log")
    ap.add_argument("--now", action="store_true", help="with --go: bring the game forward at once, not when the mouse is still")
    ap.add_argument("--delist", type=int, default=0, help="with --go: first take this many listings off, from the top")
    ap.add_argument("--look", action="store_true", help="have the server save a picture of the Trading Record tab")
    ap.add_argument("--gems", action="store_true", help="have the server remove the gems from every item in the warehouse")
    ap.add_argument("--shop", action="store_true", help="have the server sell every gray, green (rare), Deft or Wealth item to the shop, gems out first")
    ap.add_argument("--overlay", action="store_true", help="show the status strip on the game (the server starts this)")
    args = ap.parse_args()
    if args.overlay:
        overlay()
        return
    if args.look:
        print("asked the lister server to look" if send_job({"look": True}) else "no lister server and no scheduled task")
        return
    if args.gems:
        print("asked the lister server to remove gems" if send_job({"gems": True}) else "no lister server and no scheduled task")
        return
    if args.shop:
        print("asked the lister server to sell gray, green, Deft and Wealth items" if send_job({"shop": True}) else
              "no lister server and no scheduled task")
        return
    cut = args.percent / 100
    if args.image:
        img = cv2.imread(args.image)
        print("dialog open:", dialog_open(img))
        print("list count:", listed_count(img))
        p = unit_price(img)
        print("unit price:", p, "-> would list at", new_price(p) if p else None)
        print("market trend lowest:", trend_lowest(img), " price to start from:", base_price(img, p)[:2] if p else None,
              " other sellers' lowest:", base_price(img, p)[3] if p else None)
        print("slots after listing:", dialog_slots(img))
        print("warehouse tab showing:", warehouse_showing(img), "claim showing:", claim_showing(img))
        print("sellable cells (row, column):", [(r + 1, c + 1) for r, c in sellable_cells(img)])
        print("auction house showing:", auction_showing(img), "sell tab showing:", sell_tab_showing(img))
        return
    if args.log:
        import builtins
        out = open(args.log, "a", encoding="utf-8", buffering=1)
        sys.stderr = out
        builtins.print = lambda *a, **k: out.write(time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a) + "\n")
    if args.stop or args.quit:
        open(STOP_FILE, "w").close()
        if args.quit:
            with open(JOB, "w", encoding="utf-8") as f:
                json.dump({"quit": True}, f)
        print("asked the lister server to %s" % ("shut down" if args.quit else "stop"))
        return
    if args.serve:
        serve()
        return
    if args.install:
        if elevated():
            install_task(args.log or os.path.join(HERE, "live_run.log"))
        elif relaunch_as_admin(["--install", "--log", args.log or os.path.join(HERE, "live_run.log")]):
            print("asked Windows to create the scheduled task as administrator. Click Yes on the prompt.")
        else:
            print("Windows did not create the scheduled task")
        return
    if args.go and needs_admin() and send_job({"max": args.max, "keep": args.keep, "cut": cut, "now": args.now, "deep": args.deep,
                                             "delist": args.delist}):
        print("handed the job to the lister running as administrator. It writes to %s." % os.path.join(HERE, "live_run.log"))
        return
    if not args.go:
        window()
        return
    if needs_admin():
        argv = sys.argv[1:]
        if args.go and not args.log:
            argv += ["--log", LOG]
        if relaunch_as_admin(argv):
            print("the game runs as administrator, so the lister asked Windows to restart it the same way. Click Yes on "
                  "the prompt." + (" It writes to %s." % (args.log or LOG) if args.go else ""))
        else:
            text = "The game runs as administrator, so the lister needs admin rights too. Windows did not start it."
            print(text)
            if not args.go:
                ctypes.windll.user32.MessageBoxW(None, text, "Mistfall Auction Lister", 0x30)
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    game = Game()
    t = time.time()
    reader()
    print("text reader loaded in %.1f s" % (time.time() - t))
    if not focus_game(game.rect["hwnd"]):
        print("could not bring the game to the front, stopping")
        return
    print("working: cut %d percent, %s. F12 stops." % (round(cut * 100), "keeping the list full" if args.keep else "up to %d item(s)" % args.max))
    run(game, args.max, cut, args.keep)


if __name__ == "__main__":
    main()
