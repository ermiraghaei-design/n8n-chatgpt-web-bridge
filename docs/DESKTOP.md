# Experimental desktop adapter

The desktop adapter is separate from the Docker web bridge. It requires the official Linux ChatGPT application, a signed-in graphical session, and a single ChatGPT window showing a regular Chat conversation. It drives that window and relies on its current accessibility labels and rendered response markup.

1. Use a dedicated machine or a trusted host. Start the application with `--remote-debugging-address=127.0.0.1 --remote-debugging-port=19279`. Verify with `ss -lntp` that the debugger stays on loopback. Local processes able to access this port can control the signed-in window. Never expose or forward it to a public interface.
2. Select the intended conversation. Send a unique harmless token and ask ChatGPT to repeat it exactly. Save the exact **assistant reply** in `conversation-anchor` under a private data directory owned by the desktop user. The service refuses to send if this reply is absent, the composer has a draft, or Chat is busy.
3. Install your distribution's `python3-websocket` or the `websocket-client` package in a virtual environment. Run `NATIVE_DATA_DIR=/your/private/data python3 app/native_bridge.py` as the desktop user. The generated `bridge-key` file is the secret for the adapter.
4. On an n8n instance that can reach host loopback, use `app/n8n_client.py`'s workflow generator with endpoint `http://127.0.0.1:5695/ask` and an HTTP Header Auth credential named `ChatGPT Web Bridge`. Set its header to `X-Bridge-Key` and its value to the generated key. Use a distinct webhook path from the web bridge.
5. Test the published webhook with a unique `request_id` and a message asking ChatGPT to return a unique token. Check `reply` and `source: chatgpt_desktop`.

Keep the pinned chat open. If the interface changes or the reply is no longer visible, requests stop. After a potentially submitted request, inspect the chat before any manual retry. A service restart does not resend a request. GUI and debugger startup on reboot are deployment-specific.

## OpenAI-compatible text API

For n8n on host networking, set the OpenAI credential Base URL to `http://127.0.0.1:5695/v1` and use the contents of the private `bridge-key` file as its API key. Select `chatgpt-desktop` and the Chat Completions operation with streaming disabled. Supported endpoints are `GET /v1/models` and `POST /v1/chat/completions`. The desktop chat retains its history. The adapter sends the latest user text and any system or developer instructions as text in the composer. Tools, streaming, and the Responses API are outside this adapter's scope.

If a request returns `desktop_not_ready`, open the pinned chat in the signed-in desktop window. Starting the process does not guarantee account sign-in or restoration of the conversation. For retries from an HTTP client, send the same `Idempotency-Key` to avoid resubmission.
Put a private copy of [CONTEXT.example.md](CONTEXT.example.md) at `context.md` in the adapter data directory. With a fresh desktop chat open, the first API call sends this context with the user message and automatically records the assistant reply as the new conversation anchor. Existing chats without a matching anchor are rejected. Keep transferable context in the Markdown file. Past turns are not automatically copied.
