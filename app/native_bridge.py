"""Loopback-only adapter for an explicitly pinned ChatGPT desktop conversation."""
import hmac
import json
import os
from pathlib import Path
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

from browser import validate_request
from storage import Store

MODEL = 'chatgpt-desktop'


def completion_input(value, request_id):
    if value.get('model') != MODEL or value.get('stream') or value.get('tools') or value.get('n', 1) != 1:
        raise ValueError('Use chatgpt-desktop with one non-streaming text response.')
    messages = value.get('messages')
    if not isinstance(messages, list) or not messages:
        raise ValueError('A messages array is required.')
    for message in messages:
        if not isinstance(message, dict) or message.get('role') not in ('user', 'assistant', 'system', 'developer') or not isinstance(message.get('content'), str):
            raise ValueError('Only text messages are supported.')
    if messages[-1]['role'] != 'user':
        raise ValueError('The last message must be from the user.')
    instructions = [m['content'] for m in messages if m['role'] in ('system', 'developer')]
    text = '\n\n'.join([*instructions, messages[-1]['content']])
    return validate_request({'request_id': request_id, 'message': text})


class Desktop:
    def __init__(self):
        import websocket

        with urllib.request.urlopen('http://127.0.0.1:19279/json/list', timeout=5) as response:
            pages = [p for p in json.load(response) if p['type'] == 'page' and p['url'].startswith('app://-/')]
        if len(pages) != 1:
            raise ValueError('Open exactly one ChatGPT desktop window.')
        self.socket = websocket.create_connection(pages[0]['webSocketDebuggerUrl'], timeout=8, suppress_origin=True)
        self.sequence = 0

    def call(self, method, **params):
        self.sequence += 1
        self.socket.send(json.dumps(dict(id=self.sequence, method=method, params=params)))
        while True:
            result = json.loads(self.socket.recv())
            if result.get('id') == self.sequence:
                if 'error' in result:
                    raise RuntimeError(method)
                return result['result']

    def evaluate(self, expression):
        result = self.call('Runtime.evaluate', expression=expression, returnByValue=True)
        if 'exceptionDetails' in result:
            raise RuntimeError('Desktop interface evaluation failed.')
        return result['result'].get('value')

    def snapshot(self):
        return self.evaluate("""(() => {
            const replies = [...document.querySelectorAll('[class*="DilResponseRoot-"]')]
                .filter(node => node.getClientRects().length).map(node => node.innerText.trim());
            const editor = [...document.querySelectorAll('[contenteditable=true]')]
                .find(node => node.getClientRects().length &&
                    (node.getAttribute('data-placeholder') === 'Ask ChatGPT' ||
                     node.getAttribute('aria-label') === 'Ask ChatGPT'));
            return {replies, editor: !!editor, draft: editor?.innerText.trim() || '',
                busy: !!document.querySelector('button[aria-label^="Stop"]')};
        })()""")

    def send(self, message):
        if not self.evaluate("""(() => {
            const editor = [...document.querySelectorAll('[contenteditable=true]')]
                .find(node => node.getClientRects().length &&
                    (node.getAttribute('data-placeholder') === 'Ask ChatGPT' ||
                     node.getAttribute('aria-label') === 'Ask ChatGPT'));
            if (!editor || editor.innerText.trim()) return false;
            editor.focus(); return document.activeElement === editor;
        })()"""):
            raise RuntimeError('Chat composer is unavailable or has a draft.')
        self.call('Input.insertText', text=message)
        if not self.evaluate("""(() => {
            const button = document.querySelector('button[aria-label="Send"]');
            if (!button || button.disabled || !button.getClientRects().length) return false;
            button.click(); return true;
        })()"""):
            raise RuntimeError('Send button unavailable.')


def main():
    os.umask(0o077)
    store = Store(Path(os.environ.get('NATIVE_DATA_DIR', '/var/lib/chatgpt-native-bridge')), recover=True)
    context_file = store.root / 'context.md'
    anchor_file = store.root / 'conversation-anchor'
    gptty_cli = os.environ.get('GPTTY_CLI')
    gptty_dir = Path(os.environ.get('GPTTY_DATA_DIR', '/var/lib/chatgpt-native/gptty'))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def respond(self, code, result):
            if self.path == '/v1/chat/completions':
                if result.get('ok'):
                    result = {'id': 'chatcmpl-' + result['request_id'], 'object': 'chat.completion',
                              'created': int(time.time()), 'model': MODEL,
                              'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': result['reply']},
                                           'finish_reason': 'stop'}]}
                else:
                    state = result.get('state', 'unauthorized')
                    result = {'error': {'message': result.get('message', state), 'type': 'invalid_request_error' if code < 500 else 'server_error', 'code': state}}
            body = json.dumps(result, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def bearer(self):
            return hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + store.bridge_key)

        def do_GET(self):
            if self.path != '/v1/models' or not self.bearer():
                return self.respond(403, {'error': {'message': 'Unauthorized'}})
            self.respond(200, {'object': 'list', 'data': [{'id': MODEL, 'object': 'model', 'created': 0, 'owned_by': 'local'}]})

        def do_POST(self):
            import uuid

            compatible = self.path == '/v1/chat/completions'
            if not (self.bearer() if compatible else self.path == '/ask' and hmac.compare_digest(self.headers.get('X-Bridge-Key', ''), store.bridge_key)):
                return self.respond(403, {'ok': False})
            try:
                size = int(self.headers.get('Content-Length', 0))
                if not 0 < size <= 65536:
                    raise ValueError()
                payload = json.loads(self.rfile.read(size))
                if compatible:
                    key, message = completion_input(payload, self.headers.get('Idempotency-Key') or uuid.uuid4().hex)
                else:
                    key, message = validate_request(payload)
            except (ValueError, AttributeError):
                return self.respond(400, {'ok': False, 'state': 'invalid_request'})
            if not store.claim(key, message):
                from storage import digest
                old = store.request(key)
                if old['hash'] == digest(message) and old['state'] == 'done':
                    return self.respond(200, old['result'])
                return self.respond(409, {'ok': False, 'state': 'request_already_registered'})
            desktop = None
            submitted = False
            try:
                if gptty_cli:
                    from gptty_backend import send_new

                    if not (gptty_dir / 'auth_data.json').is_file():
                        store.finish(key, 'login_required')
                        return self.respond(409, {'ok': False, 'request_id': key, 'state': 'login_required'})
                    store.finish(key, 'submitted')
                    submitted = True
                    reply = send_new(gptty_cli, gptty_dir, context_file, message)
                    result = {'ok': True, 'request_id': key, 'reply': reply, 'source': 'chatgpt_cli'}
                    store.finish(key, 'done', result)
                    return self.respond(200, result)
                desktop = Desktop()
                before = desktop.snapshot()
                anchor = anchor_file.read_text().strip() if anchor_file.exists() else ''
                fresh = not before['replies']
                if not before['editor'] or before['draft'] or before['busy'] or (not fresh and (not anchor or anchor not in before['replies'])):
                    raise ValueError('Open a fresh chat or the conversation already in use.')
                if fresh:
                    context = context_file.read_text().strip()
                    if not context or len(context) + len(message) > 16000:
                        raise ValueError('Context file missing, empty, or too large.')
                    message = f'Conversation context (Markdown):\n{context}\n\nCurrent request:\n{message}'
                store.finish(key, 'submitted')
                submitted = True
                desktop.send(message)
                deadline = time.monotonic() + 150
                last, unchanged_since = '', time.monotonic()
                while time.monotonic() < deadline:
                    time.sleep(1)
                    state = desktop.snapshot()
                    if not fresh and anchor not in state['replies']:
                        raise RuntimeError('Active conversation changed.')
                    if len(state['replies']) <= len(before['replies']):
                        continue
                    reply = state['replies'][-1]
                    if reply != last:
                        last, unchanged_since = reply, time.monotonic()
                    if reply and not state['busy'] and time.monotonic() - unchanged_since >= 4:
                        if fresh:
                            store.private_write(anchor_file, reply)
                        result = {'ok': True, 'request_id': key, 'reply': reply, 'source': 'chatgpt_desktop'}
                        store.finish(key, 'done', result)
                        return self.respond(200, result)
                raise TimeoutError()
            except Exception:
                state = 'needs_review' if submitted else 'desktop_not_ready'
                store.finish(key, state)
                return self.respond(409, {'ok': False, 'request_id': key, 'state': state})
            finally:
                if desktop:
                    desktop.socket.close()

    HTTPServer(('127.0.0.1', 5695), Handler).serve_forever()


if __name__ == '__main__':
    main()
