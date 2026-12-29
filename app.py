#!/usr/bin/env python3
"""Conan Airdrop Hunter - a personal agent on a Fly.io Sprite.

Scans free quest/airdrop leads from public sources, scores them for a
no-deposit hunter, and stores the hunt log through the Sprites GitHub
connector gateway (no token ever lives on the Sprite). Falls back to a
local log file until the connector is granted.
"""
import base64, html, json, os, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer

PORT = int(os.environ.get("PORT", "8080"))
GATEWAY = os.environ.get("SPRITES_GATEWAY", "http://sprite.internal/v1/gateway")
DATA = os.environ.get("HUNTER_DATA", os.path.join(os.path.dirname(__file__), "hunt-log.json"))

CURATED = [
    {"name": "Zentra Finance quests", "url": "https://app.zentraone.xyz/quests",
     "kind": "quest XP", "cost": "free", "note": "Season 1 XP converts to $ZNT at season end (rate not final). Beta wallet, no deposit."},
    {"name": "Polyester testnet", "url": "https://testnet.polyester.com",
     "kind": "testnet trading", "cost": "free", "note": "Paper assets only, daily claim. No token/airdrop officially announced."},
    {"name": "Bullgem mining", "url": "https://gem.bullshot.io/",
     "kind": "free mining game", "cost": "free", "note": "GEMS/XP mining, conversion unconfirmed. Never deposit."},
    {"name": "Wide Worlds campaigns", "url": "https://wideworlds.com",
     "kind": "creator campaign", "cost": "free", "note": "Post official clips, paid by views. Review ~48h."},
    {"name": "RollerCoin free events", "url": "https://rollercoin.com",
     "kind": "free game event", "cost": "free", "note": "Daily bonus + free mini-games only."},
]

def fetch_json(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": "conan-airdrop-hunter/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def scan():
    leads = [dict(x, source="curated", score=80) for x in CURATED]
    try:
        boosts = fetch_json("https://api.dexscreener.com/token-boosts/top/v1")
        for b in boosts[:8]:
            leads.append({
                "name": f"Trending token {b.get('tokenAddress','')[:8]}… ({b.get('chainId')})",
                "url": b.get("url", ""), "kind": "meme watch", "cost": "paid/risky",
                "note": (b.get("description") or "")[:140],
                "source": "dexscreener boosts", "score": 25})
    except Exception as e:
        leads.append({"name": "Dexscreener scan failed", "url": "", "kind": "error",
                      "cost": "-", "note": str(e)[:120], "source": "dexscreener", "score": 0})
    leads.sort(key=lambda x: -x["score"])
    return {"scanned_at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "leads": leads}

def connector_status():
    """Discover connectors via the Sprites gateway. No Authorization header:
    the gateway identifies this Sprite by identity."""
    try:
        d = fetch_json(f"{GATEWAY}/list", timeout=8)
    except Exception as e:
        return {"connected": [], "error": str(e)[:160]}
    conns = d.get("connections") or d.get("connected") or []
    return {"connected": conns, "raw_keys": list(d.keys())}

def github_base():
    st = connector_status()
    for c in st.get("connected", []):
        if isinstance(c, dict) and c.get("provider") == "github":
            return c.get("gateway_base_url"), st
    return None, st

def save_log(report):
    """Store hunt log: GitHub repo file via connector, else local file."""
    base, st = github_base()
    if base:
        try:
            user = fetch_json(f"{base}/user")
            login = user["login"]
            payload = {
                "message": f"hunt log {report['scanned_at']}",
                "content": base64.b64encode(json.dumps(report, indent=2).encode()).decode(),
            }
            try:  # updating an existing file needs its blob sha, else GitHub 422s
                cur = fetch_json(f"{base}/repos/{login}/conan-airdrop-hunter-log/contents/hunt-log.json")
                if cur.get("sha"):
                    payload["sha"] = cur["sha"]
            except Exception:
                pass
            body = json.dumps(payload).encode()
            req = urllib.request.Request(
                f"{base}/repos/{login}/conan-airdrop-hunter-log/contents/hunt-log.json",
                data=body, method="PUT",
                headers={"Content-Type": "application/json", "User-Agent": "conan-airdrop-hunter"})
            try:
                with urllib.request.urlopen(req, timeout=15) as r:
                    return {"stored": "github-connector", "status": r.status, "user": login}
            except urllib.error.HTTPError as e:
                if e.code == 404:  # repo missing: create it, then retry once
                    req2 = urllib.request.Request(
                        f"{base}/user/repos", method="POST",
                        data=json.dumps({"name": "conan-airdrop-hunter-log", "private": False}).encode(),
                        headers={"Content-Type": "application/json", "User-Agent": "conan-airdrop-hunter"})
                    urllib.request.urlopen(req2, timeout=15).read()
                    with urllib.request.urlopen(req, timeout=15) as r:
                        return {"stored": "github-connector", "status": r.status, "user": login}
                raise
        except Exception as e:
            return {"stored": "local-fallback", "connector_error": str(e)[:200]}
    with open(DATA, "w") as f:
        json.dump(report, f, indent=2)
    return {"stored": "local (connector not granted yet)", "connector": st}

PAGE = """<!doctype html><html><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>Conan Airdrop Hunter</title>
<style>body{font-family:system-ui;background:#0b1020;color:#e8ecff;margin:0;padding:24px}
.card{background:#151c38;border-radius:14px;padding:16px;margin:12px 0}
a{color:#8ab4ff}.score{float:right;background:#2b3a7a;border-radius:8px;padding:2px 8px}
small{color:#aab}</style></head><body>
<h1>🕵️ Conan Airdrop Hunter</h1>
<p>A personal agent living on a Fly.io Sprite. It scans free quest/airdrop
leads, scores them for a no-deposit hunter, and saves its hunt log through
the Sprites <b>GitHub connector</b> — the token never enters the Sprite.</p>
<p><small>Scanned: {when} · Log: {stored}</small></p>
{cards}
<p><small>Free leads first. Paid/risky tokens are watch-only. Nothing here is financial advice.</small></p>
</body></html>"""

class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            return self._send(200, "ok", "text/plain")
        if self.path == "/api/hunt":
            report = scan(); report["save"] = save_log(report)
            return self._send(200, json.dumps(report, indent=2), "application/json")
        if self.path == "/api/connector":
            return self._send(200, json.dumps(connector_status(), indent=2, default=str), "application/json")
        report = scan(); saved = save_log(report)
        cards = "".join(
            f'<div class=card><span class=score>{l["score"]}</span>'
            f'<b>{html.escape(l["name"])}</b> <small>{html.escape(l["kind"])} · {html.escape(l["cost"])} · {html.escape(l["source"])}</small>'
            f'<br>{html.escape(l["note"])}<br><a href="{html.escape(l["url"])}">{html.escape(l["url"])}</a></div>'
            for l in report["leads"])
        page = (PAGE.replace("{when}", report["scanned_at"])
                    .replace("{stored}", html.escape(str(saved.get("stored"))))
                    .replace("{cards}", cards))
        self._send(200, page, "text/html")
    def _send(self, code, body, ctype):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass

if __name__ == "__main__":
    print(f"Conan Airdrop Hunter on :{PORT}, gateway {GATEWAY}", flush=True)
    HTTPServer(("0.0.0.0", PORT), H).serve_forever()
