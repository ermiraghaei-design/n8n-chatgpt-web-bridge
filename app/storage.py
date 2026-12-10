"""Local-only state. Passwords and session tokens are hashed, never logged."""
import contextlib
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password,salt=None):
    if not isinstance(password,str) or not 12<=len(password)<=256:
        raise ValueError('رمز باید بین ۱۲ تا ۲۵۶ نویسه باشد.')
    salt=salt or secrets.token_hex(16)
    key=hashlib.scrypt(password.encode(),salt=salt.encode(),n=32768,r=8,p=1,maxmem=67108864)
    return salt+':'+key.hex()


def password_matches(password,stored):
    try:return hmac.compare_digest(password_hash(password,stored.split(':')[0]),stored)
    except (ValueError,TypeError):return False


class Store:
    def __init__(self,path,recover=False):
        self.root=Path(path);self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.path=self.root/'state.sqlite'
        with self.db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,expires INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS failures(ip TEXT NOT NULL,at INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY,hash TEXT NOT NULL,state TEXT NOT NULL,result TEXT,created INTEGER NOT NULL);
            ''')
            if recover:db.execute("UPDATE requests SET state='needs_review' WHERE state IN ('queued','preparing','submitted')")
        keyfile=self.root/'bridge-key'
        if not keyfile.exists():self.private_write(keyfile,secrets.token_urlsafe(48))
        self.bridge_key=keyfile.read_text().strip()

    @contextlib.contextmanager
    def db(self):
        db=sqlite3.connect(self.path,timeout=10);db.row_factory=sqlite3.Row
        try:
            db.execute('PRAGMA journal_mode=WAL')
            yield db;db.commit()
        finally:db.close()

    @staticmethod
    def private_write(path,content):
        path=Path(path);tmp=path.with_suffix('.next')
        fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(fd,'w') as f:f.write(content)
        os.replace(tmp,path)

    def get(self,key,default=None):
        with self.db() as db:row=db.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self,key,value):
        with self.db() as db:db.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,json.dumps(value)))

    def setup(self,token,password):
        bootstrap=self.root/'bootstrap.json'
        if not bootstrap.exists():raise ValueError('لینک راه‌اندازی معتبر نیست.')
        data=json.loads(bootstrap.read_text())
        if not hmac.compare_digest(data['token_hash'],digest(token)) or data['expires']<time.time():
            raise ValueError('لینک راه‌اندازی معتبر نیست یا منقضی شده است.')
        hashed=password_hash(password)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT 1 FROM settings WHERE key='admin'").fetchone():raise ValueError('حساب مدیر قبلاً ساخته شده است.')
            db.execute('INSERT INTO settings VALUES(?,?)',('admin',json.dumps(hashed)))
        bootstrap.unlink(missing_ok=True)

    def login(self,password,ip):
        now=int(time.time())
        with self.db() as db:
            db.execute('DELETE FROM failures WHERE at<?',(now-900,))
            failures=db.execute('SELECT count(*) FROM failures WHERE ip=?',(ip,)).fetchone()[0]
        if failures>=5:raise ValueError('تلاش زیاد؛ ۱۵ دقیقه بعد دوباره امتحان کن.')
        if not password_matches(password,self.get('admin','')):
            with self.db() as db:db.execute('INSERT INTO failures VALUES(?,?)',(ip,now))
            raise ValueError('رمز ورود درست نیست.')
        token=secrets.token_urlsafe(48)
        with self.db() as db:
            db.execute('DELETE FROM failures WHERE ip=?',(ip,));db.execute('DELETE FROM sessions WHERE expires<?',(now,))
            db.execute('INSERT INTO sessions VALUES(?,?)',(digest(token),now+28800))
        return token

    def session(self,token):
        with self.db() as db:return bool(db.execute('SELECT 1 FROM sessions WHERE token=? AND expires>?',(digest(token),time.time())).fetchone())

    def logout(self,token):
        with self.db() as db:db.execute('DELETE FROM sessions WHERE token=?',(digest(token),))

    def request(self,key):
        with self.db() as db:row=db.execute('SELECT * FROM requests WHERE id=?',(key,)).fetchone()
        if not row:return None
        result=dict(row)
        if result['result']:result['result']=json.loads(result['result'])
        return result

    def claim(self,key,message):
        with self.db() as db:
            try:db.execute('INSERT INTO requests VALUES(?,?,?,NULL,?)',(key,digest(message),'queued',int(time.time())));return True
            except sqlite3.IntegrityError:return False

    def finish(self,key,state,result=None):
        with self.db() as db:db.execute('UPDATE requests SET state=?,result=? WHERE id=?',(state,json.dumps(result) if result else None,key))
