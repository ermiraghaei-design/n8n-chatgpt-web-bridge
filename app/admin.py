"""Root-invoked recovery commands; ordinary setup remains in the web interface."""
import getpass
import json
import os
from pathlib import Path
import secrets
import sys
import time
from storage import Store,digest,password_hash

store=Store(os.environ.get('DATA_DIR','/data'))
action=sys.argv[1] if len(sys.argv)>1 else 'setup-link'
if action=='setup-link':
    url=(store.root/'public-url').read_text().strip()
    if store.get('admin'):print(url+' (admin already exists; log in)')
    else:
        token=secrets.token_urlsafe(32)
        store.private_write(store.root/'bootstrap.json',json.dumps({'token_hash':digest(token),'expires':int(time.time())+172800}))
        print(url+'/#setup='+token)
elif action=='reset-password':
    first=getpass.getpass('New admin password (12+ characters): ')
    second=getpass.getpass('Repeat password: ')
    if first!=second:raise SystemExit('Passwords differ')
    store.set('admin',password_hash(first))
    with store.db() as db:db.execute('DELETE FROM sessions')
    print('Admin password reset; previous sessions revoked.')
else:raise SystemExit('Unknown command')
