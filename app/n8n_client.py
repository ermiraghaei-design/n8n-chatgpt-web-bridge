"""Version-pinned n8n setup; existing instances can also use the public API."""
import http.cookiejar
import json
import urllib.error
import urllib.parse
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


class N8n:
    def __init__(self,url,api_key=''):
        parsed=urllib.parse.urlsplit(url)
        if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('نشانی n8n معتبر نیست؛ رمز را در نشانی وارد نکن.')
        self.url=url.rstrip('/');self.api_key=api_key
        self.opener=urllib.request.build_opener(NoRedirect(),urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self,path,body=None,method=None,headers=None):
        headers=dict(headers or {})
        if self.api_key:headers['X-N8N-API-KEY']=self.api_key
        if body is not None:headers['Content-Type']='application/json'
        req=urllib.request.Request(self.url+'/'+path.lstrip('/'),data=json.dumps(body).encode() if body is not None else None,headers=headers,method=method)
        try:
            with self.opener.open(req,timeout=35) as response:return json.load(response)
        except urllib.error.HTTPError as error:
            code=error.code;error.close()
            raise ValueError(f'n8n پاسخ HTTP {code} داد. نشانی، اطلاعات ورود یا کد دومرحله‌ای را بررسی کن.') from None
        except (OSError,ValueError):raise ValueError('ارتباط امن با n8n برقرار نشد؛ نشانی و گواهی TLS را بررسی کن.') from None

    def connect(self,settings):
        if self.api_key:
            self.call('api/v1/workflows?limit=1');return
        login={'emailOrLdapLoginId':settings.get('email',''),'password':settings.get('password','')}
        if settings.get('mfa_code'):login['mfaCode']=settings['mfa_code']
        if settings.get('initialize_owner'):
            if self.url!='http://n8n:5678/n8n':raise ValueError('ساخت خودکار مالک فقط برای n8n همراه برنامه مجاز است.')
            try:
                self.call('rest/owner/setup',{'email':login['emailOrLdapLoginId'],'password':login['password'],
                    'firstName':settings.get('first_name') or 'Bridge','lastName':settings.get('last_name') or 'Admin'})
            except ValueError:
                # If owner creation completed but the response was lost, verify by
                # logging in, never by creating or resetting another account.
                self.call('rest/login',login)
        else:self.call('rest/login',login)

    def provision(self,store,settings):
        self.connect(settings)
        bridge_url=settings.get('bridge_url') or 'http://app:8000/api/chat'
        parsed=urllib.parse.urlsplit(bridge_url)
        if parsed.scheme!='https' and bridge_url!='http://app:8000/api/chat':raise ValueError('برای n8n خارجی، نشانی HTTPS پل را وارد کن.')
        if not parsed.hostname or parsed.username or parsed.password or parsed.fragment:raise ValueError('نشانی پل معتبر نیست.')
        old=store.get('n8n',{})
        # A previous completed connection is reused, not duplicated on retries.
        if old.get('url')==self.url and old.get('workflow_id'):
            path=('api/v1/' if self.api_key else 'rest/')+'workflows/'+old['workflow_id']
            self.call(path);return old
        prefix='api/v1/' if self.api_key else 'rest/'
        partial=store.get('n8n_partial') or {}
        if partial and (partial.get('url')!=self.url or partial.get('bridge_url')!=bridge_url):
            raise ValueError('راه‌اندازی نیمه‌کاره‌ای با نشانی دیگر وجود دارد؛ ابتدا همان اتصال را تکمیل کن.')
        if not partial.get('credential_id'):
            credential={'name':'ChatGPT Web Bridge','type':'httpHeaderAuth','data':{'name':'X-Bridge-Key','value':store.bridge_key}}
            created=self.call(prefix+'credentials',credential)
            cred=created if self.api_key else created['data'];credential_id=cred['id']
            partial={'url':self.url,'credential_id':credential_id,'bridge_url':bridge_url,'state':'credential_created'}
            store.set('n8n_partial',partial)
        credential_id=partial['credential_id']
        if partial.get('workflow_id'):
            created=self.call(prefix+'workflows/'+partial['workflow_id'])
        else:created=self.call(prefix+'workflows',workflow(credential_id,bridge_url))
        wf=created if self.api_key else created['data'];workflow_id=wf['id']
        partial.update(workflow_id=workflow_id,state='workflow_created');store.set('n8n_partial',partial)
        activation={} if self.api_key else {'versionId':wf['versionId']}
        self.call(prefix+'workflows/'+workflow_id+'/activate',activation)
        connection={**partial,'state':'connected','public_url':settings.get('public_url','')}
        store.set('n8n',connection);store.set('n8n_partial',None)
        return connection


def workflow(credential_id,bridge_url):
    cred={'httpHeaderAuth':{'id':credential_id,'name':'ChatGPT Web Bridge'}}
    return {'name':'ChatGPT Web Bridge','nodes':[
        {'parameters':{},'id':'manual','name':'Manual test','type':'n8n-nodes-base.manualTrigger','typeVersion':1,'position':[0,0]},
        {'parameters':{'httpMethod':'POST','path':'chatgpt-web-bridge','authentication':'headerAuth','responseMode':'lastNode','options':{}},
         'id':'webhook','name':'Authenticated webhook','type':'n8n-nodes-base.webhook','typeVersion':2,'position':[0,200],'webhookId':'chatgpt-web-bridge','credentials':cred},
        {'parameters':{'method':'POST','url':bridge_url,'authentication':'genericCredentialType','genericAuthType':'httpHeaderAuth',
            'sendBody':True,'specifyBody':'json','jsonBody':"={{ JSON.stringify({request_id: String($json.body?.request_id || $execution.id), message: $json.body?.message || $json.message || 'سلام، فقط بنویس اتصال برقرار است.'}) }}",
            'options':{'timeout':240000,'response':{'response':{'neverError':True}}}},
         'id':'chat','name':'ChatGPT chat','type':'n8n-nodes-base.httpRequest','typeVersion':4.2,'position':[300,100],'credentials':cred}],
        'connections':{'Manual test':{'main':[[{'node':'ChatGPT chat','type':'main','index':0}]]},
                       'Authenticated webhook':{'main':[[{'node':'ChatGPT chat','type':'main','index':0}]]}},
        'settings':{'executionOrder':'v1','saveDataSuccessExecution':'none','saveDataErrorExecution':'none','saveManualExecutions':False}}
