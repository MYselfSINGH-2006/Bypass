# MYself_SINGH Link Resolver

Branded rebuild of the supplied Exodus-link project. The original resolver flow, external resolver integrations (DZHQ, Nick and Alex), API routes, redirects, admin panel, bot commands, buttons, referral/API-key system, logs and account-management logic are retained. Branding and setup handling are updated.

## Setup — two required values

1. Copy `.env.example` to `.env`.
2. Set `BOT_TOKEN` to your Telegram bot token.
3. Set `ADMIN_ID` to your numeric Telegram user ID.
4. Install and run:

```bash
pip install -r requirements.txt
python main.py
```

The web admin-panel password is generated automatically at startup and printed in the startup log. Save it privately. No third setup value is required.

## Render

The project includes `render.yaml`. Create a Render Web Service from this project and provide `BOT_TOKEN` and `ADMIN_ID`. Render's public URL is detected automatically.

## Telegram user-account session fields

The Telegram API ID, API hash and StringSession fields remain together inside `load_default_account()` in `main.py`, at their original positions. Previously embedded values are replaced with placeholders. No working Telegram user session is included. The bot/API can start without a default user session; accounts can be managed through the existing admin panel if needed.

## Security

- The source `.env` from the supplied ZIP is intentionally excluded because it contained private configuration values.
- Do not commit `.env`, `accounts_data.json`, database files, API hashes or session strings.
- Revoke any tokens or sessions that were previously exposed.
- External resolver bot identities, group identifiers, resolver API URL, supported-domain allowlist and resolver logic remain unchanged.
