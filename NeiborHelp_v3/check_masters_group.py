#!/usr/bin/env python3
"""Check Telegram group/forum status and the bot's topic-management permission.

Loads credentials from ~/.env and never prints the bot token.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
import telebot

load_dotenv(Path.home() / ".env")
token = os.getenv("BOT_TOKEN")
group_raw = os.getenv("MASTERS_GROUP_ID")
if not token or not group_raw:
    print("Не найдены BOT_TOKEN или MASTERS_GROUP_ID в ~/.env")
    sys.exit(2)

try:
    group_id = int(group_raw)
except ValueError:
    print("MASTERS_GROUP_ID должен быть числовым ID Telegram-группы, обычно -100…")
    sys.exit(2)

try:
    bot = telebot.TeleBot(token)
    me = bot.get_me()
    chat = bot.get_chat(group_id)
    member = bot.get_chat_member(group_id, me.id)
except Exception as exc:
    # Do not print raw API exceptions: some HTTP errors can contain request URLs.
    print(f"Telegram API check failed ({type(exc).__name__}).")
    print("Проверьте BOT_TOKEN, MASTERS_GROUP_ID, связь бота с группой и доступ к Telegram API.")
    sys.exit(1)

status = getattr(member, "status", "unknown")
can_manage_topics = status == "creator" or bool(getattr(member, "can_manage_topics", False))
print(f"Группа: {getattr(chat, 'title', '(без названия)')}")
print(f"Group ID: {group_id}")
print(f"Тип: {getattr(chat, 'type', 'unknown')}")
print(f"Forum topics включены: {'да' if getattr(chat, 'is_forum', False) else 'нет'}")
print(f"Бот: @{getattr(me, 'username', None) or '(username не задан)'}")
print(f"Статус бота в группе: {status}")
print(f"Право «Управление темами»: {'да' if can_manage_topics else 'НЕТ'}")
if status not in ("administrator", "creator"):
    print("Нужно назначить бота администратором группы.")
if getattr(chat, "is_forum", False) and not can_manage_topics and status != "creator":
    print("Для создания и переименования форум-тем выдайте боту право «Управление темами».")
if not getattr(chat, "is_forum", False):
    print("Включите режим форума в настройках группы, если нужны отдельные темы категорий.")
if not getattr(chat, "is_forum", False) or not can_manage_topics:
    sys.exit(3)
