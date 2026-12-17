"""Read-only BAQ Studio. No persistent tokens; no public private data."""
import json,os,re,secrets,time,threading,urllib.request,urllib.error,urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from http.cookies import SimpleCookie
from pathlib import Path
OWNER=os.environ.get("BAQ_OWNER","baur01kz").lower()
PORT=int(os.environ.get("PORT","8080"))
HTML=Path(__file__).with_name("studio.html").read_bytes()
# The demo contains only the already-public artistic scenes, never project data.
DEMO=HTML.decode().replace("РЕАЛЬНЫЕ ДАННЫЕ · СЦЕНЫ СИМУЛЯЦИИ","ДЕМО · РАБОЧИЕ СЦЕНЫ").replace('<button id="tasks">','<button id="tasks" hidden>').replace('<button id="logout">Выйти</button>','<button id="logout">Войти в защищённую панель</button>').replace("document.getElementById('logout').onclick=async()=>{await fetch('/logout',{method:'POST'});location.reload()}", "document.getElementById('logout').onclick=()=>location.href='/'").replace("document.getElementById('tasks').onclick=tasksView;","document.getElementById('tasks').onclick=()=>location.href='/';").replace("Панель проектов получает статусы из GitHub.","Вход в закрытую панель — отдельной кнопкой.").encode()

SESSION_TTL=8*3600
PUBLIC_ORIGIN=os.environ.get("BAQ_PUBLIC_ORIGIN","https://baq-ai-studio-v5.onrender.com").rstrip("/")
SESSIONS={}; ATTEMPTS={}; LOCK=threading.Lock()
EXPECTED=("AI-MEDIA-STUDIO","BAQ-KARAOKE-AI-CLOUD","AI-TRADER-LAB","BAQ-MARKET-INTELLIGENCE","BAQ-AI-STUDIO-DEMO")
CSP="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
LOGIN=b"""<!doctype html><html lang=ru><meta charset=utf-8><meta name=viewport content="width=device-width, initial-scale=1"><title>BAQ Studio | Private</title><style>*{box-sizing:border-box}body{background:#080f17;color:#eef4fa;font:16px system-ui;margin:0;display:grid;min-height:100vh;place-items:center}main{width:min(470px,94vw);padding:32px;background:#111e2a;border:1px solid #34495b;border-radius:16px}h1{color:#f1cf91;font-size:25px}p{line-height:1.55;color:#a7b8c9}input,button{width:100%;font:inherit;padding:14px;margin-top:10px;border-radius:8px;border:1px solid #526575}input{background:#080f17;color:white}button{background:#f1cf91;color:#101b26;font-weight:700;cursor:pointer}a{color:#8ed8ff}</style><main><h1>BAQ AI STUDIO</h1><p>Private cloud / V5.1</p><p>\xd0\x92\xd1\x85\xd0\xbe\xd0\xb4 \xd0\xb2 \xd0\xbf\xd0\xb0\xd0\xbd\xd0\xb5\xd0\xbb\xd1\x8c \xd1\x87\xd0\xb5\xd1\x80\xd0\xb5\xd0\xb7 \xd0\xbb\xd0\xb8\xd1\x87\xd0\xbd\xd1\x8b\xd0\xb9 Fine-grained GitHub token (read-only).</p>MSG<form method=post action=/login autocomplete=off><input type=hidden name=csrf value=CSRF_NONCE><label for=token>GitHub read-only token</label><input id=token name=token type=password required autocomplete=off maxlength=300><button>\xd0\x92\xd0\xbe\xd0\xb9\xd1\x82\xd0\xb8</button></form><p><a href="https://github.com/settings/personal-access-tokens/new?name=BAQ%20AI%20STUDIO%20Read%20Only&amp;target_name=baur01kz&amp;expires_in=30&amp;issues=read&amp;actions=read" target=_blank rel=noopener>GitHub: create a fine-grained token</a></p><p>Select only BAQ project repositories. Metadata: Read; Issues: Read; Actions: Read. Do not grant write permissions. Token stays in server memory only until logout, expiration or restart. Never paste it into chat.</p><p><a href="/demo">Demo: animated offices (no private data)</a></p></main></html>"""
class ApiError(Exception):
    def __init__(self,message,status=None):
        super().__init__(message);self.status=status
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise ApiError("GitHub redirect blocked")
OPENER=urllib.request.build_opener(NoRedirect())
def api(token,path):
    if not path.startswith("/") or path.startswith("//"):raise ApiError("invalid path")
    req=urllib.request.Request("https://api.github.com"+path,headers={"Authorization":"Bearer "+token,"Accept":"application/vnd.github+json","X-GitHub-Api-Version":"2022-11-28","User-Agent":"BAQ-Studio-Readonly"})
    try:
        with OPENER.open(req,timeout=12) as r:return json.load(r)
    except urllib.error.HTTPError as e:raise ApiError("GitHub HTTP "+str(e.code),e.code) from None
    except (OSError,ValueError):raise ApiError("GitHub unavailable") from None
def repo_allowed(name):return bool(re.match(r"^(BAQ(?:[-_]|$)|AI[-_])",name,re.I))
def project(token,r):
    name=r["name"];base="/repos/"+urllib.parse.quote(OWNER,safe="")+"/"+urllib.parse.quote(name,safe="")
    workflow="Нет данных"
    try:
        runs=api(token,base+"/actions/runs?per_page=1").get("workflow_runs",[])
        if runs:workflow=str(runs[0].get("conclusion") or runs[0].get("status") or "unknown")
        else:workflow="Нет запусков"
    except ApiError:pass
    return {"name":name,"url":r.get("html_url"),"pushed_at":r.get("pushed_at"),"open_count":r.get("open_issues_count"),"workflow":workflow}
def read_status(token):
    repos=[]
    for p in range(1,11):
        batch=api(token,f"/user/repos?affiliation=owner&visibility=all&per_page=100&page={p}")
        if not isinstance(batch,list):raise ApiError("Invalid response")
        repos.extend(r for r in batch if r.get("owner",{}).get("login","").lower()==OWNER and repo_allowed(r.get("name","")))
        if len(batch)<100:break
    # Explicitly named projects not visible are labeled unavailable, never fabricated.
    repos=sorted(repos,key=lambda r:r["name"].lower())
    with ThreadPoolExecutor(max_workers=5) as pool: projects=list(pool.map(lambda r:project(token,r),repos))
    missing=[x for x in EXPECTED if x.upper() not in {r["name"].upper() for r in repos}]
    missing+=["BAQ HALL · Make / WhatsApp (прямая телеметрия)","Kaggle (прямая телеметрия)"]
    tasks=[];url=f"https://github.com/{OWNER}/BAQ-KARAOKE-AI-CLOUD/issues/1"
    try:
        issue=api(token,f"/repos/{OWNER}/BAQ-KARAOKE-AI-CLOUD/issues/1")
        for row in (issue.get("body") or "").splitlines():
            if not re.match(r"^\| KAR-\d+ \|",row):continue
            cells=[x.strip() for x in row.split("|")[1:-1]]
            if len(cells)==4 and cells[-1] in {"READY","VERIFY","BLOCKED","ACCEPTED","IN_PROGRESS"}:tasks.append({"id":cells[0],"name":cells[1],"status":cells[-1]})
    except ApiError:pass
    from datetime import datetime,timezone
    return {"fetched_at":datetime.now(timezone.utc).isoformat(),"repos":projects,"tasks":tasks,"task_url":url,"missing":missing}
def session_for(sid):
    with LOCK:
        now=time.monotonic()
        for key in list(SESSIONS):
            if SESSIONS[key]["expires"]<now:del SESSIONS[key]
        return SESSIONS.get(sid)
class Handler(BaseHTTPRequestHandler):
    server_version="BAQ"
    def log_message(self,*args):pass
    def response(self,status,body=b"",content="text/html; charset=utf-8",headers=None):
        self.send_response(status);self.send_header("Content-Type",content);self.send_header("Content-Length",str(len(body)))
        for k,v in {"Cache-Control":"no-store","Pragma":"no-cache","X-Content-Type-Options":"nosniff","Referrer-Policy":"same-origin","Content-Security-Policy":CSP,"X-Frame-Options":"DENY","Strict-Transport-Security":"max-age=31536000"}.items():self.send_header(k,v)
        for k,v in (headers or {}).items():self.send_header(k,v)
        self.end_headers();self.wfile.write(body)
    def json(self,status,obj):self.response(status,json.dumps(obj,ensure_ascii=False).encode(),"application/json; charset=utf-8")
    def sid(self):
        try:return SimpleCookie(self.headers.get("Cookie",""))["baq_sid"].value
        except (KeyError,ValueError):return ""
    def same_origin(self):
        origin=self.headers.get("Origin","");host=self.headers.get("Host","")
        return origin==PUBLIC_ORIGIN or (os.environ.get("BAQ_LOCAL_TEST")=="1" and origin=="http://"+host)
    def login_form(self,status=200,msg=b""):
        nonce=secrets.token_urlsafe(32)
        page=LOGIN.replace(b"MSG",msg).replace(b"CSRF_NONCE",nonce.encode())
        return self.response(status,page,headers={"Set-Cookie":f"__Host-baq_login={nonce}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=600"})
    def csrf_ok(self,fields):
        try:nonce=SimpleCookie(self.headers.get("Cookie",""))["__Host-baq_login"].value
        except (KeyError,ValueError):return False
        given=fields.get("csrf",[""])[0]
        return bool(re.fullmatch(r"[A-Za-z0-9_-]{43}",nonce) and secrets.compare_digest(nonce,given))
    def cookie(self,sid,age):return f"baq_sid={sid}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age={age}"
    def do_GET(self):
        if self.path=="/health":return self.json(200,{"status":"ok","release":"5.1-authfix"})
        if self.path=="/demo":return self.response(200,DEMO)
        sess=session_for(self.sid())
        if self.path=="/":return self.response(200,HTML) if sess else self.login_form()
        if self.path!="/api/status":return self.response(404,b"Not found")
        if not sess:return self.json(401,{"error":"Login required"})
        with sess["lock"]:
            if sess.get("data") and time.monotonic()-sess["checked"]<65:return self.json(200,sess["data"])
            try:
                data=read_status(sess["token"]);sess.update(data=data,checked=time.monotonic());return self.json(200,data)
            except ApiError as e:
                if e.status==401:
                    with LOCK:SESSIONS.pop(self.sid(),None)
                    return self.json(401,{"error":"GitHub access expired"})
                if sess.get("data"):return self.json(200,{**sess["data"],"stale":True,"error":"GitHub unavailable"})
                return self.json(503,{"error":"GitHub unavailable"})
    def do_POST(self):
        if self.path=="/logout":
            if not self.same_origin():return self.json(403,{"error":"Origin rejected"})
            with LOCK:SESSIONS.pop(self.sid(),None)
            return self.response(204,headers={"Set-Cookie":self.cookie("",0)})
        if self.path!="/login":return self.response(404,b"Not found")
        try:n=int(self.headers.get("Content-Length","0"))
        except ValueError:n=0
        if not 0<n<=4096:return self.response(400,b"Invalid request")
        fields=urllib.parse.parse_qs(self.rfile.read(n).decode("utf-8",errors="replace"))
        origin=self.headers.get("Origin","")
        if (origin not in ("","null") and not self.same_origin()) or not self.csrf_ok(fields):
            return self.login_form(403,b"<p>Login form expired. Please try again.</p>")
        token=fields.get("token",[""])[0].strip()
        if not re.fullmatch(r"github_pat_[A-Za-z0-9_]{20,280}",token):return self.login_form(400,b"<p>Fine-grained token required.</p>")
        # Global cap plus IP-based throttle; no token values in logs.
        with LOCK:
            now=time.monotonic()
            for k in list(ATTEMPTS):
                if now-ATTEMPTS[k][0]>60:del ATTEMPTS[k]
            key=self.client_address[0];start,count=ATTEMPTS.get(key,(now,0))
            if count>=8 or len(ATTEMPTS)>100:return self.response(429,b"Try again later")
            ATTEMPTS[key]=(start,count+1)
        try:
            if api(token,"/user").get("login","").lower()!=OWNER:raise ApiError("wrong account")
        except ApiError:return self.login_form(401,b"<p>Token rejected or GitHub unavailable.</p>")
        sid=secrets.token_urlsafe(32)
        with LOCK:
            if len(SESSIONS)>=64:return self.response(429,b"Too many sessions")
            SESSIONS.pop(self.sid(),None);SESSIONS[sid]={"token":token,"expires":time.monotonic()+SESSION_TTL,"lock":threading.Lock()}
        return self.response(303,headers={"Location":"/","Set-Cookie":self.cookie(sid,SESSION_TTL)})
if __name__=="__main__":ThreadingHTTPServer(("0.0.0.0",PORT),Handler).serve_forever()
