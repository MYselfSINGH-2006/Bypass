"""
MYself_SINGH Telegram customer bot.
Polling-based bot with force-join, referral points, API keys and admin commands.
"""
import os, time, sqlite3, secrets, html, requests, threading
try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass
from urllib.parse import quote

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
DB_PATH = os.getenv("BOT_DATABASE", "resolver_bot.db")
API_BASE = os.getenv("PUBLIC_API_URL", "http://127.0.0.1:5000").rstrip("/")
CONTACT = os.getenv("CONTACT_USERNAME", "").lstrip("@")
ADMIN_IDS = {int(x) for x in os.getenv("TELEGRAM_ADMIN_IDS", "").split(",") if x.strip().isdigit()}
DAILY_LIMIT = int(os.getenv("DEFAULT_DAILY_LIMIT", "300"))
PLANS = [(5,7,"7 days"),(10,15,"15 days"),(20,30,"30 days")]
FOOTER = "\n\n<b>MYself_SINGH</b> · LINK RESOLVER"

def conn():
    c=sqlite3.connect(DB_PATH,timeout=20); c.row_factory=sqlite3.Row; return c

def init():
    with conn() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT, username TEXT, ref_by INTEGER, refs INTEGER DEFAULT 0, points INTEGER DEFAULT 0, counted INTEGER DEFAULT 0, joined INTEGER);
        CREATE TABLE IF NOT EXISTS keys(key TEXT PRIMARY KEY,user_id INTEGER,created INTEGER,expires INTEGER,daily_limit INTEGER,revoked INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS channels(chat_id TEXT PRIMARY KEY,title TEXT,join_url TEXT);
        CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY,v TEXT);
        """)

def tg(method, **data):
    if not TOKEN: raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured")
    r=requests.post(f"https://api.telegram.org/bot{TOKEN}/{method}",json=data,timeout=25)
    payload=r.json()
    if not payload.get("ok"): raise RuntimeError(payload.get("description","Telegram API error"))
    return payload["result"]

def send(chat_id,text,keyboard=None):
    args={"chat_id":chat_id,"text":text,"parse_mode":"HTML","disable_web_page_preview":True}
    if keyboard: args["reply_markup"]={"inline_keyboard":keyboard}
    return tg("sendMessage",**args)

def edit(chat_id,message_id,text,keyboard=None):
    args={"chat_id":chat_id,"message_id":message_id,"text":text,"parse_mode":"HTML","disable_web_page_preview":True}
    if keyboard: args["reply_markup"]={"inline_keyboard":keyboard}
    return tg("editMessageText",**args)

def btn(text, callback=None, url=None):
    x={"text":text}
    if url: x["url"]=url
    else: x["callback_data"]=callback or "menu"
    return x

def user(uid):
    with conn() as c: return c.execute("SELECT * FROM users WHERE id=?",(uid,)).fetchone()

def upsert(u,ref=None):
    uid=u["id"]
    with conn() as c:
        old=c.execute("SELECT id FROM users WHERE id=?",(uid,)).fetchone()
        if not old:
            valid_ref=ref if ref and ref!=uid and c.execute("SELECT id FROM users WHERE id=?",(ref,)).fetchone() else None
            c.execute("INSERT INTO users(id,name,username,ref_by,joined) VALUES(?,?,?,?,?)",
                      (uid,u.get("first_name",""),u.get("username",""),valid_ref,int(time.time())))
        else:
            c.execute("UPDATE users SET name=?,username=? WHERE id=?",(u.get("first_name",""),u.get("username",""),uid))

def active_key(uid):
    with conn() as c: return c.execute("SELECT * FROM keys WHERE user_id=? AND revoked=0 AND expires>? ORDER BY expires DESC LIMIT 1",(uid,int(time.time()))).fetchone()

def issue_key(uid,days,limit=DAILY_LIMIT):
    key="MSR-"+secrets.token_hex(16).upper(); now=int(time.time())
    with conn() as c:
        c.execute("INSERT INTO keys VALUES(?,?,?,?,?,0)",(key,uid,now,now+days*86400,limit))
    # Mirror the key into the API database when both processes share storage.
    api_db=os.getenv("DATABASE_PATH","resolver.db")
    with sqlite3.connect(api_db) as c:
        c.execute("CREATE TABLE IF NOT EXISTS api_keys(key TEXT PRIMARY KEY,owner TEXT NOT NULL,created_at INTEGER NOT NULL,expires_at INTEGER,daily_limit INTEGER NOT NULL,revoked INTEGER DEFAULT 0)")
        c.execute("INSERT OR REPLACE INTO api_keys VALUES(?,?,?,?,?,0)",(key,str(uid),now,now+days*86400,limit))
    return key

def channels():
    with conn() as c: return c.execute("SELECT * FROM channels").fetchall()

def missing(uid):
    absent=[]
    for ch in channels():
        try:
            m=tg("getChatMember",chat_id=ch["chat_id"],user_id=uid)
            if m["status"] not in ("creator","administrator","member") and not (m["status"]=="restricted" and m.get("is_member")):
                absent.append(ch)
        except Exception:
            # A misconfigured channel should be fixed by the admin, not silently bypassed.
            absent.append(ch)
    return absent

def force_join_prompt(chat_id,uid):
    miss=missing(uid)
    if not miss: return False
    rows=[[btn("📢 Join "+(x["title"] or "channel"),url=x["join_url"])] for x in miss if x["join_url"]]
    rows.append([btn("✅ I have joined — verify","verify")])
    send(chat_id,"<b>🔒 JOIN REQUIRED</b>\nJoin the required channel(s), then verify."+FOOTER,rows)
    return True

def count_ref(uid):
    u=user(uid)
    if not u or not u["ref_by"] or u["counted"]: return
    if missing(uid): return
    with conn() as c:
        cur=c.execute("UPDATE users SET counted=1 WHERE id=? AND counted=0",(uid,))
        if cur.rowcount: c.execute("UPDATE users SET refs=refs+1,points=points+1 WHERE id=?",(u["ref_by"],))

def menu(uid,chat_id):
    rows=[[btn("🔗 Resolve link","howto"),btn("🎁 Refer & earn","refer")],
          [btn("🔑 My API key","key"),btn("📘 API guide","docs")]]
    if CONTACT: rows.append([btn("💎 Contact / Premium",url="https://t.me/"+CONTACT)])
    if uid in ADMIN_IDS: rows.append([btn("🛡 Admin","admin")])
    send(chat_id,"<b>MYself_SINGH LINK RESOLVER</b>\nSend a supported short URL to resolve it, or use the API key features below."+FOOTER,rows)

def handle_message(msg):
    uid=msg["from"]["id"]; chat=msg["chat"]["id"]; text=(msg.get("text") or "").strip()
    if text.startswith("/start"):
        arg=text.partition(" ")[2]
        ref=int(arg[4:]) if arg.startswith("ref_") and arg[4:].isdigit() else None
        upsert(msg["from"],ref)
        if force_join_prompt(chat,uid): return
        count_ref(uid); menu(uid,chat); return
    upsert(msg["from"])
    if force_join_prompt(chat,uid): return
    if text.startswith("/admin") and uid in ADMIN_IDS:
        send(chat,"<b>ADMIN COMMANDS</b>\n/addchannel CHAT_ID | TITLE | JOIN_URL\n/keys\n/stats"+FOOTER); return
    if text.startswith("/addchannel") and uid in ADMIN_IDS:
        parts=text.split("|",2)
        if len(parts)==3:
            chat_id,title,url=parts[0].replace("/addchannel","").strip(),parts[1].strip(),parts[2].strip()
            with conn() as c: c.execute("INSERT OR REPLACE INTO channels VALUES(?,?,?)",(chat_id,title,url))
            send(chat,"Channel saved."+FOOTER)
        else: send(chat,"Usage: /addchannel CHAT_ID | TITLE | JOIN_URL")
        return
    if text.startswith("/stats") and uid in ADMIN_IDS:
        with conn() as c:
            n=c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
            k=c.execute("SELECT COUNT(*) n FROM keys WHERE revoked=0").fetchone()["n"]
        send(chat,f"Users: <b>{n}</b>\nKeys: <b>{k}</b>"+FOOTER); return
    if text.startswith("/keys") and uid in ADMIN_IDS:
        with conn() as c: rows=c.execute("SELECT key,user_id,expires FROM keys ORDER BY created DESC LIMIT 15").fetchall()
        send(chat,"\n".join(f"<code>{x['key']}</code> · {x['user_id']}" for x in rows) or "No keys yet."); return
    if text.startswith("http://") or text.startswith("https://"):
        try:
            r=requests.get(API_BASE+"/bypass",params={"link":text},timeout=40)
            d=r.json()
            if d.get("status"): send(chat,"<b>✅ RESOLVED</b>\n<code>"+html.escape(d["url"])+"</code>"+FOOTER,
                                     [[btn("Open result",url=d["url"])],[btn("Main menu","menu")]])
            else: send(chat,"<b>⚠️ Could not resolve</b>\n"+html.escape(d.get("error","Unknown error"))+FOOTER)
        except Exception as e: send(chat,"Service error: "+html.escape(str(e)[:250]))
    else:
        send(chat,"Send a valid http/https short link, or use /start."+FOOTER)

def handle_callback(q):
    uid=q["from"]["id"]; chat=q["message"]["chat"]["id"]; mid=q["message"]["message_id"]; data=q.get("data","")
    if data=="verify":
        if force_join_prompt(chat,uid): return
        count_ref(uid); edit(chat,mid,"<b>✅ Membership verified.</b>"+FOOTER,[[btn("Open menu","menu")]]); menu(uid,chat)
    elif data=="menu": menu(uid,chat)
    elif data=="howto": send(chat,"<b>HOW TO USE</b>\n1. Copy a supported short link\n2. Send it here\n3. Receive the resolved URL."+FOOTER)
    elif data=="refer":
        u=user(uid); me=tg("getMe"); link=f"https://t.me/{me['username']}?start=ref_{uid}"
        send(chat,f"<b>REFER & EARN</b>\nYour invite link:\n<code>{link}</code>\nTotal referrals: <b>{u['refs']}</b>\nPoints: <b>{u['points']}</b>\n\n5 refs = 7 days · 10 = 15 days · 20 = 30 days"+FOOTER)
        for cost,days,label in PLANS:
            if u["points"]>=cost:
                send(chat,f"Claim {label}?",[[btn(f"Claim {label}","claim_"+str(days))]])
    elif data.startswith("claim_"):
        days=int(data.split("_",1)[1]); cost=next((x[0] for x in PLANS if x[1]==days),999)
        with conn() as c:
            cur=c.execute("UPDATE users SET points=points-? WHERE id=? AND points>=?",(cost,uid,cost))
        if cur.rowcount:
            key=issue_key(uid,days)
            with conn() as c: c.execute("INSERT INTO keys VALUES(?,?,?,?,?,0)",(key,uid,int(time.time()),int(time.time())+days*86400,DAILY_LIMIT))
            send(chat,f"<b>🎉 YOUR API KEY</b>\n<code>{key}</code>\nValid for {days} days."+FOOTER)
        else: send(chat,"Not enough referral points.")
    elif data=="key":
        k=active_key(uid)
        send(chat,(f"<b>YOUR API KEY</b>\n<code>{k['key']}</code>" if k else "No active key. Refer friends to earn one.")+FOOTER)
    elif data=="docs":
        send(chat,f"<b>API GUIDE</b>\nGET {API_BASE}/bypass?link=YOUR_URL\nHeader: X-API-Key: YOUR_KEY"+FOOTER)
    elif data=="admin" and uid in ADMIN_IDS:
        send(chat,"Admin commands: /addchannel, /keys, /stats"+FOOTER)

def run():
    init()
    if not TOKEN:
        print("TELEGRAM_BOT_TOKEN missing; bot not started."); return
    offset=None
    print("MYself_SINGH Link Resolver bot starting…")
    while True:
        try:
            updates=tg("getUpdates",offset=offset,timeout=25,allowed_updates=["message","callback_query"])
            for upd in updates:
                offset=upd["update_id"]+1
                try:
                    if "message" in upd: handle_message(upd["message"])
                    elif "callback_query" in upd:
                        handle_callback(upd["callback_query"])
                        try: tg("answerCallbackQuery",callback_query_id=upd["callback_query"]["id"])
                        except Exception: pass
                except Exception as e:
                    print("Update error:",e)
        except Exception as e:
            print("Polling error:",e); time.sleep(3)

if __name__=="__main__": run()
