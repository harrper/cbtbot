# Private Telegram helper
Autonomous Railway webhook service for Vika and the owner only. Separate SQLite histories and a durable per-user queue. No Google, Obsidian, MCP, computer tools, filesystem model tools or shared conversation context.

Required environment: TELEGRAM_BOT_TOKEN, OPENAI_API_KEY, WEBHOOK_SECRET (random 32+ characters), PUBLIC_URL. DATABASE_PATH defaults to /data/assistant.sqlite3 on a persistent volume. Models: OPENAI_MODEL and IMAGE_MODEL. Access is a hard-coded fail-closed allowlist of the two approved IDs; groups are ignored.

Build runs security and isolation tests. Deployment registers a Telegram webhook; no personal Telegram account session or scheduled chat monitoring is used. Do not run competing polling clients. Existing Google credentials must be removed from this service.

Commands: /start, /new (clear only your context), /stop (cancel your tasks), /image. Images, voice and text are accepted. Unknown file types are not executed. Model calls use store=false and only this user's last turns. Provider data-retention policies still apply. SQLite holds this bot's chats only; generated images use Telegram file IDs. Jobs are retained for seven days for deduplication; per-user context is bounded to 20 entries. Interrupted in-flight jobs are marked uncertain, never blindly retried.

POST /internal/selftest with the secret header and a small math_image data URI performs one cached live probe without reading history or sending Telegram messages. Public /health contains only status/version. All logs omit message text and provider URLs.
