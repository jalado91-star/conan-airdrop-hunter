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

def card(l, i=0):
    risk = l.get("risk", "")
    cls = "free" if risk == "FREE" else "extreme" if "EXTREME" in risk else "high" if "HIGH" in risk else "risky"
    verdict = {"free": "SAFE", "extreme": "WANTED", "high": "SUSPECT", "risky": "SUSPECT"}[cls]
    m = l.get("metrics") or {}
    metrics = ""
    if m:
        metrics = ('<div class=metrics><span class=evtag>Liquidity <b>' + money(m["liquidity_usd"]) + '</b></span>'
                   '<span class=evtag>Vol 24h <b>' + money(m["volume_h24"]) + '</b></span>'
                   '<span class=evtag>Price 24h <b>' + format(m["price_change_h24"], "+.1f") + '%</b></span>'
                   '<span class=evtag>Buys/Sells <b>' + str(m["buys_h24"]) + '/' + str(m["sells_h24"]) + '</b></span>'
                   '<span class=evtag>Pair age <b>' + str(m["pair_age_hours"]) + 'h</b></span></div>')
    flags = "".join('<div class=flag>🔎 Evidence: ' + html.escape(f) + '</div>' for f in l.get("flags", []))
    return ('<article class="card ' + cls + '" data-kind="' + cls + '" style="animation-delay:' + str(round(i*0.08,2)) + 's"><span class=pin></span>'
            '<div class=filetab>CASE FILE #' + str(i + 1).zfill(3) + ' · ' + html.escape(l["kind"]).upper() + '</div>'
            '<div class=head><b>' + html.escape(l["name"]) + '</b>'
            '<span class="stamp ' + cls + '">' + verdict + ' · ' + str(l["score"]) + '</span></div>'
            '<small>' + html.escape(l["kind"]) + ' · ' + html.escape(l["cost"]) + ' · source: ' + html.escape(l["source"]) + '</small>'
            '<p>' + html.escape(l["note"]) + '</p>' + metrics + flags +
            '<a href="' + html.escape(l["url"]) + '" target=_blank rel=noopener>Open case file ↗</a></article>')

PAGE = """<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>Conan Airdrop Hunter — Case File: Free Quests, Flagged Rugs</title>
<style>
*{box-sizing:border-box}
body{font-family:Georgia,"Times New Roman",serif;margin:0;min-height:100vh;color:#e9e2d0;
background:
 radial-gradient(900px 480px at 85% -10%,rgba(192,57,43,.28) 0,transparent 60%),
 radial-gradient(800px 420px at 0 0,rgba(38,64,160,.35) 0,transparent 55%),
 repeating-linear-gradient(0deg,rgba(255,255,255,.016) 0 2px,transparent 2px 5px),
 repeating-linear-gradient(90deg,rgba(0,0,0,.22) 0 2px,transparent 2px 7px),
 #14100c;padding:20px}
.wrap{max-width:920px;margin-inline:auto;position:relative}
.wrap:before{content:"";position:absolute;inset:0;pointer-events:none;opacity:.5;
background:radial-gradient(circle at 92% 60px,transparent 0 34px,rgba(233,226,208,.14) 35px 36px,transparent 37px),
radial-gradient(circle at 92% 60px,transparent 0 24px,rgba(233,226,208,.12) 25px 26px,transparent 27px),
radial-gradient(circle at 92% 60px,transparent 0 14px,rgba(233,226,208,.10) 15px 16px,transparent 17px)}
.hero{text-align:center;padding:30px 14px 8px;animation:fade .8s ease both;position:relative}
.casehead{font-family:"Courier New",monospace;letter-spacing:.35em;font-size:.78rem;color:#d8b25c;text-transform:uppercase}
.polaroid{display:inline-block;background:#f3ead6;padding:10px 10px 26px;margin:16px 0 6px;transform:rotate(-3deg);
box-shadow:0 20px 44px rgba(0,0,0,.55);position:relative;border-radius:3px}
.polaroid:before{content:"";position:absolute;top:-11px;left:50%;width:22px;height:22px;margin-left:-11px;border-radius:50%;
background:radial-gradient(circle at 35% 30%,#ff8a7a,#c0392b 65%);box-shadow:0 4px 8px rgba(0,0,0,.5);z-index:2}
.polaroid:after{content:"the detective";position:absolute;bottom:4px;left:0;right:0;font-family:"Courier New",monospace;
font-size:.8rem;color:#5a4a33;letter-spacing:.15em}
.hero .mascot{width:min(170px,42vw);height:auto;display:block;animation:bob 3s ease-in-out infinite}
h1{font-family:"Courier New",monospace;font-size:clamp(1.8rem,6vw,2.8rem);margin:.25em 0 .1em;color:#f3ead6;
letter-spacing:.04em;text-transform:uppercase;text-shadow:3px 3px 0 #7a1f16}
.tagline{font-size:clamp(1rem,3.5vw,1.2rem);color:#d8cdb2;margin:.2em 0;font-style:italic}
.string{height:3px;margin:20px auto 4px;max-width:640px;border-radius:99px;
background:linear-gradient(90deg,transparent,#c0392b 12%,#e74c3c 50%,#c0392b 88%,transparent);
box-shadow:0 2px 6px rgba(192,57,43,.6);transform:rotate(-.6deg)}
.pills{display:flex;gap:8px;justify-content:center;flex-wrap:wrap;margin:14px 0}
.pill{font-family:"Courier New",monospace;background:#241b12;border:1px dashed #8a6d3b;border-radius:4px;
padding:5px 12px;font-size:.82rem;color:#e6d7ae;transform:rotate(-1deg)}
.pill:nth-child(even){transform:rotate(1.2deg)}
.sub{color:#cfc4a8;line-height:1.65;text-align:center;max-width:680px;margin:8px auto}
.sub b{color:#f3ead6}
.boardtitle{font-family:"Courier New",monospace;letter-spacing:.3em;text-align:center;color:#d8b25c;
margin:26px 0 4px;font-size:.95rem}
.meta{text-align:center;font-family:"Courier New",monospace;font-size:.85rem;color:#a99a7a}
@keyframes fade{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
@keyframes bob{0%,100%{transform:translateY(0) rotate(-2deg)}50%{transform:translateY(-8px) rotate(2deg)}}
.bar{display:flex;gap:8px;flex-wrap:wrap;margin:16px 0;justify-content:center}
button{font-family:"Courier New",monospace;background:#241b12;color:#e9e2d0;border:1px solid #8a6d3b;
border-radius:4px;padding:9px 16px;cursor:pointer;font-size:.92rem;letter-spacing:.05em}
button.on{background:#7a1f16;border-color:#c0392b;color:#fff}
.card{position:relative;animation:fade .6s ease both;transition:transform .18s ease;margin:20px 0;padding:22px 18px 16px;
background:linear-gradient(165deg,#2b2115,#1d160e 70%);border:1px solid #5a4630;border-radius:4px;
box-shadow:0 14px 30px rgba(0,0,0,.5)}
.card:nth-child(odd){transform:rotate(-.5deg)}.card:nth-child(even){transform:rotate(.5deg)}
.card:hover{transform:rotate(0) translateY(-3px);border-color:#a5814d}
.card:before{content:"";position:absolute;top:-14px;left:6%;right:6%;height:3px;border-radius:99px;
background:linear-gradient(90deg,transparent,#c0392b,transparent);opacity:.75}
.pin{position:absolute;top:-10px;left:26px;width:20px;height:20px;border-radius:50%;z-index:2;
background:radial-gradient(circle at 35% 30%,#ffe9a8,#b8860b 65%);box-shadow:0 4px 8px rgba(0,0,0,.55)}
.card.free .pin{background:radial-gradient(circle at 35% 30%,#a8ffc4,#1e8449 65%)}
.card.extreme .pin,.card.high .pin{background:radial-gradient(circle at 35% 30%,#ff8a7a,#c0392b 65%)}
.filetab{position:absolute;top:-13px;right:18px;font-family:"Courier New",monospace;font-size:.72rem;letter-spacing:.18em;
background:#d8b25c;color:#241b12;padding:3px 10px;border-radius:3px 3px 0 0;font-weight:700}
.head{display:flex;justify-content:space-between;gap:12px;align-items:start}
.head b{font-size:1.12rem;color:#f3ead6}
.stamp{white-space:nowrap;font-family:"Courier New",monospace;font-weight:700;letter-spacing:.12em;
border:3px double currentColor;border-radius:6px;padding:4px 10px;transform:rotate(6deg);
font-size:.85rem;background:rgba(0,0,0,.25)}
.stamp.free{color:#58d68d}.stamp.extreme{color:#ff6b5e}.stamp.high{color:#f39c5a}.stamp.risky{color:#f4d03f}
small{color:#a99a7a;font-family:"Courier New",monospace}
p{margin:.55em 0;color:#ddd2b8;line-height:1.55}
a{color:#f0c75e;font-family:"Courier New",monospace}
.metrics{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0}
.evtag{background:#120d08;border:1px dashed #8a6d3b;border-radius:4px;padding:6px 10px;
font-size:.85rem;color:#bfae8c;font-family:"Courier New",monospace;transform:rotate(-1deg)}
.evtag:nth-child(even){transform:rotate(1deg)}
.evtag b{color:#fff}
.flag{color:#ffb3ab;font-size:.92rem;margin:5px 0;font-style:italic}
.hist{background:repeating-linear-gradient(0deg,#1d160e 0 30px,#241b12 30px 31px);
border:1px dashed #8a6d3b;border-radius:4px;padding:16px 18px;margin:24px 0;transform:rotate(-.4deg)}
.hist li{margin:5px 0;color:#ddd2b8}
footer{color:#8f8165;font-size:.88rem;margin-top:26px;line-height:1.65;text-align:center}
.confidential{font-family:"Courier New",monospace;letter-spacing:.4em;color:#c0392b;text-align:center;
border:2px solid #c0392b;display:inline-block;padding:4px 14px;transform:rotate(-2deg);margin-top:10px}

/* === detective max === */
#spot{position:fixed;inset:0;pointer-events:none;z-index:5;mix-blend-mode:screen;
background:radial-gradient(340px circle at var(--x,50%) var(--y,18%),rgba(255,214,140,.16),transparent 65%)}
.lamp{width:120px;height:60px;margin:0 auto -6px;position:relative;transform-origin:50% -40px;animation:sway 5s ease-in-out infinite}
.lamp:before{content:"";position:absolute;left:50%;top:-46px;width:2px;height:48px;background:#5a4630}
.lamp:after{content:"";position:absolute;left:50%;top:0;width:74px;height:38px;margin-left:-37px;
background:linear-gradient(#3a2c1a,#171008);clip-path:polygon(32% 0,68% 0,100% 100%,0 100%);
box-shadow:0 26px 44px rgba(255,196,86,.35)}
.lamp i{position:absolute;left:50%;top:34px;width:26px;height:26px;margin-left:-13px;border-radius:50%;
background:radial-gradient(circle,#fff3c4,#f5b93f 70%);box-shadow:0 0 44px 22px rgba(245,185,63,.35);animation:flicker 4s infinite}
@keyframes sway{0%,100%{transform:rotate(2.4deg)}50%{transform:rotate(-2.4deg)}}
@keyframes flicker{0%,100%{opacity:1}92%{opacity:1}93%{opacity:.55}94%{opacity:1}96%{opacity:.7}97%{opacity:1}}
.casehead{animation:flicker 7s infinite}
.string{animation:stringpulse 2.6s ease-in-out infinite}
@keyframes stringpulse{0%,100%{box-shadow:0 2px 6px rgba(192,57,43,.45)}50%{box-shadow:0 2px 16px rgba(231,76,60,.95)}}
.polaroid{transition:transform .25s ease;will-change:transform}
.polaroid .tape{position:absolute;top:-12px;right:-24px;width:86px;height:26px;transform:rotate(38deg);
background:rgba(240,220,160,.55);border-left:1px dashed rgba(0,0,0,.15);border-right:1px dashed rgba(0,0,0,.15);z-index:3}
.coffee{position:absolute;width:120px;height:120px;border-radius:50%;pointer-events:none;opacity:.5;
border:9px solid rgba(101,67,33,.35);filter:blur(1px)}
.card{overflow:hidden}
.card:after{content:"";position:absolute;top:10px;right:-30px;width:96px;height:24px;transform:rotate(42deg);
background:rgba(240,220,160,.4)}
.card.extreme{background:linear-gradient(165deg,#33150f,#1d0f0a 70%),repeating-linear-gradient(45deg,transparent 0 18px,rgba(192,57,43,.06) 18px 36px)}
.card.extreme .head b:before{content:"★ WANTED ★ ";color:#ff6b5e;font-family:"Courier New",monospace;font-size:.8rem;letter-spacing:.15em}
.card.free{background:linear-gradient(165deg,#16281a,#101a12 70%)}
.stamp{animation:slam .45s cubic-bezier(.2,2.2,.4,1) both;animation-delay:inherit}
@keyframes slam{0%{transform:rotate(18deg) scale(2.4);opacity:0}60%{opacity:1}100%{transform:rotate(6deg) scale(1);opacity:1}}
.pin{animation:pinglow 2.8s ease-in-out infinite}
@keyframes pinglow{0%,100%{box-shadow:0 4px 8px rgba(0,0,0,.55)}50%{box-shadow:0 4px 14px rgba(245,185,63,.75)}}
.evtag{transition:transform .15s ease}.evtag:hover{transform:rotate(0) scale(1.07)}
.redacted{background:#0a0a0a;color:transparent;border-radius:2px;padding:0 .4em;user-select:none}
.barcode{width:180px;height:44px;margin:14px auto 4px;background:repeating-linear-gradient(90deg,#e9e2d0 0 2px,transparent 2px 5px,#e9e2d0 5px 9px,transparent 9px 12px,#e9e2d0 12px 13px,transparent 13px 17px)}
.barcode small{display:block;text-align:center;letter-spacing:.5em;margin-top:48px}
#scanlay{position:fixed;inset:0;background:rgba(10,7,4,.88);z-index:20;display:none;place-items:center;text-align:center}
#scanlay.on{display:grid}
#scanlay .mag{font-size:4rem;animation:search 1s ease-in-out infinite;display:inline-block}
@keyframes search{0%,100%{transform:translate(-26px,0) rotate(-14deg)}50%{transform:translate(26px,-12px) rotate(14deg)}}
#scanlay p{font-family:"Courier New",monospace;letter-spacing:.3em;color:#f0c75e}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
</style></head><body><div class=wrap>
<div id=spot></div><div id=scanlay><div><span class=mag>🔎</span><p>INVESTIGATING…</p></div></div><div class=hero><div class=lamp><i></i></div>
<div class=casehead>Case #001 · The Airdrop Files · Confidential</div>
<div class=polaroid id=polaroid><span class=tape></span><img class=mascot src=/mascot.webp alt="Detective Conan holding a magnifying glass" width=512 height=512></div>
<h1>Conan Airdrop Hunter</h1>
<p class=tagline>“Free quests first. Meme rugs flagged. Zero deposits, ever.”</p>
<div class=string></div>
<div class=pills><span class=pill>🎄 Fly.io Hack-mas</span><span class=pill>🧚 Runs on a Sprite</span>
<span class=pill>🔌 GitHub connector</span><span class=pill>🔍 No token on the box</span></div></div>
<p class=sub>A personal detective agent living on a <b>Fly.io Sprite</b>. It pins free
quest/airdrop leads to the evidence board, <b>risk-scores trending meme tokens</b> with live
Dexscreener pair data, tracks new clues between hunts, and files its log through the Sprites
<b>GitHub connector</b> — the token <span class=redacted>never enters</span> the Sprite.</p>
<div class=boardtitle>📌 EVIDENCE BOARD 📌</div>
<p class=meta>🕐 Scanned: {when} · 💾 Log filed via: {stored} · 🎯 {count} leads</p>
<div class=bar>
<button class=on onclick="filt('all',this)">All case files</button>
<button onclick="filt('free',this)">🟢 SAFE — free quests</button>
<button onclick="filt('meme',this)">🔴 SUSPECTS — risky memes</button>
<button onclick="document.getElementById('scanlay').classList.add('on');setTimeout(()=>location.reload(),750)">🔎 Re-investigate</button>
</div>
{cards}
{history}
<footer>Detective's rules: free leads first, never deposit, never connect a main wallet.
Meme scores are a danger meter, not a buy signal — thin liquidity and brand-new pairs are
how hunters get rugged. Nothing here is financial advice.<br>
API: <a href=/api/hunt>/api/hunt</a> · <a href=/api/connector>/api/connector</a><br>
<span class=confidential>CONFIDENTIAL</span><div class=barcode><small>CASE-001-HACKMAS</small></div></footer>
<script>
function filt(k,btn){{document.querySelectorAll('.bar button').forEach(b=>b.classList.remove('on'));btn.classList.add('on');
document.querySelectorAll('.card').forEach(c=>{{const kind=c.dataset.kind;
c.style.display=(k==='all'||(k==='free'&&kind==='free')||(k==='meme'&&kind!=='free'))?'':'none'}})}}

const spot=document.getElementById('spot'),pol=document.getElementById('polaroid');
addEventListener('pointermove',e=>{spot.style.setProperty('--x',e.clientX+'px');spot.style.setProperty('--y',e.clientY+'px');
const r=pol.getBoundingClientRect(),dx=(e.clientX-r.left-r.width/2)/r.width,dy=(e.clientY-r.top-r.height/2)/r.height;
pol.style.transform='rotate(-3deg) perspective(600px) rotateY('+(dx*10)+'deg) rotateX('+(-dy*10)+'deg)'});
const tag=document.querySelector('.tagline'),full=tag.textContent;tag.textContent='';let ti=0;
const tw=setInterval(()=>{tag.textContent=full.slice(0,++ti);if(ti>=full.length)clearInterval(tw)},34);
</script></div></body></html>
"""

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
            items = "".join(f"<li>{html.escape(c)}</li>" for c in changes) or "<li>No new clues since last hunt.</li>"
            scans = "".join(f"<li>{html.escape(h['scanned_at'])} — {len(h['leads'])} leads</li>" for h in history[-5:])
            hist_html = (f'<div class=hist><b>🗒️ Investigation log</b> (saved in GitHub via connector)'
                         f'<p><small>New clues since last hunt:</small></p><ul>{items}</ul>'
                         f'<p><small>Case log:</small></p><ul>{scans}</ul></div>')
        page = (PAGE.replace("{when}", report["scanned_at"])
                    .replace("{stored}", html.escape(str(saved.get("stored"))))
                    .replace("{count}", str(len(report["leads"])))
                    .replace("{cards}", "".join(card(l, i) for i, l in enumerate(report["leads"])))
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
