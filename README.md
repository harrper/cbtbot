# Private Telegram ↔ local Codex relay
The Railway service receives authenticated Telegram webhooks and forwards only each newly submitted message to an authenticated outbound WebSocket connected from the owner's computer. There are no OpenAI inference/transcription HTTP calls in this service and no API-key fallback. Remove OPENAI_API_KEY when switching.

Only Telegram IDs 222631244 and 6771454813 are accepted, in private chats. Each ID uses a separate local Codex home, OS sandbox, conversation and clean configuration. The relay never exports the old API bot's history to the local agent. No Obsidian, MCP, apps, browser/computer or shell tools are enabled for either user. New local environments only reuse a local ChatGPT authentication cache; credentials never pass through Railway. File reads of other home folders and the other user's environment are denied by macOS Seatbelt. Local agent shell and connectors are independently disabled.

Required Railway variables: TELEGRAM_BOT_TOKEN, WEBHOOK_SECRET, BRIDGE_SECRET, PUBLIC_URL, DATABASE_PATH. Persistent /data keeps delivery state. Commands /start, /new and /stop. Text and photos are supported; voice is explicitly unsupported until separately connected. Native Codex image generation depends on the signed-in account; no paid API fallback.

The local bridge uses a persistent outbound TLS WebSocket. It sends a technical heartbeat every 20 seconds; no model is called when idle. New Telegram messages trigger model work immediately. Lost/in-flight tasks are not automatically replayed. A disconnected local computer causes a bounded wait and an explicit failure, never an API fallback.

Authenticated /internal/bridge-status shows connection state only. /internal/bridge-probe performs a small fixed owner-only math test without sending Telegram messages or reading history. Public health contains version/status only. Build runs access-control, context isolation, webhook-authentication and relay-routing tests.
