# Optional gptty backend

Install and authenticate the unofficial gptty CLI as the bridge service user, following its [documentation](https://github.com/kymuco/gptty). Keep the authentication directory private and outside the checkout.

Set `GPTTY_CLI` to the installed executable and `GPTTY_DATA_DIR` to its private directory containing `auth_data.json`. Restart the adapter. Both the existing n8n webhook and the Chat Completions endpoint then use gptty. Each request opens a fresh chat with the local `context.md` followed by the request text. The adapter passes prompts through stdin and reads the final JSON response. A timed-out or uncertain request is not replayed.

Run a real round trip with a unique marker before switching a live workflow. An expired login must be renewed interactively.
