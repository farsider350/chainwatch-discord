#!/usr/bin/env python3
"""ChainWatch Discord: announce new blocks from Bitcoin-compatible RPC nodes."""
import json, logging, os, time, urllib.request, urllib.error
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "state.json"
LOG = logging.getLogger("chainwatch")

class RPC:
    def __init__(self, coin):
        self.coin = coin
        self.url = coin["rpc_url"].rstrip("/")
        self.user = coin.get("rpc_user", "")
        self.password = coin.get("rpc_password", "")
        self.cookie_file = coin.get("rpc_cookie")
        self.timeout = int(coin.get("rpc_timeout", 20))
        self.counter = 0

    def call(self, method, params=None):
        self.counter += 1
        payload = json.dumps({"jsonrpc": "1.0", "id": self.counter,
                              "method": method, "params": params or []}).encode()
        headers = {"Content-Type": "application/json"}
        if self.cookie_file:
            cookie = Path(self.cookie_file).expanduser().read_text().strip()
            auth = cookie
        else:
            auth = f"{self.user}:{self.password}"
        import base64
        headers["Authorization"] = "Basic " + base64.b64encode(auth.encode()).decode()
        req = urllib.request.Request(self.url, payload, headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                result = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")
            raise RuntimeError(f"RPC HTTP {e.code}: {body[:300]}") from e
        except Exception as e:
            raise RuntimeError(f"RPC request failed: {e}") from e
        if result.get("error"):
            raise RuntimeError(f"RPC {method}: {result['error']}")
        return result.get("result")

def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

def save_state(state):
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(STATE_FILE)

def discord_post(webhook, embed):
    body = json.dumps({"embeds": [embed]}).encode()
    req = urllib.request.Request(webhook, body, {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            if response.status not in (200, 204):
                raise RuntimeError(f"Discord returned HTTP {response.status}")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Discord HTTP {e.code}: {e.read().decode(errors='replace')[:300]}")

def shorten(value, limit=64):
    if not value: return "N/A"
    return value if len(value) <= limit else value[:limit-3] + "..."

def block_embed(coin, block, block_hash, difficulty, height):
    txs = block.get("tx", [])
    tx_count = len(txs)
    reward = "N/A"
    try:
        # verbosity=2 gives decoded transactions. First transaction is normally coinbase.
        coinbase = txs[0]
        outs = coinbase.get("vout", [])
        amount = sum(float(o.get("value", 0)) for o in outs)
        reward = f"{amount:,.8f}".rstrip("0").rstrip(".") + f" {coin.get('symbol', coin['name'])}"
    except Exception:
        pass
    timestamp = block.get("time")
    when = datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC") if timestamp else "Unknown"
    fields = [
        {"name": "Height", "value": f"`{height:,}`", "inline": True},
        {"name": "Transactions", "value": f"`{tx_count:,}`", "inline": True},
        {"name": "Difficulty", "value": f"`{difficulty:,.6g}`" if isinstance(difficulty, (int,float)) else "`N/A`", "inline": True},
        {"name": "Block Reward", "value": f"`{reward}`", "inline": True},
        {"name": "Time", "value": when, "inline": True},
        {"name": "Block Hash", "value": f"`{shorten(block_hash, 80)}`", "inline": False},
    ]
    explorer = coin.get("block_explorer")
    if explorer:
        fields.append({"name": "Explorer", "value": f"[View block]({explorer.rstrip('/')}/{height})", "inline": False})
    return {
        "title": f"🟢 {coin['name']} — New Block",
        "description": f"Block **{height:,}** has been mined.",
        "color": int(coin.get("embed_color", 0x2ECC71)),
        "fields": fields,
        "footer": {"text": "ChainWatch Discord"},
        "timestamp": datetime.now(timezone.utc).isoformat()
    }

def get_tip(rpc):
    info = rpc.call("getblockchaininfo")
    return int(info["blocks"]), info.get("bestblockhash")

def process_coin(coin, state):
    name = coin["name"]
    rpc = RPC(coin)
    height, tip_hash = get_tip(rpc)
    previous = state.get(name)
    if previous is None:
        state[name] = {"height": height, "hash": tip_hash}
        save_state(state)
        if coin.get("announce_startup_tip", False) and tip_hash:
            announce_block(coin, rpc, height, tip_hash)
        LOG.info("%s initialized at height %s", name, height)
        return

    old_height = int(previous.get("height", height))
    old_hash = previous.get("hash")
    # Detect reorgs by comparing the stored block hash at our stored height.
    if old_height <= height and old_hash:
        try:
            current_old_hash = rpc.call("getblockhash", [old_height])
            if current_old_hash != old_hash:
                LOG.warning("%s reorg detected near height %s; resetting checkpoint", name, old_height)
                state[name] = {"height": height, "hash": tip_hash}
                save_state(state)
                if coin.get("announce_reorg", False):
                    discord_post(coin["webhook"], {
                        "title": f"⚠️ {name} — Chain Reorganization",
                        "description": f"Stored checkpoint changed at height {old_height:,}. Reset to current tip {height:,}.",
                        "color": 0xE67E22
                    })
                return
        except Exception as e:
            LOG.warning("%s checkpoint check failed: %s", name, e)

    if height <= old_height:
        return

    max_catchup = int(coin.get("max_catchup_blocks", 5))
    start = max(old_height + 1, height - max_catchup + 1)
    if height - old_height > max_catchup:
        LOG.warning("%s advanced %s blocks; only announcing last %s", name, height-old_height, max_catchup)
    for h in range(start, height + 1):
        bh = rpc.call("getblockhash", [h])
        announce_block(coin, rpc, h, bh)
    state[name] = {"height": height, "hash": tip_hash}
    save_state(state)

def announce_block(coin, rpc, height, block_hash):
    block = rpc.call("getblock", [block_hash, 2])
    try:
        difficulty = rpc.call("getdifficulty")
    except Exception:
        difficulty = None
    embed = block_embed(coin, block, block_hash, difficulty, height)
    discord_post(coin["webhook"], embed)
    LOG.info("%s announced block %s", coin["name"], height)

def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config_path = Path(os.environ.get("CHAINWATCH_CONFIG", ROOT / "config.yml"))
    config = yaml.safe_load(config_path.read_text())
    interval = max(5, int(config.get("poll_interval", 15)))
    state = load_state()
    coins = config.get("coins", [])
    if not coins:
        raise SystemExit("No coins configured in config.yml")
    LOG.info("ChainWatch started: monitoring %d coin(s), polling every %ss", len(coins), interval)
    while True:
        for coin in coins:
            if not coin.get("enabled", True):
                continue
            try:
                process_coin(coin, state)
            except Exception as e:
                LOG.error("%s: %s", coin.get("name", "coin"), e)
        time.sleep(interval)

if __name__ == "__main__":
    main()
