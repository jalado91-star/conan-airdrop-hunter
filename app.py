#!/usr/bin/env python3
"""Conan Airdrop Hunter - a personal agent on a Fly.io Sprite.

Scans free quest/airdrop leads, risk-scores trending meme tokens with live
Dexscreener pair data (liquidity, volume, pair age, price change, buy/sell
txns), keeps a hunt history, and stores the log through the Sprites GitHub
connector gateway (no token ever lives on the Sprite).
"""
import base64, html, json, os, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer

PORT = int(os.environ.get("PORT", "8080"))
GATEWAY = os.environ.get("SPRITES_GATEWAY", "http://sprite.internal/v1/gateway")
DATA = os.path.join(os.path.dirname(__file__), "hunt-log.json")
HISTORY = os.path.join(os.path.dirname(__file__), "hunt-history.json")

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
    req = urllib.request.Request(url, headers={"User-Agent": "conan-airdrop-hunter/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def risk_score(pair):
    """0-100 safety score for a meme pair. Higher = less dangerous."""
    liq = (pair.get("liquidity") or {}).get("usd") or 0
    vol = (pair.get("volume") or {}).get("h24") or 0
    chg = (pair.get("priceChange") or {}).get("h24") or 0
    tx = (pair.get("txns") or {}).get("h24") or {}
    buys, sells = tx.get("buys") or 0, tx.get("sells") or 0
    created = pair.get("pairCreatedAt") or 0
    age_h = max(0.0, (time.time() * 1000 - created) / 3.6e6) if created else 0
    score, flags = 50, []
    if liq < 5000: score -= 35; flags.append("liquidity under $5k — one sell can nuke it")
    elif liq < 25000: score -= 20; flags.append("thin liquidity (<$25k)")
    elif liq < 100000: score -= 5
    else: score += 15
    if vol < 10000: score -= 10; flags.append("low 24h volume")
    elif vol > 500000: score += 10
    if age_h < 1: score -= 20; flags.append("pair under 1h old")
    elif age_h < 24: score -= 8; flags.append("pair under 24h old")
    elif age_h > 24 * 30: score += 10
    if chg > 300: score -= 15; flags.append(f"already +{chg:.0f}% in 24h — chasing")
    elif chg < -50: score -= 10; flags.append(f"down {chg:.0f}% in 24h")
    total = buys + sells
    if total and sells / total > 0.65: score -= 12; flags.append("sellers dominating txns")
    score = max(0, min(100, score))
    label = "EXTREME RISK" if score < 25 else "HIGH RISK" if score < 45 else "RISKY" if score < 65 else "WATCH"
    return score, label, flags, {"liquidity_usd": round(liq), "volume_h24": round(vol),
            "price_change_h24": chg, "buys_h24": buys, "sells_h24": sells,
            "pair_age_hours": round(age_h, 1)}

def scan():
    leads = [dict(x, source="curated", score=80, risk="FREE") for x in CURATED]
    try:
        boosts = fetch_json("https://api.dexscreener.com/token-boosts/top/v1")[:8]
        addrs = ",".join(b["tokenAddress"] for b in boosts if b.get("tokenAddress"))
        pairs = {}
        try:
            for p in fetch_json(f"https://api.dexscreener.com/latest/dex/tokens/{addrs}").get("pairs") or []:
                a = (p.get("baseToken") or {}).get("address", "")
                liq = (p.get("liquidity") or {}).get("usd") or 0
                if a not in pairs or liq > ((pairs[a].get("liquidity") or {}).get("usd") or 0):
                    pairs[a] = p
        except Exception:
            pass
        for b in boosts:
            addr = b.get("tokenAddress", "")
            p = pairs.get(addr)
            lead = {"name": f"{(p.get('baseToken') or {}).get('symbol') if p else addr[:8]} ({b.get('chainId')})",
                    "url": b.get("url", ""), "kind": "meme watch", "cost": "paid/risky",
                    "note": (b.get("description") or "")[:140], "source": "dexscreener boosts"}
            if p:
                lead["score"], lead["risk"], lead["flags"], lead["metrics"] = risk_score(p)
                lead["name"] = f"${(p.get('baseToken') or {}).get('symbol','?')} — {(p.get('baseToken') or {}).get('name','')} ({b.get('chainId')})"
            else:
                lead.update(score=10, risk="EXTREME RISK", flags=["no live pair data found"], metrics={})
            leads.append(lead)
    except Exception as e:
        leads.append({"name": "Dexscreener scan failed", "url": "", "kind": "error", "cost": "-",
                      "note": str(e)[:120], "source": "dexscreener", "score": 0, "risk": "ERROR"})
    leads.sort(key=lambda x: -x["score"])
    return {"scanned_at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "leads": leads}

def connector_status():
    try:
        d = fetch_json(f"{GATEWAY}/list", timeout=8)
    except Exception as e:
        return {"connected": [], "error": str(e)[:160]}
    return {"connected": d.get("connections") or d.get("connected") or [], "raw_keys": list(d.keys())}

def github_base():
    st = connector_status()
    for c in st.get("connected", []):
        if isinstance(c, dict) and c.get("provider") == "github":
            return c.get("gateway_base_url"), st
    return None, st

def gh_put(base, login, repo, path, obj, message):
    payload = {"message": message,
               "content": base64.b64encode(json.dumps(obj, indent=2).encode()).decode()}
    try:
        cur = fetch_json(f"{base}/repos/{login}/{repo}/contents/{path}")
        if cur.get("sha"):
            payload["sha"] = cur["sha"]
    except Exception:
        pass
    req = urllib.request.Request(f"{base}/repos/{login}/{repo}/contents/{path}",
        data=json.dumps(payload).encode(), method="PUT",
        headers={"Content-Type": "application/json", "User-Agent": "conan-airdrop-hunter"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status

def load_history(base, login):
    """Previous hunt log from the GitHub repo via connector (or local file)."""
    if base:
        try:
            cur = fetch_json(f"{base}/repos/{login}/conan-airdrop-hunter-log/contents/hunt-history.json")
            return json.loads(base64.b64decode(cur["content"]).decode())
        except Exception:
            pass
    try:
        with open(HISTORY) as f:
            return json.load(f)
    except Exception:
        return []

def save_log(report):
    base, st = github_base()
    summary = {"scanned_at": report["scanned_at"],
               "leads": [{"name": l["name"], "score": l["score"], "risk": l.get("risk")} for l in report["leads"]]}
    if base:
        try:
            login = fetch_json(f"{base}/user")["login"]
            history = load_history(base, login)
            prev = history[-1] if history else None
            if not history or history[-1]["scanned_at"] != report["scanned_at"]:
                history = (history + [summary])[-20:]
            status = gh_put(base, login, "conan-airdrop-hunter-log", "hunt-log.json",
                            report, f"hunt log {report['scanned_at']}")
            gh_put(base, login, "conan-airdrop-hunter-log", "hunt-history.json",
                   history, f"hunt history {report['scanned_at']}")
            return {"stored": "github-connector", "status": status, "user": login}, history, prev
        except Exception as e:
            return {"stored": "local-fallback", "connector_error": str(e)[:200]}, [], None
    with open(DATA, "w") as f:
        json.dump(report, f, indent=2)
    return {"stored": "local (connector not granted yet)"}, [], None

def diff_leads(prev, report):
    if not prev:
        return []
    old = {l["name"]: l["score"] for l in prev["leads"]}
    out = []
    for l in report["leads"]:
        if l["name"] not in old:
            out.append(f"NEW lead: {l['name']} (score {l['score']})")
        elif old[l["name"]] != l["score"]:
            out.append(f"{l['name']}: score {old[l['name']]} → {l['score']}")
    for name in old:
        if name not in {l["name"] for l in report["leads"]}:
            out.append(f"GONE: {name}")
    return out

def money(n):
    return f"${n/1e6:.2f}M" if n >= 1e6 else f"${n/1e3:.1f}k" if n >= 1e3 else f"${n:.0f}"

def card(l):
    risk = l.get("risk", "")
    cls = "free" if risk == "FREE" else "extreme" if "EXTREME" in risk else "high" if "HIGH" in risk else "risky"
    m = l.get("metrics") or {}
    metrics = ""
    if m:
        metrics = (f'<div class=metrics><span>Liquidity <b>{money(m["liquidity_usd"])}</b></span>'
                   f'<span>Vol 24h <b>{money(m["volume_h24"])}</b></span>'
                   f'<span>Price 24h <b>{m["price_change_h24"]:+.1f}%</b></span>'
                   f'<span>Buys/Sells <b>{m["buys_h24"]}/{m["sells_h24"]}</b></span>'
                   f'<span>Pair age <b>{m["pair_age_hours"]}h</b></span></div>')
    flags = "".join(f'<div class=flag>⚠ {html.escape(f)}</div>' for f in l.get("flags", []))
    return (f'<div class="card {cls}" data-kind="{cls}"><div class=head>'
            f'<b>{html.escape(l["name"])}</b><span class="badge {cls}">{html.escape(risk)} · {l["score"]}</span></div>'
            f'<small>{html.escape(l["kind"])} · {html.escape(l["cost"])} · {html.escape(l["source"])}</small>'
            f'<p>{html.escape(l["note"])}</p>{metrics}{flags}'
            f'<a href="{html.escape(l["url"])}" target=_blank rel=noopener>Open lead ↗</a></div>')

PAGE = """<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>Conan Airdrop Hunter — personal agent on a Fly.io Sprite</title>
<style>
*{box-sizing:border-box}body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;background:radial-gradient(1000px 500px at 80% -10%,#1d2a6b 0,transparent 60%),radial-gradient(800px 400px at 0 0,#3b1454 0,transparent 55%),#070b18;color:#e8ecff;margin:0;padding:20px;max-width:920px;margin-inline:auto;min-height:100vh}
.hero{text-align:center;padding:38px 16px 10px;animation:fade .8s ease both}
.hero .mascot{width:min(180px,44vw);height:auto;border-radius:28px;border:2px solid #33428a;box-shadow:0 18px 44px rgba(59,91,255,.35);display:inline-block;animation:bob 3s ease-in-out infinite}
h1{font-size:clamp(1.9rem,6vw,2.9rem);margin:.15em 0;background:linear-gradient(90deg,#8ab4ff,#c084fc,#2ecc71);-webkit-background-clip:text;background-clip:text;color:transparent;letter-spacing:-.02em}
.tagline{font-size:clamp(1rem,3.5vw,1.2rem);color:#c9d2f2;margin:.2em 0}
.pills{display:flex;gap:8px;justify-content:center;flex-wrap:wrap;margin:14px 0}
.pill{background:#141d3d;border:1px solid #33428a;border-radius:99px;padding:5px 13px;font-size:.85rem;color:#c9d2f2}
.sub{color:#aab4d8;line-height:1.6;text-align:center;max-width:680px;margin:8px auto}
@keyframes fade{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
@keyframes bob{0%,100%{transform:translateY(0) rotate(-3deg)}50%{transform:translateY(-9px) rotate(3deg)}}
.card{animation:fade .6s ease both;transition:transform .18s ease,border-color .18s ease}
.card:hover{transform:translateY(-3px);border-color:#4a5fc0}
.bar{display:flex;gap:8px;flex-wrap:wrap;margin:16px 0}
button{background:#1b2650;color:#e8ecff;border:1px solid #33428a;border-radius:99px;padding:8px 16px;cursor:pointer;font-size:.95rem}
button.on{background:#3b5bff;border-color:#3b5bff}
.card{background:linear-gradient(160deg,#141d3d,#0e1430);border:1px solid #26336e;border-left:5px solid #3b5bff;border-radius:14px;padding:16px;margin:12px 0}
.card.free{border-left-color:#2ecc71}.card.extreme{border-left-color:#e74c3c}.card.high{border-left-color:#e67e22}.card.risky{border-left-color:#f1c40f}
.head{display:flex;justify-content:space-between;gap:10px;align-items:start}
.badge{white-space:nowrap;border-radius:8px;padding:3px 9px;font-size:.8rem;font-weight:700;background:#2b3a7a}
.badge.free{background:#14532d}.badge.extreme{background:#7f1d1d}.badge.high{background:#7c2d12}.badge.risky{background:#713f12}
small{color:#93a0c9}p{margin:.5em 0;color:#d5dbf5}a{color:#8ab4ff}
.metrics{display:flex;gap:14px;flex-wrap:wrap;background:#0a0f24;border-radius:10px;padding:10px 12px;margin:10px 0;font-size:.88rem;color:#aab4d8}
.metrics b{color:#fff}.flag{color:#ffb3ab;font-size:.9rem;margin:4px 0}
.hist{background:#0e1430;border:1px dashed #33428a;border-radius:14px;padding:14px 16px;margin:18px 0}
.hist li{margin:4px 0;color:#c9d2f2}footer{color:#7784ad;font-size:.85rem;margin-top:24px;line-height:1.6}
</style></head><body>
<div class=hero><img class=mascot src=/mascot.webp alt="Detective Conan holding a magnifying glass" width=512 height=512>
<h1>Conan Airdrop Hunter</h1>
<p class=tagline>Free quests first. Meme rugs flagged. Zero deposits, ever.</p>
<div class=pills><span class=pill>🎄 Fly.io Hack-mas</span><span class=pill>🧚 Runs on a Sprite</span>
<span class=pill>🔌 GitHub connector</span><span class=pill>🛡️ No token on the box</span></div></div>
<p class=sub>A personal agent living on a <b>Fly.io Sprite</b>. It scans free quest/airdrop
leads, <b>risk-scores trending meme tokens</b> with live Dexscreener pair data, tracks how
leads change between hunts, and saves its log through the Sprites <b>GitHub connector</b> —
the token never enters the Sprite.</p>
<p style=text-align:center><small>🕐 Scanned: {when} · 💾 Log stored via: {stored} · 🎯 {count} leads</small></p>
<div class=bar>
<button class=on onclick="filt('all',this)">All leads</button>
<button onclick="filt('free',this)">🟢 Free quests</button>
<button onclick="filt('meme',this)">🔴 Risky memes</button>
<button onclick="location.reload()">↻ Scan again</button>
</div>
{cards}
{history}
<footer>Free leads first, never deposit, never connect a main wallet. Meme scores are a
danger meter, not a buy signal — thin liquidity and brand-new pairs are how hunters get rugged.
Nothing here is financial advice. API: <a href=/api/hunt>/api/hunt</a> ·
<a href=/api/connector>/api/connector</a></footer>
<script>
function filt(k,btn){{document.querySelectorAll('.bar button').forEach(b=>b.classList.remove('on'));btn.classList.add('on');
document.querySelectorAll('.card').forEach(c=>{{const kind=c.dataset.kind;
c.style.display=(k==='all'||(k==='free'&&kind==='free')||(k==='meme'&&kind!=='free'))?'':'none'}})}}
</script></body></html>"""

class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            return self._send(200, "ok", "text/plain")
        if self.path == "/mascot.webp":
            try:
                with open(os.path.join(os.path.dirname(__file__), "mascot.webp"), "rb") as f:
                    b = f.read()
            except Exception:
                return self._send(404, "not found", "text/plain")
            self.send_response(200)
            self.send_header("Content-Type", "image/webp")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers(); self.wfile.write(b)
            return
        if self.path == "/api/connector":
            return self._send(200, json.dumps(connector_status(), indent=2, default=str), "application/json")
        report = scan()
        saved, history, prev = save_log(report)
        changes = diff_leads(prev, report)
        if self.path == "/api/hunt":
            report["save"] = saved
            report["changes_since_last_hunt"] = changes
            report["history_scans"] = len(history)
            return self._send(200, json.dumps(report, indent=2), "application/json")
        hist_html = ""
        if history or changes:
            items = "".join(f"<li>{html.escape(c)}</li>" for c in changes) or "<li>No changes since last hunt.</li>"
            scans = "".join(f"<li>{html.escape(h['scanned_at'])} — {len(h['leads'])} leads</li>" for h in history[-5:])
            hist_html = (f'<div class=hist><b>🧭 Hunt history</b> (saved in GitHub via connector)'
                         f'<p><small>Changes since last hunt:</small></p><ul>{items}</ul>'
                         f'<p><small>Recent scans:</small></p><ul>{scans}</ul></div>')
        page = (PAGE.replace("{when}", report["scanned_at"])
                    .replace("{stored}", html.escape(str(saved.get("stored"))))
                    .replace("{count}", str(len(report["leads"])))
                    .replace("{cards}", "".join(card(l) for l in report["leads"]))
                    .replace("{history}", hist_html))
        self._send(200, page, "text/html")
    def _send(self, code, body, ctype):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass

if __name__ == "__main__":
    print(f"Conan Airdrop Hunter v2 on :{PORT}, gateway {GATEWAY}", flush=True)
    HTTPServer(("0.0.0.0", PORT), H).serve_forever()
