# Conan Airdrop Hunter 🕵️

A personal agent that lives on a **Fly.io Sprite** and hunts free
quest/airdrop leads for a no-deposit hunter. Built for Fly.io **Hack-mas**
(Dec 26, 2026 – Jan 1, 2027).

## What it does

1. **Scans** public sources: a curated list of free quest/testnet leads
   plus live trending tokens from the Dexscreener boosts API.
2. **Scores** every lead (free quests first; paid/risky meme tokens are
   watch-only, score 25).
3. **Saves its hunt log** through the Sprites **GitHub connector** gateway
   into a `conan-airdrop-hunter-log` repo — with **no Authorization header
   and no token on the Sprite**. The gateway identifies the Sprite,
   checks the connector access policy, and attaches the stored GitHub
   OAuth credential. Until the connector is granted, it falls back to a
   local `hunt-log.json` and says so on the page.

## How the connector works (the proof)

```text
GET http://sprite.internal/v1/gateway/list          # discover connectors
PUT http://sprite.internal/v1/gateway/github/<connection_id>/repos/<user>/conan-airdrop-hunter-log/contents/hunt-log.json
```

No `Authorization` header is sent. `GET /api/connector` on the agent shows
the live discovery result; `GET /api/hunt` runs a scan and reports where
the log was stored.

Sources: https://docs.fly.io/sprites/concepts/connectors

## Run it

On a Sprite (Python 3, stdlib only — no dependencies):

```bash
sprite-env services create hunter --cmd python3 --args /home/sprite/hackmas-conan/app.py --http-port 8080 --dir /home/sprite/hackmas-conan
```

Locally: `python3 app.py` then open http://localhost:8080

Env: `PORT` (default 8080), `SPRITES_GATEWAY`
(default `http://sprite.internal/v1/gateway`), `HUNTER_DATA`.

## Rules it follows

Free first, never deposit, never connect a main wallet, never promise a
payout. Scores are a triage aid, not financial advice.
