#!/usr/bin/env python3
"""League of Legends: disenchant champion shards, then buy Blue Essence
Emporium chromas for owned skins (cheapest first).

Read-only by default. Pass --yes to actually disenchant and buy.

Usage:
  python league_emporium.py                       # dry run
  python league_emporium.py --yes                 # live
  python league_emporium.py --yes --max 20        # cap purchases
  python league_emporium.py --skip-disenchant --yes
  python league_emporium.py --skip-buy --yes

Only the local League Client (LCU) API is used. No account credentials are
stored or sent anywhere.
"""
import argparse
import base64
import json
import os
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

LOCKFILE_CANDIDATES = [
    r"C:\Riot Games\League of Legends\lockfile",
    r"C:\Program Files\Riot Games\League of Legends\lockfile",
    r"C:\Program Files (x86)\Riot Games\League of Legends\lockfile",
    "/Applications/League of Legends.app/Contents/LoL/lockfile",
]
SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE


def safe(value):
    """Printable ASCII for Windows consoles with legacy code pages."""
    try:
        return str(value).encode("ascii", "backslashreplace").decode("ascii")
    except Exception:
        return "?"


def money(n):
    return format(int(n), ",")


def parse_lockfile(path):
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            parts = f.read().strip().split(":")
        if len(parts) >= 4 and parts[2].isdigit():
            return int(parts[2]), parts[3]
    except OSError:
        pass
    return None


def windows_creds():
    if os.name != "nt":
        return None
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"name='LeagueClientUx.exe'\" "
             "| Select-Object -ExpandProperty CommandLine"],
            text=True, stderr=subprocess.DEVNULL, timeout=30)
        port = re.search(r"--app-port=(\d+)", out)
        token = re.search(r"--remoting-auth-token=([\w\-]+)", out)
        if port and token:
            return int(port.group(1)), token.group(1)
    except Exception:
        pass
    return None


def macos_creds():
    if sys.platform != "darwin":
        return None
    try:
        out = subprocess.check_output(["ps", "-axo", "command"], text=True,
                                      stderr=subprocess.DEVNULL, timeout=20)
        for line in out.splitlines():
            if "LeagueClientUx" not in line:
                continue
            port = re.search(r"--app-port=(\d+)", line)
            token = re.search(r"--remoting-auth-token=([\w\-]+)", line)
            if port and token:
                return int(port.group(1)), token.group(1)
    except Exception:
        pass
    return None


def find_credentials(args):
    if args.port and args.token:
        return args.port, args.token

    env_port, env_token = os.environ.get("LCU_PORT"), os.environ.get("LCU_TOKEN")
    if env_port and env_token:
        return int(env_port), env_token

    paths = []
    if args.lockfile:
        paths.append(args.lockfile)
    if os.environ.get("LEAGUE_LOCKFILE"):
        paths.append(os.environ["LEAGUE_LOCKFILE"])
    paths.extend(LOCKFILE_CANDIDATES)
    for path in paths:
        found = parse_lockfile(path)
        if found:
            return found

    for finder in (windows_creds, macos_creds):
        found = finder()
        if found:
            return found
    return None


class Lcu:
    def __init__(self, port, token, dry_run=True):
        self.base = "https://127.0.0.1:%d" % port
        self.auth = "Basic " + base64.b64encode(
            ("riot:" + token).encode()).decode()
        self.dry_run = dry_run

    def call(self, path, method="GET", body=None, timeout=40):
        if self.dry_run and method != "GET":
            raise RuntimeError("dry run: refusing to send %s %s" % (method, path))
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"Authorization": self.auth, "Accept": "application/json",
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as r:
                raw = r.read()
                if not raw:
                    return r.status, None
                try:
                    return r.status, json.loads(raw)
                except ValueError:
                    return r.status, raw.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                parsed = json.loads(raw) if raw else None
            except ValueError:
                parsed = raw.decode("utf-8", "replace")
            return e.code, parsed
        except Exception as e:
            return None, str(e)


def get_json(lcu, path, timeout=40):
    status, data = lcu.call(path, timeout=timeout)
    if status != 200:
        raise RuntimeError("GET %s failed: %s %s" % (
            path, status, str(data)[:300]))
    return data


def wallet(lcu):
    query = urllib.parse.quote(json.dumps(["IP", "RP"]))
    data = get_json(lcu, "/lol-inventory/v1/wallet?currencyTypes=" + query)
    if not isinstance(data, dict):
        return None
    be = data.get("lol_blue_essence", data.get("IP"))
    rp = data.get("RP", data.get("riot_points"))
    if be is None:
        return None
    return int(be), int(rp or 0)


def champion_shards(lcu):
    loot = get_json(lcu, "/lol-loot/v1/player-loot")
    out = []
    for item in loot if isinstance(loot, list) else []:
        category = (item.get("displayCategories") or "").upper()
        recipe = item.get("disenchantRecipeName") or ""
        if "CHAMPION" not in category:
            continue
        if "DISENCHANT" not in recipe.upper() or "CHAMPION" not in recipe.upper():
            continue
        if int(item.get("count") or 0) <= 0:
            continue
        out.append(item)
    return out


def parse_date(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return None


def be_price(item, now):
    """Current Blue Essence price, including Emporium sale prices."""
    sale = item.get("sale") or {}
    start = parse_date(sale.get("startDate"))
    end = parse_date(sale.get("endDate"))
    if (start is None or start <= now) and (end is None or now <= end):
        for price in sale.get("prices") or []:
            if price.get("currency") == "IP":
                return int(price.get("cost") or 0)
    for price in item.get("prices") or []:
        if price.get("currency") == "IP":
            return int(price.get("cost") or 0)
    return None


def owned_items(lcu):
    summoner = get_json(lcu, "/lol-summoner/v1/current-summoner")
    summoner_id = summoner.get("summonerId")
    owned = set()
    champions = set()

    skins = get_json(lcu, "/lol-champions/v1/inventories/%s/skins-minimal"
                     % summoner_id)
    for skin in skins if isinstance(skins, list) else []:
        if (skin.get("ownership") or {}).get("owned"):
            owned.add(int(skin.get("id")))

    # skins-minimal omits chromas; the inventory is authoritative for them.
    inventory = get_json(
        lcu, "/lol-inventory/v1/inventory?inventoryTypes=%5B%22CHAMPION_SKIN%22%5D")
    for item in inventory if isinstance(inventory, list) else []:
        if item.get("inventoryType") == "CHAMPION_SKIN" and item.get("owned", True):
            owned.add(int(item.get("itemId")))

    champion_list = get_json(lcu, "/lol-champions/v1/owned-champions-minimal")
    for champ in champion_list if isinstance(champion_list, list) else []:
        champions.add(int(champ.get("id")))
    return owned, champions


def eligible_chromas(lcu, owned, champions):
    catalog = get_json(lcu, "/lol-store/v1/catalog", timeout=90)
    now = datetime.now(timezone.utc)
    out = []
    for item in catalog if isinstance(catalog, list) else []:
        if item.get("inventoryType") != "CHAMPION_SKIN":
            continue
        if item.get("subInventoryType") != "RECOLOR":
            continue
        if item.get("active") is False:
            continue
        item_id = int(item.get("itemId"))
        if item_id in owned:
            continue
        price = be_price(item, now)
        if not price:
            continue
        requirements = item.get("itemRequirements") or []
        if not requirements:
            continue
        eligible = True
        for req in requirements:
            req_type = req.get("inventoryType")
            req_id = int(req.get("itemId"))
            if req_type == "CHAMPION_SKIN":
                if req_id not in owned and not (
                        req_id % 1000 == 0 and req_id // 1000 in champions):
                    eligible = False
                    break
            elif req_type == "CHAMPION" and req_id not in champions:
                eligible = False
                break
        if not eligible:
            continue
        localizations = list((item.get("localizations") or {}).values())
        name = localizations[0].get("name") if localizations else "item %s" % item_id
        out.append({"id": item_id, "name": name, "price": price})
    out.sort(key=lambda c: (c["price"], c["name"].lower()))
    return out


def disenchant(lcu, shards):
    done = 0
    failed = 0
    for shard in shards:
        loot_id = shard["lootId"]
        recipe = shard.get("disenchantRecipeName") or "CHAMPION_RENTAL_disenchant"
        recipe_path = urllib.parse.quote(recipe, safe="")
        count = int(shard.get("count") or 0)
        for _ in range(count):
            ok = False
            for attempt in range(3):
                status, response = lcu.call(
                    "/lol-loot/v1/recipes/%s/craft?repeat=1" % recipe_path,
                    "POST", [loot_id])
                if status == 200:
                    ok = True
                    break
                if status is None or status >= 500:
                    time.sleep(1.0 + attempt)
                    continue
                break
            if ok:
                done += 1
            else:
                failed += 1
                print("  ! could not disenchant %s" % safe(
                    shard.get("itemDesc") or loot_id))
            time.sleep(0.08)
    return done, failed


def is_owned(lcu, item_id):
    inventory = lcu.call(
        "/lol-inventory/v1/inventory?inventoryTypes=%5B%22CHAMPION_SKIN%22%5D",
        timeout=60)
    if inventory[0] == 200 and isinstance(inventory[1], list):
        return any(int(i.get("itemId") or 0) == item_id for i in inventory[1])
    return False


def purchase(lcu, item, balance):
    body = {"items": [{
        "itemKey": {"inventoryType": "CHAMPION_SKIN", "itemId": item["id"],
                    "subInventoryType": "RECOLOR"},
        "quantity": 1,
        "source": "store",
        "purchaseCurrencyInfo": {
            "currencyType": "IP",
            "price": item["price"],
            "originalPrice": item["price"],
            "purchasable": True,
        },
    }]}
    status, response = None, None
    for attempt in range(3):
        status, response = lcu.call(
            "/lol-purchase-widget/v2/purchaseItems", "POST", body, timeout=60)
        if status is not None and status < 500 and status != 429:
            break
        time.sleep(2.0 + attempt)

    if status == 200:
        # The wallet endpoint can lag behind a successful purchase.
        time.sleep(0.8)
        current = wallet(lcu)
        if current and current[0] <= balance - item["price"]:
            return "ok", current[0], "purchase-widget"
        if isinstance(response, dict) and response.get("transactions"):
            return "ok", balance - item["price"], "purchase-widget (wallet lag)"
        if is_owned(lcu, item["id"]):
            return "ok", balance - item["price"], "purchase-widget (verified owned)"
        return "fail", balance, "HTTP 200 but no transaction: %s" % str(response)[:200]

    if is_owned(lcu, item["id"]):
        return "owned", balance, "already owned"
    return "fail", balance, "HTTP %s: %s" % (status, str(response)[:200])


def main():
    parser = argparse.ArgumentParser(
        description="Disenchant champion shards and buy Blue Essence "
                    "Emporium chromas for skins you own.")
    parser.add_argument("--yes", action="store_true",
                        help="actually disenchant and buy (default: dry run)")
    parser.add_argument("--dry-run", action="store_true",
                        help="explicitly request the default read-only mode")
    parser.add_argument("--max", type=int, default=0,
                        help="maximum number of chromas to buy")
    parser.add_argument("--skip-disenchant", action="store_true",
                        help="do not touch champion shards")
    parser.add_argument("--skip-buy", action="store_true",
                        help="disenchant only, do not buy chromas")
    parser.add_argument("--lockfile", help="path to the League lockfile")
    parser.add_argument("--port", type=int, help="LCU app port (advanced)")
    parser.add_argument("--token", help="LCU auth token (advanced)")
    args = parser.parse_args()

    if args.yes and args.dry_run:
        parser.error("choose either --yes or --dry-run")
    if args.skip_disenchant and args.skip_buy:
        parser.error("nothing to do: both --skip-disenchant and --skip-buy set")

    credentials = find_credentials(args)
    if not credentials:
        print("Could not find the running League client.\n"
              "Start League, log in, then run this again.\n"
              "If your install is in a custom folder, pass --lockfile PATH.")
        return 1

    port, token = credentials
    live = bool(args.yes)
    lcu = Lcu(port, token, dry_run=not live)

    try:
        balances = wallet(lcu)
        if not balances:
            print("Could not read the wallet. Is the client fully logged in?")
            return 1
        be, rp = balances
        shards = champion_shards(lcu)
        shard_units = sum(int(s.get("count") or 0) for s in shards)
        shard_be = sum(int(s.get("count") or 0) * int(s.get("disenchantValue") or 0)
                       for s in shards)
        owned, champions = owned_items(lcu)
        chromas = eligible_chromas(lcu, owned, champions)

        print("=== League Blue Essence Emporium helper ===")
        print("Mode      : %s" % ("LIVE" if live else "DRY RUN (read-only)"))
        print("Blue Essence: %s   RP: %s" % (money(be), money(rp)))
        print("Champion shards: %d stack(s) / %d unit(s) -> +%s BE"
              % (len(shards), shard_units, money(shard_be)))
        print("Owned skins: %d   Owned champions: %d" % (len(owned), len(champions)))
        print("Eligible BE chromas: %d" % len(chromas))

        budget = be + (0 if args.skip_disenchant else shard_be)
        plan = []
        spent = 0
        for chroma in chromas:
            if args.skip_buy:
                break
            if args.max and len(plan) >= args.max:
                break
            if spent + chroma["price"] <= budget:
                plan.append(chroma)
                spent += chroma["price"]

        print("Plan      : buy %d chroma(s) for %s BE, %s BE left"
              % (len(plan), money(spent), money(budget - spent)))
        for chroma in plan[:15]:
            print("  %6s BE  %s" % (money(chroma["price"]), safe(chroma["name"])))
        if len(plan) > 15:
            print("  ... and %d more" % (len(plan) - 15))

        if not live:
            print("\nDry run: nothing was disenchanted or purchased.")
            print("Re-run with --yes to execute.")
            return 0

        if shards and not args.skip_disenchant:
            print("\nDisenchanting %d shard(s)..." % shard_units)
            done, failed = disenchant(lcu, shards)
            print("Disenchanted %d, failed %d." % (done, failed))
            balances = wallet(lcu)
            if not balances:
                print("Lost the wallet after disenchanting; stopping.")
                return 1
            be = balances[0]
            print("Blue Essence now: %s" % money(be))

        if args.skip_buy or not plan:
            print("\nNothing to buy.")
            return 0

        bought = 0
        skipped = 0
        errors = 0
        for chroma in plan:
            if chroma["price"] > be:
                break
            result, be_after, note = purchase(lcu, chroma, be)
            if result == "ok":
                bought += 1
                be = be_after
                print("  + %-55s %6s BE -> %s left"
                      % (safe(chroma["name"])[:55], money(chroma["price"]),
                         money(be)))
            elif result == "owned":
                skipped += 1
                print("  = already owned: %s" % safe(chroma["name"]))
                continue
            else:
                errors += 1
                print("  ! failed: %s (%s)" % (safe(chroma["name"]), note))
                break
            time.sleep(0.25)
            if bought % 20 == 0:
                time.sleep(1.0)

        final = wallet(lcu)
        if final:
            be = final[0]
        print("\nBought %d chroma(s). Skipped %d owned. Errors: %d."
              % (bought, skipped, errors))
        print("Blue Essence left: %s   RP: %s" % (money(be), money(rp)))
        return 0
    except RuntimeError as exc:
        print("Error: %s" % exc)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
