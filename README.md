# League Emporium Helper

A small, dependency-free Python script that **disenchants every champion shard** in your League of Legends loot, then spends the Blue Essence on **Essence Emporium chromas** — cheapest first, and only for skins you actually own.

> **This spends currency and destroys loot.** Disenchanting champion shards is permanent. The script runs in read-only **dry-run mode by default**; nothing happens until you pass `--yes`. Read the dry-run output first.

## Features

- **Dry run by default** — shows the exact shard count, BE gain, and purchase plan before touching anything.
- **All champion shards** — one-unit crafts for reliability; skin shards, skin rentals, chests, keys, and every other loot type are left alone.
- **Live Emporium prices** — reads the client's current store catalog, including the 2,000 BE sale price on regular chromas.
- **Owned skins only** — never buys a chroma whose base skin you don't own, and skips chromas you already have.
- **Cheapest first** — maximizes the number of chromas for your BE.
- **Never spends RP** — only items with a Blue Essence (`IP`) price qualify.
- **Idempotent** — safe to re-run; it re-reads loot, wallet, and ownership every time.
- **No third-party packages** — Python standard library only. No API key, no Riot account password, no telemetry.
- **Windows and macOS** — finds the client through its lockfile or process command line (Linux is not officially supported by League).

## Requirements

- Python 3.8 or newer
- League of Legends client **running and fully logged in**
- The Essence Emporium must be live (the script detects this automatically; if no BE-priced chromas exist, it buys nothing)

## Usage

```bash
# 1. Preview what would happen (safe, read-only)
python league_emporium.py

# 2. Do it
python league_emporium.py --yes

# Cap the number of chromas bought
python league_emporium.py --yes --max 20

# Only disenchant shards, don't buy anything
python league_emporium.py --yes --skip-buy

# Only buy chromas (keep your shards)
python league_emporium.py --yes --skip-disenchant
```

### Options

| Option | Meaning |
|---|---|
| `--yes` | Actually disenchant and buy. Without it the script is read-only. |
| `--max N` | Buy at most `N` chromas. |
| `--skip-disenchant` | Leave champion shards alone. |
| `--skip-buy` | Disenchant only; don't buy chromas. |
| `--lockfile PATH` | Point at a non-standard `lockfile` (custom install folder). |
| `--port` / `--token` | Advanced: connect to a specific LCU instance. |

The account password is never requested or stored. The script reads the local client's ephemeral API token from League's `lockfile` (or the running process command line) and keeps it in memory only.

### Example dry run

```
=== League Blue Essence Emporium helper ===
Mode      : DRY RUN (read-only)
Blue Essence: 45,230   RP: 0
Champion shards: 12 stack(s) / 18 unit(s) -> +9,840 BE
Owned skins: 120   Owned champions: 90
Eligible BE chromas: 87
Plan      : buy 27 chroma(s) for 54,000 BE, 1,070 BE left
   2,000 BE  Arcade Kai'Sa (Amethyst)
   2,000 BE  Arcade Kai'Sa (Catseye)
   ...
```

## How it works

Everything goes through the local **League Client Update (LCU)** API on `127.0.0.1`:

1. `GET /lol-loot/v1/player-loot` — find champion shards (`CHAMPION` loot with a disenchant recipe).
2. `POST /lol-loot/v1/recipes/CHAMPION_RENTAL_disenchant/craft?repeat=1` — disenchant one unit at a time.
3. `GET /lol-inventory/v1/wallet` and `/lol-inventory/v1/inventory` — read BE and authoritative skin/chroma ownership.
4. `GET /lol-store/v1/catalog` — find active `CHAMPION_SKIN` / `RECOLOR` items with an `IP` price, filtering to owned base skins.
5. `POST /lol-purchase-widget/v2/purchaseItems` — buy each chroma with `purchaseCurrencyInfo.currencyType = "IP"`.

The script does **not** inject into the game, automate gameplay, or contact any remote server other than the local client.

## Troubleshooting

**“Could not find the running League client.”**  
Open League, log in, and leave the client on the home screen. If it's installed somewhere unusual, pass `--lockfile "D:\Games\...\lockfile"`.

**“Could not read the wallet.”**  
The client is still loading or logged out. Wait until the home screen appears and retry.

**A purchase says “already owned”.**  
Harmless — ownership data changed between the plan and the purchase; the script skips it and continues. Re-running picks up where it left off.

**Nothing to buy.**  
Either the Emporium isn't live, every eligible chroma is already owned, or you have less BE than the cheapest chroma.

## Disclaimer

This is an unofficial community tool. It is not affiliated with or endorsed by Riot Games. It uses the local League Client API, which Riot does not officially support; using third-party tools may be against the Terms of Service and is done **at your own risk**. The author is not responsible for account actions, lost Blue Essence, or disenchanted loot. Always run the dry run first.

## License

MIT — see [LICENSE](LICENSE).
