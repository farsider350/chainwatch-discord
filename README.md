# ChainWatch Discord

A lightweight Python bot that polls Bitcoin-compatible coin RPC nodes and announces newly mined blocks to Discord webhooks.

## Features
- Multiple coin RPCs in one process
- New-block embeds (height, hash, tx count, difficulty, approximate coinbase output total, timestamp)
- Per-coin Discord webhook
- Persistent checkpoint (`state.json`) to avoid repeating the current tip on startup
- Basic checkpoint reorg detection
- Configurable polling and catch-up limit
- No explorer API required

## Quick start (Ubuntu)
```bash
sudo apt update
sudo apt install -y python3 python3-venv
cd chainwatch-discord
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp config.example.yml config.yml
nano config.yml
python chainwatch.py
```

Set each node's RPC server enabled, credentials, and bind/firewall so ChainWatch can reach it. Prefer `127.0.0.1` when the bot runs on the same machine as the node. Do **not** expose RPC ports publicly.

## Discord webhook
In Discord: Server Settings → Integrations → Webhooks → New Webhook. Copy the webhook URL and paste it into that coin's `webhook` setting. Keep it secret.

## Configuration
- `poll_interval`: seconds between checks (minimum 5)
- `enabled`: skip a coin when false
- `rpc_url`, `rpc_user`, `rpc_password`: RPC endpoint/auth
- `rpc_cookie`: optional cookie file path; if supplied, cookie auth is used
- `block_explorer`: optional base URL; bot appends block height
- `announce_startup_tip`: announce the node's current tip on first run
- `announce_reorg`: send a Discord alert when checkpoint hash changes
- `max_catchup_blocks`: maximum number of blocks to announce after downtime

On first run, it records the current tip without posting old blocks unless `announce_startup_tip` is true.

## Run as a service
Edit `chainwatch.service` to point at the correct folder and Linux user, then:
```bash
sudo cp chainwatch.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now chainwatch
sudo systemctl status chainwatch
journalctl -u chainwatch -f
```

## Notes / limitations
- Designed for Bitcoin Core-style JSON-RPC. Some forks differ in RPC methods, block verbosity, or transaction output formatting.
- Reward is the sum of coinbase transaction outputs, so fees are included. It may show `N/A` if the fork doesn't return decoded transactions with verbosity 2.
- Basic reorg handling resets the checkpoint and optionally alerts; it does not backtrack and reconcile a full fork.
