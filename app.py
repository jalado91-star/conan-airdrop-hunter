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
    flags = "".join('<div class=flag><span aria-hidden=true>🔎</span> Evidence: ' + html.escape(f) + '</div>' for f in l.get("flags", []))
    return ('<article class="card ' + cls + '" data-kind="' + cls + '" style="animation-delay:' + str(round(i*0.07,2)) + 's"><span class=pin></span>'
            '<div class=cardtop><span class=filetab>Case File #' + str(i + 1).zfill(3) + '</span>'
            '<span class="stamp ' + cls + '">' + verdict + '</span></div>'
            '<h3>' + html.escape(l["name"]) + '</h3>'
            '<div class=meta-line>' + html.escape(l["kind"]) + ' · ' + html.escape(l["cost"]) + ' · ' + html.escape(l["source"]) + '</div>'
            '<div class=scorebar role=img aria-label="Safety score ' + str(l["score"]) + ' of 100">'
            '<span class=score-num>' + str(l["score"]) + '<small>/100</small></span>'
            '<span class=track><span class=fill style="width:' + str(l["score"]) + '%"></span></span>'
            '<span class=score-lab>safety score</span></div>'
            '<p>' + html.escape(l["note"]) + '</p>' + metrics + flags +
            '<a class=open href="' + html.escape(l["url"]) + '" target=_blank rel=noopener>Open case file <span aria-hidden=true>↗</span></a></article>')

PAGE = """<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<meta name=description content="A detective agent on a Fly.io Sprite: free quest leads pinned, meme-token rugs flagged with live risk scores.">
<title>Conan Airdrop Hunter — The Airdrop Files</title>
<link rel=preconnect href="https://fonts.googleapis.com"><link rel=preconnect href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Playfair+Display:ital,wght@0,600;0,800;1,500&family=Inter:wght@400;500;600&family=Special+Elite&family=JetBrains+Mono:wght@400;600&display=swap" rel=stylesheet>
<style>
:root{
 --bg:#100c08;--bg2:#17110b;--surface:#1c150e;--surface2:#221a11;
 --ink:#f3e9d2;--ink2:#cfc0a0;--muted:#a08d6b;
 --gold:#c9a45c;--gold2:#e6c987;--blue:#3b5bdb;--red:#c0392b;
 --safe:#4ade80;--warn:#f5b93f;--danger:#ff6b5e;
 --line:rgba(201,164,92,.28);--line2:rgba(201,164,92,.14);
 --radius:14px;--shadow:0 24px 48px rgba(0,0,0,.45);
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;min-height:100vh;color:var(--ink);font-family:Inter,system-ui,sans-serif;font-size:16px;line-height:1.6;
background:
 radial-gradient(1000px 520px at 85% -12%,rgba(192,57,43,.16),transparent 60%),
 radial-gradient(900px 480px at -10% 0,rgba(59,91,219,.18),transparent 55%),
 radial-gradient(700px 400px at 50% 110%,rgba(201,164,92,.10),transparent 60%),
 linear-gradient(180deg,var(--bg2),var(--bg) 320px)}
.wrap{max-width:1020px;margin-inline:auto;padding:0 20px 56px;position:relative}
#spot{position:fixed;inset:0;pointer-events:none;z-index:5;mix-blend-mode:screen;
background:radial-gradient(360px circle at var(--x,50%) var(--y,16%),rgba(255,214,140,.13),transparent 65%)}
.topbar{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;
padding:18px 2px;border-bottom:1px solid var(--line2);
font-family:"Special Elite",monospace;font-size:.78rem;letter-spacing:.28em;text-transform:uppercase;color:var(--muted)}
.topbar .conf{color:var(--danger);border:1px solid rgba(255,107,94,.5);padding:3px 10px;border-radius:3px;transform:rotate(-1.5deg)}
.hero{display:grid;grid-template-columns:1fr;gap:28px;align-items:center;padding:52px 0 36px;animation:fade .8s ease both}
@media(min-width:820px){.hero{grid-template-columns:1.25fr .75fr;padding:72px 0 48px}}
.eyebrow{font-family:"Special Elite",monospace;letter-spacing:.34em;font-size:.78rem;color:var(--gold);text-transform:uppercase}
.eyebrow:before{content:"";display:inline-block;width:34px;height:1px;background:var(--gold);vertical-align:middle;margin-right:12px}
h1{font-family:"Playfair Display",Georgia,serif;font-weight:800;font-size:clamp(2.5rem,7vw,4.3rem);line-height:1.05;margin:.18em 0 .12em;color:var(--ink)}
h1 em{font-style:italic;font-weight:500;color:var(--gold2)}
.tagline{font-family:"Playfair Display",Georgia,serif;font-style:italic;font-size:clamp(1.1rem,3.4vw,1.4rem);color:var(--ink2);margin:.2em 0 .6em;min-height:1.6em}
.sub{color:var(--ink2);max-width:34rem;margin:0 0 26px}
.sub b{color:var(--ink);font-weight:600}
.redacted{background:#000;color:transparent;border-radius:2px;padding:0 .35em;user-select:none}
.cta-row{display:flex;gap:12px;flex-wrap:wrap}
.btn{display:inline-flex;align-items:center;gap:8px;min-height:48px;padding:12px 22px;border-radius:99px;
font:600 .95rem Inter,sans-serif;cursor:pointer;text-decoration:none;transition:transform .18s ease,background .18s ease,border-color .18s ease}
.btn:focus-visible,button:focus-visible,a:focus-visible{outline:2px solid var(--gold2);outline-offset:3px}
.btn.primary{background:linear-gradient(180deg,var(--gold2),var(--gold));color:#241a0c;border:1px solid var(--gold2)}
.btn.primary:hover{transform:translateY(-2px)}
.btn.ghost{background:transparent;color:var(--ink);border:1px solid var(--line)}
.btn.ghost:hover{border-color:var(--gold);transform:translateY(-2px)}
.pills{display:flex;gap:8px;flex-wrap:wrap;margin-top:24px}
.pill{font-family:"JetBrains Mono",monospace;font-size:.76rem;color:var(--ink2);
border:1px solid var(--line2);border-radius:99px;padding:5px 12px;background:rgba(255,255,255,.02)}
.frame{justify-self:center;position:relative;background:linear-gradient(170deg,#f7efdb,#eadfc4);
padding:14px 14px 44px;border-radius:6px;transform:rotate(-2.5deg);box-shadow:var(--shadow);
transition:transform .25s ease;will-change:transform;max-width:min(320px,80vw)}
.frame:before{content:"";position:absolute;top:-11px;left:50%;width:22px;height:22px;margin-left:-11px;border-radius:50%;z-index:2;
background:radial-gradient(circle at 35% 30%,#ff8a7a,var(--red) 65%);box-shadow:0 4px 8px rgba(0,0,0,.5)}
.frame .tape{position:absolute;top:-12px;right:-22px;width:84px;height:25px;transform:rotate(38deg);z-index:3;
background:rgba(240,220,160,.55);border-left:1px dashed rgba(0,0,0,.15);border-right:1px dashed rgba(0,0,0,.15)}
.frame img{width:100%;height:auto;display:block;border-radius:3px;animation:bob 3.4s ease-in-out infinite}
.frame figcaption{position:absolute;bottom:12px;left:0;right:0;text-align:center;
font-family:"Special Elite",monospace;font-size:.82rem;letter-spacing:.22em;color:#5a4a33}
.string{height:2px;margin:6px 0 0;border-radius:99px;transform:rotate(-.4deg);
background:linear-gradient(90deg,transparent,var(--red) 14%,#e74c3c 50%,var(--red) 86%,transparent);
box-shadow:0 2px 12px rgba(192,57,43,.55);animation:stringpulse 3s ease-in-out infinite}
.stats{display:grid;grid-template-columns:repeat(2,1fr);gap:1px;background:var(--line2);
border:1px solid var(--line2);border-radius:var(--radius);overflow:hidden;margin:34px 0 8px}
@media(min-width:820px){.stats{grid-template-columns:repeat(4,1fr)}}
.stat{background:rgba(28,21,14,.72);padding:20px 18px;text-align:center}
.stat b{display:block;font-family:"JetBrains Mono",monospace;font-size:1.7rem;font-weight:600;color:var(--gold2)}
.stat span{font-size:.78rem;letter-spacing:.16em;text-transform:uppercase;color:var(--muted)}
.boardhead{display:flex;align-items:baseline;justify-content:space-between;gap:14px;flex-wrap:wrap;margin:52px 0 6px}
.boardhead h2{font-family:"Playfair Display",Georgia,serif;font-size:clamp(1.7rem,5vw,2.3rem);margin:0}
.boardhead h2 em{color:var(--gold2);font-weight:500}
.meta{font-family:"JetBrains Mono",monospace;font-size:.8rem;color:var(--muted)}
.rule{height:1px;background:linear-gradient(90deg,var(--gold),var(--line2) 55%,transparent);margin:14px 0 22px}
.bar{display:flex;gap:10px;flex-wrap:wrap;margin:0 0 26px}
.bar button{min-height:44px;padding:10px 20px;border-radius:99px;cursor:pointer;
font:600 .92rem Inter,sans-serif;background:transparent;color:var(--ink2);border:1px solid var(--line);
transition:all .18s ease}
.bar button:hover{border-color:var(--gold);color:var(--ink);transform:translateY(-1px)}
.bar button.on{background:var(--ink);color:#241a0c;border-color:var(--ink)}
.grid{display:grid;grid-template-columns:1fr;gap:22px}
@media(min-width:820px){.grid{grid-template-columns:1fr 1fr}}
.card{position:relative;animation:fade .6s ease both;padding:24px 24px 20px;border-radius:var(--radius);
background:linear-gradient(165deg,var(--surface2),var(--surface) 72%);
border:1px solid var(--line2);box-shadow:0 16px 36px rgba(0,0,0,.38);
transition:transform .2s ease,border-color .2s ease}
.card:hover{transform:translateY(-4px);border-color:var(--line)}
.card:before{content:"";position:absolute;top:-1px;left:24px;right:24px;height:2px;border-radius:99px;
background:linear-gradient(90deg,transparent,rgba(192,57,43,.8),transparent)}
.card.free{background:linear-gradient(165deg,#1a2417,#141a10 72%)}
.card.extreme{background:linear-gradient(165deg,#2a1712,#1c100c 72%)}
.pin{position:absolute;top:-9px;left:28px;width:18px;height:18px;border-radius:50%;z-index:2;
background:radial-gradient(circle at 35% 30%,#ffe9a8,#b8860b 65%);box-shadow:0 4px 8px rgba(0,0,0,.55);
animation:pinglow 3s ease-in-out infinite}
.card.free .pin{background:radial-gradient(circle at 35% 30%,#a8ffc4,#1e8449 65%)}
.card.extreme .pin,.card.high .pin{background:radial-gradient(circle at 35% 30%,#ff8a7a,var(--red) 65%)}
.cardtop{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:12px}
.filetab{font-family:"Special Elite",monospace;font-size:.74rem;letter-spacing:.22em;text-transform:uppercase;color:var(--gold)}
.stamp{font-family:"Special Elite",monospace;font-weight:700;letter-spacing:.18em;font-size:.82rem;
border:2px double currentColor;border-radius:5px;padding:3px 11px;transform:rotate(4deg);
background:rgba(0,0,0,.28);animation:slam .45s cubic-bezier(.2,2.2,.4,1) both;animation-delay:inherit;white-space:nowrap}
.stamp.free{color:var(--safe)}.stamp.extreme{color:var(--danger)}.stamp.high{color:#f39c5a}.stamp.risky{color:var(--warn)}
.card h3{font-family:"Playfair Display",Georgia,serif;font-size:1.32rem;line-height:1.25;margin:0 0 4px;color:var(--ink);overflow-wrap:anywhere}
.meta-line{font-family:"JetBrains Mono",monospace;font-size:.78rem;color:var(--muted);overflow-wrap:anywhere}
.scorebar{display:flex;align-items:center;gap:12px;margin:16px 0 4px}
.score-num{font-family:"JetBrains Mono",monospace;font-size:1.45rem;font-weight:600;color:var(--ink)}
.score-num small{font-size:.75rem;color:var(--muted)}
.track{flex:1;height:6px;border-radius:99px;background:rgba(255,255,255,.08);overflow:hidden}
.fill{display:block;height:100%;border-radius:99px;background:linear-gradient(90deg,var(--gold),var(--gold2))}
.card.free .fill{background:linear-gradient(90deg,#1e8449,var(--safe))}
.card.extreme .fill,.card.high .fill{background:linear-gradient(90deg,var(--red),var(--danger))}
.score-lab{font-size:.72rem;letter-spacing:.14em;text-transform:uppercase;color:var(--muted)}
.card p{margin:.6em 0;color:var(--ink2);overflow-wrap:anywhere}
.metrics{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0 6px}
.evtag{font-family:"JetBrains Mono",monospace;font-size:.78rem;color:var(--muted);
border:1px dashed var(--line);border-radius:8px;padding:5px 10px;transition:transform .15s ease}
.evtag:hover{transform:scale(1.05)}
.evtag b{color:var(--ink);font-weight:600}
.flag{color:#ffb3ab;font-size:.92rem;margin:6px 0;font-style:italic}
.open{display:inline-flex;align-items:center;gap:6px;margin-top:14px;min-height:44px;
color:var(--gold2);font-weight:600;text-decoration:none;border-bottom:1px solid var(--line);transition:border-color .18s ease}
.open:hover{border-color:var(--gold2)}
.hist{margin:44px 0 0;padding:26px 28px;border-radius:var(--radius);border:1px dashed var(--line);
background:repeating-linear-gradient(0deg,rgba(28,21,14,.85) 0 31px,rgba(34,26,17,.85) 31px 32px)}
.hist h2{font-family:"Playfair Display",Georgia,serif;font-size:1.5rem;margin:0 0 6px}
.hist small{font-family:"Special Elite",monospace;letter-spacing:.2em;text-transform:uppercase;color:var(--gold)}
.hist ul{margin:8px 0 16px;padding-left:20px;color:var(--ink2)}
.hist li{margin:4px 0;overflow-wrap:anywhere}
footer{margin-top:56px;padding-top:28px;border-top:1px solid var(--line2);text-align:center;color:var(--muted);font-size:.92rem}
footer a{color:var(--gold2)}
.barcode{width:180px;height:40px;margin:20px auto 2px;opacity:.85;
background:repeating-linear-gradient(90deg,var(--ink2) 0 2px,transparent 2px 5px,var(--ink2) 5px 9px,transparent 9px 12px,var(--ink2) 12px 13px,transparent 13px 17px)}
.barcode small{display:block;text-align:center;letter-spacing:.5em;margin-top:44px;font-family:"JetBrains Mono",monospace}
#scanlay{position:fixed;inset:0;background:rgba(10,7,4,.9);z-index:20;display:none;place-items:center;text-align:center}
#scanlay.on{display:grid}
#scanlay .mag{font-size:4rem;animation:search 1s ease-in-out infinite;display:inline-block}
#scanlay p{font-family:"Special Elite",monospace;letter-spacing:.34em;color:var(--gold2)}
@keyframes fade{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
@keyframes bob{0%,100%{transform:translateY(0) rotate(-1.5deg)}50%{transform:translateY(-7px) rotate(1.5deg)}}
@keyframes slam{0%{transform:rotate(16deg) scale(2.2);opacity:0}60%{opacity:1}100%{transform:rotate(4deg) scale(1);opacity:1}}
@keyframes pinglow{0%,100%{box-shadow:0 4px 8px rgba(0,0,0,.55)}50%{box-shadow:0 4px 14px rgba(245,185,63,.7)}}
@keyframes stringpulse{0%,100%{box-shadow:0 2px 8px rgba(192,57,43,.4)}50%{box-shadow:0 2px 16px rgba(231,76,60,.85)}}
@keyframes search{0%,100%{transform:translate(-26px,0) rotate(-14deg)}50%{transform:translate(26px,-12px) rotate(14deg)}}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}html{scroll-behavior:auto}}
</style></head><body><div class=wrap>
<div id=spot></div>
<div id=scanlay><div><span class=mag>🔎</span><p>INVESTIGATING…</p></div></div>
<header class=topbar><span>Case #001 · The Airdrop Files</span><span class=conf>Confidential</span></header>
<section class=hero>
<div>
<div class=eyebrow>Fly.io Hack-mas · Agent on a Sprite</div>
<h1>Conan <em>Airdrop</em> Hunter</h1>
<p class=tagline>“Free quests first. Meme rugs flagged. Zero deposits, ever.”</p>
<p class=sub>A personal detective agent living on a <b>Fly.io Sprite</b>. It pins free
quest/airdrop leads to the evidence board, <b>risk-scores trending meme tokens</b> with live
Dexscreener pair data, tracks new clues between hunts, and files its log through the Sprites
<b>GitHub connector</b> — the token <span class=redacted>never enters</span> the Sprite.</p>
<div class=cta-row>
<a class="btn primary" href="#board">📌 View the evidence board</a>
<button class="btn ghost" onclick="document.getElementById('scanlay').classList.add('on');setTimeout(()=>location.reload(),750)">🔎 Re-investigate</button>
</div>
<div class=pills><span class=pill>🎄 Hack-mas entry</span><span class=pill>🧚 Runs on a Sprite</span>
<span class=pill>🔌 GitHub connector</span><span class=pill>🔍 No token on the box</span></div>
</div>
<figure class=frame id=polaroid><span class=tape></span>
<img src=/mascot.webp alt="Detective Conan holding a magnifying glass" width=512 height=512>
<figcaption>the detective</figcaption></figure>
</section>
<div class=string></div>
<section class=stats aria-label="Hunt summary">
<div class=stat><b>{count}</b><span>leads pinned</span></div>
<div class=stat><b>{safe}</b><span>safe · free</span></div>
<div class=stat><b>{suspects}</b><span>suspects flagged</span></div>
<div class=stat><b>0</b><span>deposits, ever</span></div>
</section>
<div class=boardhead id=board><h2>The <em>evidence</em> board</h2>
<span class=meta>🕐 Scanned {when} · 💾 Log filed via {stored}</span></div>
<div class=rule></div>
<div class=bar role=group aria-label="Filter case files">
<button class=on onclick="filt('all',this)">All case files</button>
<button onclick="filt('free',this)">🟢 SAFE — free quests</button>
<button onclick="filt('meme',this)">🔴 SUSPECTS — risky memes</button>
</div>
<main class=grid>
{cards}
</main>
{history}
<footer>Detective's rules: free leads first, never deposit, never connect a main wallet.
Meme scores are a danger meter, not a buy signal — thin liquidity and brand-new pairs are
how hunters get rugged. Nothing here is financial advice.<br>
API: <a href=/api/hunt>/api/hunt</a> · <a href=/api/connector>/api/connector</a>
<div class=barcode><small>CASE-001-HACKMAS</small></div></footer>
<script>
function filt(k,btn){{document.querySelectorAll('.bar button').forEach(b=>b.classList.remove('on'));btn.classList.add('on');
document.querySelectorAll('.card').forEach(c=>{{const kind=c.dataset.kind;
c.style.display=(k==='all'||(k==='free'&&kind==='free')||(k==='meme'&&kind!=='free'))?'':'none'}})}}

const spot=document.getElementById('spot'),pol=document.getElementById('polaroid');
addEventListener('pointermove',e=>{spot.style.setProperty('--x',e.clientX+'px');spot.style.setProperty('--y',e.clientY+'px');
const r=pol.getBoundingClientRect(),dx=(e.clientX-r.left-r.width/2)/r.width,dy=(e.clientY-r.top-r.height/2)/r.height;
pol.style.transform='rotate(-2.5deg) perspective(700px) rotateY('+(dx*9)+'deg) rotateX('+(-dy*9)+'deg)'});
const tag=document.querySelector('.tagline'),full=tag.textContent;tag.textContent='';let ti=0;
const tw=setInterval(()=>{tag.textContent=full.slice(0,++ti);if(ti>=full.length)clearInterval(tw)},30);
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
            hist_html = (f'<div class=hist><h2>🗒️ Investigation log</h2><p><small>Saved in GitHub via connector</small></p>'
                         f'<p><small>New clues since last hunt:</small></p><ul>{items}</ul>'
                         f'<p><small>Case log:</small></p><ul>{scans}</ul></div>')
        page = (PAGE.replace("{when}", report["scanned_at"])
                    .replace("{stored}", html.escape(str(saved.get("stored"))))
                    .replace("{count}", str(len(report["leads"])))
                    .replace("{safe}", str(sum(1 for l in report["leads"] if l.get("risk")=="FREE")))
                    .replace("{suspects}", str(sum(1 for l in report["leads"] if l.get("risk")!="FREE")))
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
