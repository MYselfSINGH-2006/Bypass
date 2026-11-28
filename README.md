# MYself_SINGH Link Resolver

An independently written, configurable link-resolution API and Telegram customer bot.

## Features
- Flask API: `GET/POST /bypass`
- Health/status endpoint: `/health` and `/status`
- Admin dashboard: `/admin`
- API key issue/revoke endpoints in the dashboard API
- SQLite request history and usage tracking
- Configurable external resolver adapters (multiple providers)
- Parallel race, sequential fallback and random-batch provider selection
- Optional Telegram bot with referral rewards, force-join channels and API-key screens
- Black/emerald MYself_SINGH branding
- Secrets are loaded from `.env` / environment variables, not hardcoded

## Important setup
1. Install Python 3.10+.
2. Copy `.env.example` to `.env`.
3. Set a strong `ADMIN_PASSWORD` and a separate `ADMIN_API_TOKEN`.
4. Set `EXTERNAL_RESOLVER_URL` to an API you own or are authorized to use.
5. Install dependencies: `pip install -r requirements.txt`
6. Start API/dashboard: `python main.py`
7. Optional Telegram bot in another process: `python botsys.py`

## API
`GET /bypass?link=https://example.com/short`

Optional authentication:
- `API_KEY_REQUIRED=true`
- Send `X-API-Key: MSR-...` or `?key=MSR-...`

Example response:
```json
{
  "status": true,
  "original": "https://short.example/abc",
  "url": "https://destination.example/file",
  "links": {
    "original": "https://short.example/abc",
    "bypassed": "https://destination.example/file"
  },
  "source": "external_api",
  "duration_ms": 842
}
```

## Admin
Open `/admin`, sign in with `ADMIN_PASSWORD`. The dashboard supports resolver mode selection and API-key creation. Protect the dashboard behind HTTPS and a private deployment where possible.

## Telegram bot
Set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_ADMIN_IDS`. Add required channels with:
`/addchannel CHAT_ID | Channel title | https://t.me/channel`

The bot must be an administrator in required channels to verify membership.

## Resolver adapters
This rebuild intentionally does not embed or impersonate the third-party DZHQ, Nick or Alex services. Add only resolver endpoints/accounts you control or are explicitly permitted to automate. The built-in HTTP adapters expect a JSON response with a URL field such as `url`, `bypassed`, `result`, or `link`.

## Deployment
For Render:
- Web service start command: `gunicorn -w 1 -k gthread --threads 8 -b 0.0.0.0:$PORT main:app`
- Background worker (optional Telegram bot): `python botsys.py`
- Persist SQLite files on a persistent disk, or use managed PostgreSQL before scaling horizontally.

## Security notes
- Never commit `.env`, Telegram session strings, bot tokens, API hashes or admin credentials.
- Use HTTPS.
- Restrict admin access.
- Use a persistent database and backups in production.
- This project does not include any credentials from the reference repository.
