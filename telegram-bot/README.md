# TA'LIM NAZORATI Telegram bot

Telegram bot for distributing the TA'LIM NAZORATI Android app.

## Features
- APK upload/update through the owner's admin panel
- App description, features, photo/video gallery and announcements
- Broadcast messages and user statistics
- PostgreSQL stores Telegram file IDs, not APK binaries
- HTTP health endpoint at /health for Render

## Environment variables
- BOT_TOKEN — Telegram token from BotFather (secret; never commit it)
- ADMIN_IDS — comma-separated numeric Telegram user IDs
- DATABASE_URL — Render PostgreSQL Internal Database URL
- PORT — provided by Render

## Run locally
pip install -r requirements.txt
python main.py

## Render
Build: pip install -r telegram-bot/requirements.txt
Start: python telegram-bot/main.py
Health check path: /health
