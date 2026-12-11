"""Run a fresh gptty ChatGPT conversation with local Markdown context."""

import json
import subprocess


def send_new(cli, auth_dir, context_file, message):
    context = context_file.read_text(encoding='utf-8').strip()
    if not context or len(context) + len(message) > 16000:
        raise ValueError('Markdown context is empty or the combined input is too large.')
    result = subprocess.run(
        [str(cli), 'send', '--new', '--format', 'json',
         '--auth', str(auth_dir / 'auth_data.json'), '--state', str(auth_dir / 'gptty_state.json')],
        input=f'Conversation context (Markdown):\n{context}\n\nCurrent request:\n{message}',
        cwd=auth_dir, capture_output=True, encoding='utf-8', timeout=150, check=True,
    )
    reply = json.loads(result.stdout).get('text')
    if not isinstance(reply, str) or not reply.strip():
        raise ValueError('gptty returned no final text.')
    return reply
