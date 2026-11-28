"""Tarkov PvE price check: type part of an item's name, get its flea and trader prices.

Prices come from tarkov.dev's PvE data (refreshed every 10 minutes, cached in data/).

    python price.py              ask for items one after another
    python price.py salewa       look up one item and stop
"""
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
BASE = "https://json.tarkov.dev/pve/"
FILES = ["items", "items_en", "traders", "traders_en"]
MAX_AGE = 10 * 60          # seconds before prices are downloaded again
SHOW = 6                   # most matches shown at once


# ---------- data ----------

def download(force=False):
    DATA.mkdir(exist_ok=True)
    stamp = DATA / "items.json"
    if not force and stamp.exists() and time.time() - stamp.stat().st_mtime < MAX_AGE:
        return
    print("Getting the latest PvE prices from tarkov.dev...", flush=True)
    s = requests.Session()
    s.headers["User-Agent"] = "tarkov-price-check/1.0"
    for f in FILES:
        try:
            r = s.get(BASE + f, timeout=90)
            r.raise_for_status()
            (DATA / f"{f}.tmp").write_bytes(r.content)
            (DATA / f"{f}.tmp").replace(DATA / f"{f}.json")
        except Exception as e:
            if (DATA / f"{f}.json").exists():
                print(f"  (could not refresh {f}: {e}; using the saved copy)")
            else:
                sys.exit(f"Could not download prices from tarkov.dev: {e}")


def load():
    rd = lambda f: json.loads((DATA / f"{f}.json").read_text(encoding="utf8"))["data"]
    en = rd("items_en")
    items = rd("items")["items"]
    items = list(items.values()) if isinstance(items, dict) else items
    for it in items:
        it["name"] = en.get(it["name"], it.get("normalizedName", "?"))
        it["shortName"] = en.get(it["shortName"], "")
        it["_key"] = norm(it["name"] + " " + it["shortName"])
    tr = rd("traders")
    tr = tr.get("traders", tr)
    tr = list(tr.values()) if isinstance(tr, dict) else tr
    ten = rd("traders_en")
    traders = {t["id"]: ten.get(t["name"], t.get("normalizedName", "?").replace("-", " ").title()) for t in tr}
    return items, traders


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


# ---------- lookup ----------

def find(items, query):
    words = norm(query).split()
    if not words:
        return []
    hits = [it for it in items if all(w in it["_key"] for w in words)]
    q = norm(query)

    def rank(it):
        exact = q in (norm(it["shortName"]), norm(it["name"]))
        return (not exact, not norm(it["name"]).startswith(q), len(it["name"]))
    return sorted(hits, key=rank)


def rub(v):
    return f"{round(v):,} ₽"


def ago(iso):
    try:
        t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except Exception:
        return ""
    m = int((datetime.now(timezone.utc) - t).total_seconds() // 60)
    return "just now" if m < 1 else f"{m} min ago" if m < 120 else f"{m // 60} h ago"


def show(it, traders):
    slots = max(1, it.get("width", 1) * it.get("height", 1))
    print()
    print(f"  {it['name']}  ({it['shortName']}, {it.get('width', 1)}x{it.get('height', 1)})")
    avg, low = it.get("avg24hPrice") or 0, it.get("lastLowPrice") or 0
    flea_ok = avg > 0 or low > 0
    if flea_ok:
        line = f"    Flea:      lowest now {rub(low)}" if low else "    Flea:     "
        line += f"  ·  24h average {rub(avg)}" if avg else ""
        if it.get("lastOfferCount"):
            line += f"  ·  {it['lastOfferCount']} offers"
        print(line)
        ch = it.get("changeLast48hPercent")
        per = f"    Per slot:  {rub((low or avg) / slots)}" if slots > 1 else ""
        if ch:
            per += ("    " if per else "    ") + f"48h change {ch:+.1f}%"
        if per:
            print(per)
    else:
        print("    Flea:      no flea price (can't be sold there)")
    sells = sorted(it.get("sellToTrader") or [], key=lambda s: -s["priceRUB"])
    if sells:
        best = sells[0]
        others = ", ".join(f"{traders.get(s['trader'], '?')} {rub(s['priceRUB'])}" for s in sells[1:3])
        print(f"    Sell to:   {traders.get(best['trader'], '?')} {rub(best['priceRUB'])} (best)"
              + (f"  ·  {others}" if others else ""))
    buys = sorted(it.get("buyFromTrader") or [], key=lambda b: b["priceRUB"])
    for b in buys[:2]:
        cur = "" if b.get("currency") == "RUB" else f" ({b['price']:,} {b['currency']})"
        lock = "  (needs a quest)" if b.get("taskUnlock") else ""
        print(f"    Buy from:  {traders.get(b['trader'], '?')} LL{b.get('minTraderLevel', 1)}  {rub(b['priceRUB'])}{cur}{lock}")
    if flea_ok and sells:
        trader = sells[0]["priceRUB"]
        flea = low or avg
        if flea > trader * 1.15:
            print(f"    -> Flea pays more (about {rub(flea - trader)} more, before the flea fee)")
        else:
            print(f"    -> Sell to {traders.get(sells[0]['trader'], '?')}: the flea isn't worth it")
    if flea_ok and it.get("updated"):
        print(f"    (price updated {ago(it['updated'])})")


def lookup(items, traders, query):
    hits = find(items, query)
    if not hits:
        print(f"  Nothing found for \"{query}\". Try fewer or shorter words, e.g. \"salewa\" or \"m855a1\".")
        return
    for it in hits[:SHOW]:
        show(it, traders)
    if len(hits) > SHOW:
        more = ", ".join(h["shortName"] or h["name"] for h in hits[SHOW:SHOW + 8])
        print(f"\n  ...and {len(hits) - SHOW} more ({more}{', ...' if len(hits) > SHOW + 8 else ''}). Type more of the name.")


def main():
    download()
    items, traders = load()
    loaded = time.time()
    if len(sys.argv) > 1:
        lookup(items, traders, " ".join(sys.argv[1:]))
        return
    print("Tarkov PvE price check. Type part of an item name (e.g. salewa, ledx, m855a1). Empty line to quit.")
    while True:
        try:
            q = input("\nItem: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not q:
            break
        if time.time() - loaded > MAX_AGE:      # keep prices fresh in a long session
            download()
            items, traders = load()
            loaded = time.time()
        lookup(items, traders, q)


if __name__ == "__main__":
    main()
