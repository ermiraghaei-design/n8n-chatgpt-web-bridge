"""One browser worker. Only ordinary visible website controls are used."""
from concurrent.futures import Future
import queue
import re
import threading
import time
import urllib.parse

COMPOSER='#prompt-textarea, main [contenteditable="true"][role="textbox"], main [contenteditable="true"].ProseMirror'
CHAT_URL=re.compile(r'^https://chatgpt\.com/c/[A-Za-z0-9-]+$')


def validate_request(value):
    key=value.get('request_id');message=value.get('message')
    if not isinstance(key,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',key):raise ValueError('request_id معتبر نیست.')
    if not isinstance(message,str) or not message.strip() or len(message)>16000:raise ValueError('پیام باید بین ۱ تا ۱۶۰۰۰ نویسه باشد.')
    return key,message


class BrowserWorker:
    def __init__(self,store):
        self.store=store;self.jobs=queue.Queue(maxsize=8);self.status={'state':'starting','ready':False}
        self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()

    def submit(self,name,payload=None):
        future=Future()
        try:self.jobs.put_nowait((name,payload,future))
        except queue.Full:raise ValueError('صف درخواست‌ها پر است؛ کمی بعد دوباره امتحان کن.')
        return future

    def snapshot(self):return dict(self.status)

    def update_status(self):
        try:
            candidates=[p for p in self.context.pages if not p.is_closed() and urllib.parse.urlsplit(p.url).hostname=='chatgpt.com']
            for page in reversed(candidates):
                if page.locator(COMPOSER).first.is_visible():self.page=page;break
            title=self.page.title().lower()
            if 'just a moment' in title or self.page.locator('iframe[src*="challenges.cloudflare.com"]').first.is_visible():state='verification_required'
            elif urllib.parse.urlsplit(self.page.url).hostname!='chatgpt.com':state='login_required'
            else:
                editor=self.page.locator(COMPOSER).first.is_visible()
                account=self.page.locator('[data-testid="accounts-profile-button"]').first.is_visible()
                cookie=any('session-token' in c['name'] for c in self.context.cookies('https://chatgpt.com/'))
                login=self.page.locator('[data-testid="login-button"]').first.is_visible()
                history=self.page.locator('nav a[href^="/c/"], aside a[href^="/c/"]').count()>0
                state='ready' if editor and not login and (account or cookie or history) else 'login_required' 
            self.status={'ready':state=='ready','state':state,'conversation_url':self.store.get('conversation')}
        except Exception:self.status={'ready':False,'state':'browser_unavailable'}
        return self.snapshot()

    def run(self):
        try:
            from playwright.sync_api import sync_playwright
            self.playwright=sync_playwright().start()
            self.context=self.playwright.chromium.launch_persistent_context(str(self.store.root/'browser'),headless=False,
                viewport={'width':1280,'height':820},accept_downloads=False,
                args=['--disable-dev-shm-usage','--disable-gpu','--window-position=0,0','--window-size=1280,900'])
            self.page=self.context.pages[0] if self.context.pages else self.context.new_page()
            url=self.store.get('conversation')
            if not isinstance(url,str) or not CHAT_URL.fullmatch(url):url='https://chatgpt.com/'
            try:self.page.goto(url,wait_until='domcontentloaded',timeout=45000)
            except Exception:pass
        except Exception:
            self.status={'state':'browser_unavailable','ready':False};return
        while True:
            self.update_status()
            try:name,payload,future=self.jobs.get(timeout=2)
            except queue.Empty:continue
            if not future.set_running_or_notify_cancel():continue
            try:
                if name=='ask':result=self.ask(*payload)
                elif name=='reload':
                    self.page.goto(self.store.get('conversation') or 'https://chatgpt.com/',wait_until='domcontentloaded',timeout=45000)
                    result=self.update_status()
                elif name=='new_chat':
                    self.page.goto('https://chatgpt.com/',wait_until='domcontentloaded',timeout=45000)
                    self.store.set('conversation',None);result=self.update_status()
                else:raise ValueError('Unknown browser action')
                future.set_result(result)
            except Exception:future.set_result({'ok':False,'state':'browser_unavailable'})

    def ask(self,key,message):
        status=self.update_status()
        if not status['ready']:
            result={'ok':False,'state':status['state'],'request_id':key}
            self.store.finish(key,'blocked',result);return result
        try:
            saved=self.store.get('conversation')
            if not saved and urllib.parse.urlsplit(self.page.url).path not in ('','/'):
                self.page.goto('https://chatgpt.com/',wait_until='domcontentloaded',timeout=45000)
                self.page.locator(COMPOSER).first.wait_for(timeout=15000)
            elif saved and self.page.url.rstrip('/')!=saved:
                self.page.goto(saved,wait_until='domcontentloaded',timeout=45000)
                self.page.locator(COMPOSER).first.wait_for(timeout=15000)
            deadline=time.monotonic()+10
            while not self.update_status()['ready'] and time.monotonic()<deadline:self.page.wait_for_timeout(500)
            if not self.status['ready']:
                result={'ok':False,'state':self.status['state'],'request_id':key}
                self.store.finish(key,'blocked',result);return result
            self.store.finish(key,'preparing')
            replies=self.page.locator('[data-message-author-role="assistant"]');previous=replies.count()
            self.page.locator(COMPOSER).first.fill(message)
            # Never repeat a possibly successful click, including after a timeout.
            self.store.finish(key,'submitted')
            self.page.locator('[data-testid="send-button"]').click(timeout=15000)
            deadline=time.monotonic()+180;last='';stable=time.monotonic()
            while time.monotonic()<deadline:
                if CHAT_URL.fullmatch(self.page.url):self.store.set('conversation',self.page.url)
                self.status={'ready':False,'state':'generating','request_id':key,'conversation_url':self.store.get('conversation')}
                if replies.count()>previous:
                    content=replies.last.locator('.markdown')
                    text=(content.inner_text() if content.count() else replies.last.inner_text()).strip()
                    if text!=last:last=text;stable=time.monotonic()
                    if last and not self.page.locator('[data-testid="stop-button"]').is_visible() and time.monotonic()-stable>=3:
                        result={'ok':True,'request_id':key,'reply':last,'conversation_url':self.store.get('conversation')}
                        self.store.finish(key,'done',result);self.update_status();return result
                self.page.wait_for_timeout(500)
            raise TimeoutError()
        except Exception:
            result={'ok':False,'request_id':key,'state':'needs_review','message':'نتیجه ارسال قطعی نیست؛ چت را بررسی کن. درخواست خودکار تکرار نمی‌شود.'}
            self.store.finish(key,'needs_review',result);return result

