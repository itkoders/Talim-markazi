import os,sqlite3,json,urllib.request
from typing import Optional
from fastapi import FastAPI,Header,HTTPException,Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel,Field
app=FastAPI(title="ITKODERS APP STORE")
DB=os.getenv("DATABASE_PATH","store.db");ADMIN_KEY=os.getenv("ADMIN_KEY","");BOT=os.getenv("TELEGRAM_BOT_TOKEN","");WEBAPP=os.getenv("WEBAPP_URL","");SECRET=os.getenv("TELEGRAM_WEBHOOK_SECRET","")
def connect(): 
 c=sqlite3.connect(DB);c.row_factory=sqlite3.Row;return c
with connect() as c:
 c.execute("CREATE TABLE IF NOT EXISTS apps(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT,category TEXT,description TEXT,download_url TEXT,version TEXT,icon TEXT)")
 c.execute("CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY,show_apps INTEGER DEFAULT 1,show_help INTEGER DEFAULT 1,show_news INTEGER DEFAULT 1,welcome_text TEXT)")
 c.execute("INSERT OR IGNORE INTO settings(id,welcome_text) VALUES(1,'Assalomu alaykum! ITKODERS ilovalar do‘koniga xush kelibsiz.')")
class AppItem(BaseModel):
 name:str=Field(min_length=2,max_length=80);category:str="Boshqa";description:str=Field(min_length=3,max_length=500);download_url:str;version:str="1.0.0";icon:str="📱"
class Config(BaseModel):
 show_apps:bool=True;show_help:bool=True;show_news:bool=True;welcome_text:str=""
def auth(v):
 if not ADMIN_KEY: raise HTTPException(503,"ADMIN_KEY sozlanmagan")
 if v!=ADMIN_KEY: raise HTTPException(401,"Admin kaliti noto‘g‘ri")
def send(method,data):
 if not BOT:return
 req=urllib.request.Request("https://api.telegram.org/bot"+BOT+"/"+method,data=json.dumps(data).encode(),headers={"Content-Type":"application/json"})
 try: urllib.request.urlopen(req,timeout=8).read()
 except Exception: pass
@app.get("/api/health")
def health():return {"ok":True}
def list_apps():
 with connect() as c:return [dict(x) for x in c.execute("SELECT * FROM apps ORDER BY id DESC")]
@app.get("/api/apps")
def public_apps():return list_apps()
@app.get("/api/admin/apps")
def admin_apps(x_admin_key:Optional[str]=Header(None)):auth(x_admin_key);return list_apps()
@app.post("/api/admin/apps")
def add(a:AppItem,x_admin_key:Optional[str]=Header(None)):
 auth(x_admin_key)
 if not a.download_url.startswith(("https://","http://")):raise HTTPException(400,"APK havolasi https:// bilan boshlansin")
 with connect() as c:
  cur=c.execute("INSERT INTO apps(name,category,description,download_url,version,icon) VALUES(?,?,?,?,?,?)",(a.name,a.category,a.description,a.download_url,a.version,a.icon));row=c.execute("SELECT * FROM apps WHERE id=?",(cur.lastrowid,)).fetchone()
 return dict(row)
@app.put("/api/admin/apps/{i}")
def edit(i:int,a:AppItem,x_admin_key:Optional[str]=Header(None)):
 auth(x_admin_key)
 with connect() as c:
  cur=c.execute("UPDATE apps SET name=?,category=?,description=?,download_url=?,version=?,icon=? WHERE id=?",(a.name,a.category,a.description,a.download_url,a.version,a.icon,i))
  if not cur.rowcount:raise HTTPException(404,"Ilova topilmadi")
  return dict(c.execute("SELECT * FROM apps WHERE id=?",(i,)).fetchone())
@app.delete("/api/admin/apps/{i}")
def delete(i:int,x_admin_key:Optional[str]=Header(None)):
 auth(x_admin_key)
 with connect() as c:
  if not c.execute("DELETE FROM apps WHERE id=?",(i,)).rowcount:raise HTTPException(404,"Ilova topilmadi")
 return {"ok":True}
@app.get("/api/admin/settings")
def settings(x_admin_key:Optional[str]=Header(None)):
 auth(x_admin_key)
 with connect() as c:r=dict(c.execute("SELECT * FROM settings WHERE id=1").fetchone())
 return {**r,"show_apps":bool(r["show_apps"]),"show_help":bool(r["show_help"]),"show_news":bool(r["show_news"])}
@app.put("/api/admin/settings")
def save(s:Config,x_admin_key:Optional[str]=Header(None)):
 auth(x_admin_key)
 with connect() as c:c.execute("UPDATE settings SET show_apps=?,show_help=?,show_news=?,welcome_text=? WHERE id=1",(s.show_apps,s.show_help,s.show_news,s.welcome_text))
 return {"ok":True}
@app.post("/telegram/webhook")
async def webhook(req:Request):
 if SECRET and req.headers.get("X-Telegram-Bot-Api-Secret-Token")!=SECRET:raise HTTPException(403,"Forbidden")
 u=await req.json();m=u.get("message") or u.get("callback_query",{}).get("message")
 if not m:return {"ok":True}
 chat=m["chat"]["id"];txt=(m.get("text") or "").strip()
 with connect() as c:s=dict(c.execute("SELECT * FROM settings WHERE id=1").fetchone())
 kb=[]
 if s["show_apps"] and WEBAPP:kb.append([{"text":"📲 Ilovalar do‘koni","web_app":{"url":WEBAPP}}])
 elif s["show_apps"]:kb.append([{"text":"📲 Ilovalar","callback_data":"apps"}])
 if s["show_help"]:kb.append([{"text":"❓ Yordam","callback_data":"help"}])
 if s["show_news"]:kb.append([{"text":"🆕 Yangiliklar","callback_data":"news"}])
 if txt.startswith("/start"):send("sendMessage",{"chat_id":chat,"text":s["welcome_text"],"reply_markup":{"inline_keyboard":kb}})
 elif txt.startswith("/apps") or txt in ("apps","help","/help","news","/news") or u.get("callback_query"):
  data=u.get("callback_query",{}).get("data",txt)
  if data=="apps":
   rows=list_apps();msg="📚 ITKODERS ilovalari:\n\n"+"\n\n".join("• "+x["name"]+" v"+x["version"]+"\n"+x["download_url"] for x in rows) if rows else "Katalog hozircha bo‘sh."
  elif data=="help":msg="Ilovani tanlang va Yuklab olish tugmasini bosing. Muammo bo‘lsa administratorga yozing."
  else:msg="Yangi ilovalar va versiyalar shu yerda e’lon qilinadi."
  if u.get("callback_query"):send("answerCallbackQuery",{"callback_query_id":u["callback_query"]["id"]})
  send("sendMessage",{"chat_id":chat,"text":msg,"disable_web_page_preview":True})
 return {"ok":True}
@app.get("/")
def home():return FileResponse("static/index.html")
app.mount("/",StaticFiles(directory="static"),name="static")
