"""
MYself_SINGH LINK RESOLVER
Independent, configurable short-link resolution platform.
Credentials are loaded from environment variables/.env; never hardcode sessions.
"""
from __future__ import annotations

import os, re, json, time, uuid, hmac, hashlib, secrets, threading, logging
from datetime import datetime, timezone
from urllib.parse import urlsplit
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import wraps

import requests
from flask import Flask, request, jsonify, render_template_string, session, redirect

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

APP_NAME = "MYself_SINGH LINK RESOLVER"
BRAND = "**MYself_SINGH**"
PORT = int(os.getenv("PORT", "5000"))
SECRET_KEY = os.getenv("SECRET_KEY") or secrets.token_hex(32)
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
ADMIN_API_TOKEN = os.getenv("ADMIN_API_TOKEN", "")
EFFECTIVE_ADMIN_TOKEN = ADMIN_API_TOKEN or secrets.token_urlsafe(40)
API_KEY_REQUIRED = os.getenv("API_KEY_REQUIRED", "false").lower() in ("1", "true", "yes")
DEFAULT_DAILY_LIMIT = int(os.getenv("DEFAULT_DAILY_LIMIT", "300"))
REQUEST_TIMEOUT = max(3, int(os.getenv("REQUEST_TIMEOUT", "25")))
MAX_WORKERS = max(2, int(os.getenv("MAX_WORKERS", "8")))
DATABASE_PATH = os.getenv("DATABASE_PATH", "resolver.db")
EXTERNAL_RESOLVER_URL = os.getenv("EXTERNAL_RESOLVER_URL", "").strip()
EXTERNAL_RESOLVER_PARAM = os.getenv("EXTERNAL_RESOLVER_PARAM", "url")
try:
    RESOLVER_PROVIDERS = json.loads(os.getenv("RESOLVER_PROVIDERS", "[]"))
    if not isinstance(RESOLVER_PROVIDERS, list):
        RESOLVER_PROVIDERS = []
except Exception:
    RESOLVER_PROVIDERS = []
if not RESOLVER_PROVIDERS and EXTERNAL_RESOLVER_URL:
    RESOLVER_PROVIDERS = [{"name": "external_api", "url": EXTERNAL_RESOLVER_URL, "param": EXTERNAL_RESOLVER_PARAM}]
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_ADMIN_IDS = {int(x) for x in os.getenv("TELEGRAM_ADMIN_IDS", "").split(",") if x.strip().isdigit()}

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("myselfsingh-resolver")

app = Flask(__name__)
app.secret_key = SECRET_KEY
app.json.sort_keys = False
pool = ThreadPoolExecutor(max_workers=MAX_WORKERS)
state_lock = threading.RLock()
runtime = {
    "started_at": time.time(),
    "requests": 0,
    "success": 0,
    "failed": 0,
    "last_result": None,
    "mode": os.getenv("RESOLVER_MODE", "parallel").lower(),
    "enabled": {"providers": len(RESOLVER_PROVIDERS), "telegram": False},
    "random_state": {"provider": None, "remaining": 0, "batch": 0},
    "accounts": [],
    "services": {},
}

URL_RE = re.compile(r"https?://[^\s<>\"]+", re.I)

def db():
    import sqlite3
    con = sqlite3.connect(DATABASE_PATH, timeout=20)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS api_keys(
          key TEXT PRIMARY KEY, owner TEXT NOT NULL, created_at INTEGER NOT NULL,
          expires_at INTEGER, daily_limit INTEGER NOT NULL, revoked INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS usage(
          api_key TEXT NOT NULL, day TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0,
          PRIMARY KEY(api_key, day));
        CREATE TABLE IF NOT EXISTS events(
          id INTEGER PRIMARY KEY AUTOINCREMENT, created_at INTEGER NOT NULL,
          input_url TEXT NOT NULL, status TEXT NOT NULL, source TEXT, duration_ms INTEGER);
        """)

def valid_http_url(value: str) -> bool:
    try:
        p = urlsplit(value)
        return p.scheme in ("http", "https") and bool(p.hostname) and len(value) <= 4096
    except Exception:
        return False

def extract_url(payload):
    if isinstance(payload, str):
        m = URL_RE.search(payload)
        return m.group(0).rstrip(".,;!?)") if m else None
    if isinstance(payload, dict):
        for key in ("url", "bypassed", "result", "link", "direct_url"):
            value = payload.get(key)
            if isinstance(value, list):
                for item in value:
                    got = extract_url(item)
                    if got:
                        return got
            elif isinstance(value, str) and valid_http_url(value):
                return value
        for value in payload.values():
            if isinstance(value, (dict, list)):
                got = extract_url(value)
                if got:
                    return got
    if isinstance(payload, list):
        for item in payload:
            got = extract_url(item)
            if got:
                return got
    return None

def log_event(input_url, status, source, duration):
    with db() as con:
        con.execute("INSERT INTO events(created_at,input_url,status,source,duration_ms) VALUES(?,?,?,?,?)",
                    (int(time.time()), input_url, status, source, duration))

def check_api_key():
    if not API_KEY_REQUIRED:
        return True, None
    key = request.headers.get("X-API-Key") or request.args.get("key")
    if not key and request.is_json:
        key = (request.get_json(silent=True) or {}).get("key")
    if not key:
        return False, (jsonify({"status": False, "error": "API key required"}), 401)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with db() as con:
        row = con.execute("SELECT * FROM api_keys WHERE key=?", (key,)).fetchone()
        if not row or row["revoked"]:
            return False, (jsonify({"status": False, "error": "Invalid or revoked API key"}), 401)
        if row["expires_at"] and row["expires_at"] < int(time.time()):
            return False, (jsonify({"status": False, "error": "API key expired"}), 403)
        con.execute("INSERT OR IGNORE INTO usage(api_key,day,count) VALUES(?,?,0)", (key,today))
        cur = con.execute("UPDATE usage SET count=count+1 WHERE api_key=? AND day=? AND count<?",
                          (key,today,row["daily_limit"]))
        if cur.rowcount != 1:
            return False, (jsonify({"status": False, "error": "Daily API limit reached"}), 429)
    return True, None

def external_api_resolve(link, provider=None):
    provider = provider or {"name": "external_api", "url": EXTERNAL_RESOLVER_URL, "param": EXTERNAL_RESOLVER_PARAM}
    endpoint = str(provider.get("url", "")).strip()
    if not endpoint:
        raise RuntimeError("Resolver provider URL is not configured")
    params = {str(provider.get("param") or "url"): link}
    response = requests.get(endpoint, params=params,
                            headers={"Accept":"application/json", "User-Agent":"MYself-SINGH-LinkResolver/1.0"},
                            timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError:
        payload = response.text
    found = extract_url(payload)
    if not found:
        raise RuntimeError("Resolver response did not contain a valid URL")
    return {"url": found, "source": str(provider.get("name") or "external_api"), "raw": payload if isinstance(payload, dict) else None}

def resolve(link, mode=None):
    if not valid_http_url(link):
        return {"status": False, "error": "Please provide a valid http/https URL"}
    started = time.perf_counter()
    mode = (mode or runtime["mode"]).lower()
    providers = [p for p in RESOLVER_PROVIDERS if isinstance(p, dict) and p.get("url")]
    if not providers:
        elapsed = int((time.perf_counter()-started)*1000)
        with state_lock:
            runtime["failed"] += 1
            runtime["requests"] += 1
        log_event(link, "failed", None, elapsed)
        return {"status": False, "error": "No resolver is configured. Add one or more authorized endpoints in RESOLVER_PROVIDERS."}

    # Random mode assigns a small batch of requests to one provider before switching.
    if mode == "random" and len(providers) > 1:
        import random
        with state_lock:
            rs = runtime["random_state"]
            if rs["provider"] is None or rs["remaining"] <= 0:
                choices = [p for p in providers if p.get("name") != rs["provider"]] or providers
                chosen = random.choice(choices)
                rs.update({"provider": chosen.get("name"), "remaining": random.randint(3,10), "batch": 0})
                rs["batch"] = rs["remaining"]
            rs["remaining"] -= 1
            selected = next((p for p in providers if p.get("name") == rs["provider"]), providers[0])
        providers = [selected]
        mode = "first"

    tasks = {str(p.get("name") or f"provider_{i+1}"): pool.submit(external_api_resolve, link, p)
             for i, p in enumerate(providers)}
    winner, errors = None, []
    if mode == "first":
        for name, future in tasks.items():
            try:
                winner = future.result(timeout=REQUEST_TIMEOUT)
                break
            except Exception as exc:
                errors.append(f"{name}: {str(exc)[:180]}")
    else:
        try:
            for future in as_completed(list(tasks.values()), timeout=REQUEST_TIMEOUT+2):
                name = next((n for n, f in tasks.items() if f is future), "resolver")
                try:
                    winner = future.result()
                    for other in tasks.values():
                        if other is not future:
                            other.cancel()
                    break
                except Exception as exc:
                    errors.append(f"{name}: {str(exc)[:180]}")
        except TimeoutError:
            errors.append("Resolver race timed out")
    elapsed = int((time.perf_counter()-started)*1000)
    with state_lock:
        runtime["requests"] += 1
        if winner:
            runtime["success"] += 1
            runtime["last_result"] = {"source": winner["source"], "at": int(time.time())}
        else:
            runtime["failed"] += 1
    log_event(link, "success" if winner else "failed", winner["source"] if winner else None, elapsed)
    if not winner:
        return {"status": False, "error": "All configured resolvers failed", "details": errors, "duration_ms": elapsed}
    return {"status": True, "original": link, "url": winner["url"],
            "links": {"original": link, "bypassed": winner["url"]},
            "source": winner["source"], "duration_ms": elapsed}

def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        token = request.headers.get("X-Admin-Token") or session.get("admin_token")
        expected = EFFECTIVE_ADMIN_TOKEN
        if not expected or not hmac.compare_digest(str(token or ""), expected):
            return jsonify({"error":"Unauthorized"}), 401
        return fn(*args, **kwargs)
    return wrapper

@app.get("/")
def home():
    return render_template_string(HOME_HTML)

@app.get("/health")
@app.get("/status")
def status():
    with state_lock:
        data = {"status": True, "brand": APP_NAME, "uptime_seconds": int(time.time()-runtime["started_at"]),
                "requests": runtime["requests"], "success": runtime["success"], "failed": runtime["failed"],
                "mode": runtime["mode"], "services": runtime["enabled"]}
    return jsonify(data)

@app.route("/bypass", methods=["GET","POST"])
def bypass():
    ok, err = check_api_key()
    if not ok:
        return err
    body = request.get_json(silent=True) or {}
    link = request.args.get("link") or body.get("link") or body.get("url")
    result = resolve(str(link or ""))
    return jsonify(result), (200 if result.get("status") else 422)

@app.post("/admin/login")
def admin_login():
    body = request.get_json(silent=True) or {}
    if not ADMIN_PASSWORD or not hmac.compare_digest(str(body.get("password","")), ADMIN_PASSWORD):
        return jsonify({"error":"Invalid credentials"}), 401
    token = EFFECTIVE_ADMIN_TOKEN
    session["admin_token"] = token
    return jsonify({"success":True, "token":token})

@app.get("/admin")
def admin_page():
    return render_template_string(ADMIN_HTML)

@app.get("/admin/api/overview")
@admin_required
def admin_overview():
    with db() as con:
        recent = [dict(r) for r in con.execute("SELECT * FROM events ORDER BY id DESC LIMIT 15")]
    with state_lock:
        snapshot = {"requests":runtime["requests"],"success":runtime["success"],
                    "failed":runtime["failed"],"mode":runtime["mode"],
                    "providers":len(RESOLVER_PROVIDERS)}
    return jsonify({"stats":snapshot,"recent":recent})

@app.post("/admin/api/mode")
@admin_required
def admin_mode():
    mode = (request.get_json(silent=True) or {}).get("mode","")
    if mode not in ("parallel","first","random"):
        return jsonify({"error":"Mode must be parallel, first or random"}),400
    with state_lock:
        runtime["mode"] = mode
    return jsonify({"success":True,"mode":mode})

@app.get("/admin/api/keys")
@admin_required
def admin_keys():
    with db() as con:
        rows = [dict(r) for r in con.execute("SELECT key,owner,created_at,expires_at,daily_limit,revoked FROM api_keys ORDER BY created_at DESC LIMIT 200")]
    return jsonify(rows)

@app.post("/admin/api/keys")
@admin_required
def admin_create_key():
    body = request.get_json(silent=True) or {}
    owner = str(body.get("owner","")).strip()[:80]
    if not owner:
        return jsonify({"error":"Owner is required"}),400
    days = max(1,min(3650,int(body.get("days",30))))
    limit = max(1,min(100000,int(body.get("daily_limit",DEFAULT_DAILY_LIMIT))))
    key = "MSR-" + secrets.token_hex(16).upper()
    now = int(time.time())
    with db() as con:
        con.execute("INSERT INTO api_keys(key,owner,created_at,expires_at,daily_limit) VALUES(?,?,?,?,?)",
                    (key,owner,now,now+days*86400,limit))
    return jsonify({"success":True,"key":key,"expires_at":now+days*86400})

@app.post("/admin/api/keys/<key>/revoke")
@admin_required
def admin_revoke_key(key):
    with db() as con:
        cur = con.execute("UPDATE api_keys SET revoked=1 WHERE key=?",(key,))
    return jsonify({"success":cur.rowcount==1})

HOME_HTML = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>MYself_SINGH // Link Resolver</title><style>
:root{--bg:#050806;--panel:#0c1410;--line:#1c3827;--green:#00ff65;--muted:#91a79a;--white:#eaffef}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 15% 0%,#0b2918 0,transparent 45%),var(--bg);color:var(--white);font:15px Inter,system-ui;padding:24px}
.wrap{max-width:920px;margin:auto}.brand{color:var(--green);font-weight:900;letter-spacing:2px;font-size:13px}.hero{padding:42px 0 26px}h1{font-size:clamp(30px,7vw,58px);line-height:1.03;margin:14px 0}.sub{color:var(--muted);max-width:600px;line-height:1.7}.panel{background:linear-gradient(145deg,#102018,#09110c);border:1px solid var(--line);border-radius:20px;padding:22px;box-shadow:0 20px 70px #0008}.row{display:flex;gap:10px;flex-wrap:wrap}input{flex:1;min-width:180px;background:#050b07;border:1px solid #28543a;color:white;border-radius:12px;padding:15px;font-size:15px}button{border:0;border-radius:12px;padding:14px 20px;background:var(--green);color:#001b0a;font-weight:900;cursor:pointer}.result{margin-top:16px;white-space:pre-wrap;overflow-wrap:anywhere;color:#b9ffd0}.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:18px 0}.stat{padding:16px;background:#0a120d;border:1px solid var(--line);border-radius:14px}.stat b{display:block;color:var(--green);font-size:24px}.foot{margin-top:28px;color:#6f8c79;font-size:12px}@media(max-width:560px){body{padding:16px}.stats{grid-template-columns:1fr}}
</style></head><body><div class="wrap"><div class="brand"><strong style="color:#00ff65">MYself_SINGH</strong> <span style="color:#7b9684">// SYSTEMS</span></div>
<section class="hero"><div class="brand">LINK INTELLIGENCE PLATFORM · v1.0</div><h1>Resolve links.<br><span style="color:var(--green)">Own the flow.</span></h1><p class="sub">A configurable link-resolution API with a live service overview and secure admin controls.</p></section>
<div class="panel"><h3>System status</h3><div class="stats"><div class="stat">API status<b id="api">Checking</b></div><div class="stat">Requests<b id="req">—</b></div><div class="stat">Success<b id="ok">—</b></div></div>
<form id="resolve"><div class="row"><input id="link" type="url" placeholder="https://example.com/short-link" required><button>RESOLVE</button></div></form><div class="result" id="result"></div></div>
<div class="foot">Built by <b style="color:#00ff65">MYself_SINGH</b> · Configure a resolver provider before processing links.</div></div>
<script>
async function refresh(){try{let d=await(await fetch('/status')).json();api.textContent='ONLINE';req.textContent=d.requests;ok.textContent=d.success}catch(e){api.textContent='OFFLINE'}}
document.getElementById('resolve').onsubmit=async e=>{e.preventDefault();result.textContent='Resolving…';try{let r=await fetch('/bypass?link='+encodeURIComponent(link.value));let d=await r.json();result.textContent=d.status?('Resolved URL:\\n'+d.url):('Could not resolve:\\n'+(d.error||'Unknown error'))}catch(x){result.textContent='Request failed: '+x.message}refresh()};refresh();
</script></body></html>"""

ADMIN_HTML = r"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>MYself_SINGH Control</title><style>
body{margin:0;background:#050806;color:#eaffef;font:15px system-ui;padding:22px}.wrap{max-width:900px;margin:auto}.green{color:#00ff65}input,select{background:#0c1410;border:1px solid #28543a;color:white;padding:12px;border-radius:9px}button{background:#00ff65;border:0;padding:12px 16px;border-radius:9px;font-weight:800}section{background:#0c1410;border:1px solid #1c3827;border-radius:15px;padding:18px;margin:14px 0}.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}.card{background:#07100a;padding:14px;border-radius:10px}.card b{display:block;font-size:25px;color:#00ff65}pre{white-space:pre-wrap;overflow-wrap:anywhere}@media(max-width:600px){.grid{grid-template-columns:1fr}}
</style></head><body><div class="wrap"><h2 class="green"><strong>MYself_SINGH</strong> // CONTROL CENTER</h2><p>Secure resolver administration</p>
<section id="login"><h3>Admin login</h3><input id="pass" type="password" placeholder="Admin password"><button onclick="login()">UNLOCK</button><p id="msg"></p></section>
<div id="app" hidden><section><h3>System overview</h3><div class="grid"><div class="card">Requests<b id="r">0</b></div><div class="card">Success<b id="s">0</b></div><div class="card">Failed<b id="f">0</b></div></div><p>Resolver strategy: <select id="mode"><option value="parallel">Parallel race</option><option value="first">First / sequential</option><option value="random">Random batches</option></select> <button onclick="setMode()">SAVE MODE</button></p></section>
<section><h3>Create API key</h3><input id="owner" placeholder="Owner / client"><input id="days" type="number" value="30" min="1"><input id="limit" type="number" value="300" min="1"><button onclick="createKey()">CREATE KEY</button><pre id="newkey"></pre></section>
<section><h3>Recent activity</h3><pre id="events">—</pre></section></div></div>
<script>
let token='';async function call(path,method='GET',body){let r=await fetch(path,{method,headers:{'Content-Type':'application/json','X-Admin-Token':token},body:body?JSON.stringify(body):undefined});let d=await r.json();if(!r.ok)throw Error(d.error||'Request failed');return d}
async function login(){try{let r=await fetch('/admin/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:pass.value})});let d=await r.json();if(!r.ok)throw Error(d.error);token=d.token;loginBox();refresh()}catch(e){msg.textContent=e.message}}
function loginBox(){document.getElementById('login').hidden=true;document.getElementById('app').hidden=false}
async function refresh(){try{let d=await call('/admin/api/overview');r.textContent=d.stats.requests;s.textContent=d.stats.success;f.textContent=d.stats.failed;mode.value=d.stats.mode;events.textContent=JSON.stringify(d.recent,null,2)}catch(e){events.textContent=e.message}}
async function setMode(){try{await call('/admin/api/mode','POST',{mode:mode.value});refresh()}catch(e){alert(e.message)}}
async function createKey(){try{let d=await call('/admin/api/keys','POST',{owner:owner.value,days:+days.value,daily_limit:+limit.value});newkey.textContent=d.key;refresh()}catch(e){alert(e.message)}}
</script></body></html>"""

if __name__ == "__main__":
    init_db()
    if not ADMIN_PASSWORD:
        log.warning("ADMIN_PASSWORD is not set. Admin login is disabled until configured.")
    app.run(host="0.0.0.0", port=PORT, debug=False)
