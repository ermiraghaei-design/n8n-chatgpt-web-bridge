"""Authenticated administration UI and a narrowly scoped machine chat endpoint."""
from concurrent.futures import TimeoutError
import hmac
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import secrets
import signal
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request

from storage import Store,digest,password_hash,password_matches
from browser import BrowserWorker,validate_request
from n8n_client import N8n,workflow

ROOT=Path(__file__).parent
COOKIE='__Host-bridge_session'


def make_handler(store,worker):
    connection_lock=threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        server_version='ChatBridge'
        def log_message(self,*args):pass
        def respond(self,status,value,headers=None):
            data=json.dumps(value,ensure_ascii=False).encode() if not isinstance(value,bytes) else value
            self.send_response(status)
            self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            for name,val in (headers or {}).items():self.send_header(name,val)
            self.send_header('Content-Length',str(len(data)));self.end_headers()
            try:self.wfile.write(data)
            except (BrokenPipeError,ConnectionResetError):pass
        def token(self):
            try:
                cookie=SimpleCookie(self.headers.get('Cookie',''));return cookie[COOKIE].value if COOKIE in cookie else ''
            except Exception:return ''
        def authenticated(self):return store.session(self.token())
        def csrf(self):
            origin=self.headers.get('Origin','');host=self.headers.get('X-Forwarded-Host') or self.headers.get('Host','')
            return origin in ('https://'+host,'http://'+host)
        def body(self):
            if self.headers.get_content_type()!='application/json':raise ValueError('JSON required')
            size=int(self.headers.get('Content-Length','0'))
            if not 0<size<=131072:raise ValueError('Invalid request size')
            value=json.loads(self.rfile.read(size))
            if not isinstance(value,dict):raise ValueError('JSON object required')
            return value
        def session_cookie(self,token):
            return {'Set-Cookie':COOKIE+'='+token+'; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=28800'}
        def do_GET(self):
            path=urllib.parse.urlsplit(self.path).path
            if path=='/health':return self.respond(200,{'ok':True,'version':'1.0.0'})
            if path=='/api/bootstrap':return self.respond(200,{'setup_required':not bool(store.get('admin')),'authenticated':self.authenticated()})
            if path=='/api/auth/check':return self.respond(200 if self.authenticated() else 401,{'ok':self.authenticated()})
            if path in ('/','/index.html','/static/app.js','/static/style.css'):
                file=ROOT/'static'/('index.html' if path in ('/','/index.html') else path.split('/')[-1])
                content=file.read_bytes();self.send_response(200)
                self.send_header('Content-Type',mimetypes.guess_type(file)[0] or 'application/octet-stream')
                self.send_header('Content-Length',str(len(content)));self.send_header('Cache-Control','no-cache')
                self.end_headers();self.wfile.write(content);return
            if not self.authenticated():return self.respond(401,{'ok':False,'error':'ورود لازم است.'})
            if path=='/api/status':return self.respond(200,{'ok':True,'browser':worker.snapshot(),'n8n':store.get('n8n'),
                'partial_connection':store.get('n8n_partial'),'version':'1.0.0','uptime':'running'})
            if path=='/api/workflow':
                conn=store.get('n8n',{})
                return self.respond(200,workflow(conn.get('credential_id','CHOOSE_HEADER_CREDENTIAL'),conn.get('bridge_url','http://app:8000/api/chat')),
                    {'Content-Disposition':'attachment; filename="chatgpt-web-bridge-workflow.json"'})
            if path=='/api/certificate':
                cert=Path(os.environ.get('CERT_DIR','/certs'))/'fullchain.pem'
                return self.respond(200,cert.read_bytes(),{'Content-Disposition':'attachment; filename="bridge-certificate.pem"','Content-Type':'application/x-pem-file'})
            if path.startswith('/api/requests/'):
                row=store.request(path.rsplit('/',1)[1])
                if not row:return self.respond(404,{'ok':False})
                row.pop('hash',None);return self.respond(200,row)
            self.respond(404,{'ok':False})
        def do_POST(self):
            path=urllib.parse.urlsplit(self.path).path
            machine=path=='/api/chat' and hmac.compare_digest(self.headers.get('X-Bridge-Key',''),store.bridge_key)
            if not machine and not self.csrf():return self.respond(403,{'ok':False,'error':'درخواست از مبدأ معتبر نیست.'})
            if path not in ('/api/setup','/api/login') and not machine and not self.authenticated():
                return self.respond(401,{'ok':False,'error':'ورود لازم است.'})
            try:
                value=self.body()
                if path=='/api/setup':
                    store.setup(value.get('token',''),value.get('password',''))
                    token=store.login(value['password'],self.headers.get('X-Real-IP',self.client_address[0]))
                    return self.respond(200,{'ok':True},self.session_cookie(token))
                if path=='/api/login':
                    token=store.login(value.get('password',''),self.headers.get('X-Real-IP',self.client_address[0]))
                    return self.respond(200,{'ok':True},self.session_cookie(token))
                if path=='/api/logout':
                    store.logout(self.token());return self.respond(200,{'ok':True},{'Set-Cookie':COOKIE+'=; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=0'})
                if path=='/api/password':
                    if not password_matches(value.get('current',''),store.get('admin','')):raise ValueError('رمز فعلی درست نیست.')
                    store.set('admin',password_hash(value.get('password','')))
                    with store.db() as db:db.execute('DELETE FROM sessions')
                    return self.respond(200,{'ok':True})
                if path=='/api/n8n/connect':
                    if not connection_lock.acquire(blocking=False):return self.respond(409,{'ok':False,'error':'اتصال دیگری در حال راه‌اندازی است.'})
                    try:
                        url='http://n8n:5678/n8n' if value.get('mode')=='bundled' else value.get('url','')
                        connection=N8n(url,value.get('api_key','')).provision(store,value)
                        return self.respond(200,{'ok':True,'connection':connection})
                    finally:connection_lock.release()
                if path=='/api/browser/reload':
                    future=worker.submit('reload');return self.respond(200,future.result(timeout=55))
                if path=='/api/browser/new':
                    if value.get('confirm') is not True:raise ValueError('ایجاد چت جدید باید تأیید شود.')
                    future=worker.submit('new_chat');return self.respond(200,future.result(timeout=55))
                if path=='/api/certificates':
                    cert=value.get('certificate','');key=value.get('private_key','')
                    directory=Path(os.environ.get('CERT_DIR','/certs'));candidate=directory/'candidate.pem';private=directory/'candidate.key'
                    try:
                        store.private_write(candidate,cert);store.private_write(private,key)
                        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(candidate,private)
                        store.private_write(directory/'fullchain.pem',cert);store.private_write(directory/'private.key',key)
                        return self.respond(200,{'ok':True,'message':'گواهی معتبر است و تا چند ثانیه دیگر اعمال می‌شود.'})
                    finally:candidate.unlink(missing_ok=True);private.unlink(missing_ok=True)
                if path=='/api/n8n/test':
                    connection=store.get('n8n')
                    if not connection:raise ValueError('ابتدا n8n را متصل کن.')
                    marker='BRIDGE_OK_'+secrets.token_hex(4);request_id='test-'+secrets.token_hex(12)
                    req=urllib.request.Request(connection['url']+'/webhook/chatgpt-web-bridge',
                        data=json.dumps({'request_id':request_id,'message':'فقط همین عبارت را بدون توضیح برگردان: '+marker}).encode(),
                        headers={'Content-Type':'application/json','X-Bridge-Key':store.bridge_key})
                    try:
                        with urllib.request.urlopen(req,timeout=240) as r:result=json.load(r)
                    except (OSError,ValueError):raise ValueError('پاسخ قطعی از n8n نرسید. درخواست را با شناسهٔ ثبت‌شده بررسی کن؛ خودکار تکرار نمی‌شود.') from None
                    passed=isinstance(result,dict) and result.get('ok') and result.get('reply','').strip()==marker
                    report={'ok':bool(passed),'expected':marker,'request_id':request_id,'result':result}
                    store.set('last_test',report);return self.respond(200,report)
                if path=='/api/chat':
                    key,message=validate_request(value)
                    if not store.claim(key,message):
                        row=store.request(key)
                        if row['hash']!=digest(message):return self.respond(409,{'ok':False,'state':'id_conflict','request_id':key})
                        if row['state']=='done':return self.respond(200,row['result'])
                        return self.respond(409,{'ok':False,'request_id':key,'state':row['state'],'message':'این شناسه قبلاً ثبت شده؛ وضعیتش را بررسی کن.'})
                    try:future=worker.submit('ask',(key,message))
                    except ValueError:
                        store.finish(key,'blocked');raise
                    try:return self.respond(200,future.result(timeout=230))
                    except TimeoutError:
                        future.cancel()
                        return self.respond(202,{'ok':False,'request_id':key,'state':'pending','message':'وضعیت درخواست را بررسی کن؛ پیام را با شناسهٔ تازه تکرار نکن.'})
                self.respond(404,{'ok':False})
            except ValueError as error:self.respond(400,{'ok':False,'error':str(error)})
            except TimeoutError:self.respond(503,{'ok':False,'error':'مرورگر مشغول است؛ وضعیت را بررسی کن.'})
            except Exception:self.respond(500,{'ok':False,'error':'عملیات کامل نشد. وضعیت درخواست را قبل از تکرار بررسی کن.'})
    return Handler


def main():
    os.umask(0o077)
    store=Store(os.environ.get('DATA_DIR','/data'),recover=True);worker=BrowserWorker(store)
    server=ThreadingHTTPServer(('0.0.0.0',8000),make_handler(store,worker));server.daemon_threads=True
    def stop(*args):raise SystemExit(0)
    signal.signal(signal.SIGTERM,stop)
    server.serve_forever()


if __name__=='__main__':main()
