MYself_SINGH Resolver Integration

FILES
- main.py: newer Flask/Telethon resolver and admin dashboard remain primary.
- resolver.py: original HTTP resolver is the automatic fallback.
- botsys.py: one Telegram polling process; old-style welcome/menu, image stacks, text, progress, success and failure screens, while retaining newer API-key/referral/admin features.

INSTALL
1. Stop the running process and back up your current project folder.
2. Replace main.py, resolver.py and botsys.py together.
3. Keep your existing .env, accounts_data.json, database files, and all other data/configuration files unchanged.
4. Set only BOT_TOKEN to the new Telegram bot token in your existing environment/.env entry. Do not put it in source code.
5. Start the project with your usual command for main.py.

RESOLVER ORDER
1. The new resolver runs first (Alex path where applicable, then the configured Telethon account flow).
2. If it returns failure, has no active account, times out, or raises an exception, resolver.py is tried automatically.
3. The API returns success if either resolver returns a valid HTTP/HTTPS destination.
4. If both fail, the failure response includes both reasons.

CREDENTIALS AND DATA
No existing admin password, API hash, Telethon session, account record, API endpoint, contact setting, or database configuration was intentionally changed. The only credential-related source change is removal of the old hard-coded Telegram bot token from resolver.py; it now reads BOT_TOKEN from the environment. Keep all your existing values and data files.

The standalone Telegram polling loop in resolver.py is not started. botsys.py owns the single polling process, so the old and new bot pollers do not compete for the same token.

VALIDATION
All three Python files passed syntax compilation and structural smoke checks. The resolver module and botsys module were import-smoke-tested. A live Telegram/Telethon/third-party resolver test was not possible in this environment.
