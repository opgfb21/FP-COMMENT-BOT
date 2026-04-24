# FP Comment Bot

Webhook-driven moderator for Facebook FanPage comments, with Telegram controls.

## What it does

- Receives Meta Page `feed` webhooks.
- Reads comments from configured FanPages.
- Detects comment language and replies in that language.
- Hides scam, casino ads, and configured stopwords.
- Handles emoji-only comments.
- Reports each action to Telegram.
- Keeps an action log and supports undo for reversible actions.

## Local setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

The local `.env` already contains the credentials provided for this workspace and is ignored by Git.

## Webhook URLs

Expose the app with an HTTPS tunnel or deploy it, then configure:

- Meta callback URL: `https://YOUR_DOMAIN/webhooks/meta`
- Telegram callback URL: `https://YOUR_DOMAIN/webhooks/telegram`

Set Telegram webhook:

```bash
python scripts/set_telegram_webhook.py https://YOUR_DOMAIN/webhooks/telegram
```

## Notes

- The default removal mode is reversible `hide`, not permanent delete.
- Permanent comment deletion is intentionally not the default because it cannot be undone.
- Removed FanPages are blocked locally so refresh does not silently re-enable them.
- Meta Page comment actions may require page-scoped access tokens for each FanPage. The refresh command stores page access tokens when Meta returns them.

