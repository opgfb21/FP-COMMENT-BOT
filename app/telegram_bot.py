from __future__ import annotations

import html
from typing import Any, Protocol

import httpx

from app.storage import Storage


class AgentProtocol(Protocol):
    async def refresh_fan_pages(self) -> tuple[int, list[str]]: ...
    async def undo_action(self, action_id: str) -> str: ...


def redact_secret(secret: str, visible: int = 4) -> str:
    if len(secret) <= visible * 2:
        return "***"
    return f"{secret[:visible]}...{secret[-visible:]}"


class TelegramBot:
    def __init__(self, *, token: str, admin_ids: list[int], storage: Storage, secret_token: str = ""):
        self.token = token
        self.admin_ids = set(admin_ids)
        self.storage = storage
        self.secret_token = secret_token
        self.base_url = f"https://api.telegram.org/bot{token}"
        self.agent: AgentProtocol | None = None

    def bind_agent(self, agent: AgentProtocol) -> None:
        self.agent = agent

    def is_admin(self, user_id: int | None) -> bool:
        return user_id in self.admin_ids

    async def api(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(f"{self.base_url}/{method}", json=payload)
        data = response.json()
        if response.status_code >= 400 or not data.get("ok", False):
            raise RuntimeError(data.get("description") or f"Telegram API error {response.status_code}")
        return data

    async def send_message(self, chat_id: int, text: str, reply_markup: dict[str, Any] | None = None) -> None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        await self.api("sendMessage", payload)

    async def edit_message(self, chat_id: int, message_id: int, text: str, reply_markup: dict[str, Any] | None = None) -> None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        await self.api("editMessageText", payload)

    async def answer_callback(self, callback_id: str, text: str | None = None) -> None:
        payload: dict[str, Any] = {"callback_query_id": callback_id}
        if text:
            payload["text"] = text
        await self.api("answerCallbackQuery", payload)

    async def notify_admins(self, text: str) -> None:
        for admin_id in self.admin_ids:
            try:
                await self.send_message(admin_id, text)
            except Exception:
                pass

    def main_menu(self) -> dict[str, Any]:
        return {
            "inline_keyboard": [
                [{"text": "📄 FanPage List", "callback_data": "fanpages:list"}],
                [{"text": "🧾 Action Log", "callback_data": "actions:list"}],
                [
                    {"text": "▶️ Start", "callback_data": "agent:start"},
                    {"text": "⏸ Stop", "callback_data": "agent:stop"},
                    {"text": "📡 Status", "callback_data": "agent:status"},
                ],
                [{"text": "⚙️ Settings", "callback_data": "settings:menu"}],
            ]
        }

    def back_menu(self) -> dict[str, Any]:
        return {"inline_keyboard": [[{"text": "⬅️ Back", "callback_data": "menu:home"}]]}

    async def handle_update(self, update: dict[str, Any]) -> None:
        if "callback_query" in update:
            await self.handle_callback(update["callback_query"])
            return
        message = update.get("message") or update.get("edited_message")
        if message:
            await self.handle_message(message)

    async def handle_message(self, message: dict[str, Any]) -> None:
        user_id = message.get("from", {}).get("id")
        chat_id = message.get("chat", {}).get("id")
        text = str(message.get("text") or "").strip()
        if chat_id is None:
            return
        if not self.is_admin(user_id):
            await self.send_message(chat_id, "⛔ Access denied.")
            return

        session = self.storage.get_session(int(user_id))
        pending = session["pending_action"] if session else None
        if pending:
            await self.complete_pending(int(user_id), chat_id, pending, text)
            return

        if text.startswith("/start") or text.lower() in {"menu", "start"}:
            await self.send_message(chat_id, "🤖 Agent control menu", self.main_menu())
        else:
            await self.send_message(chat_id, "Choose an action from the menu 👇", self.main_menu())

    async def complete_pending(self, user_id: int, chat_id: int, pending: str, text: str) -> None:
        if pending == "settings:token":
            self.storage.set_kv("system_user_access_token", text)
            self.storage.set_session(user_id, None)
            await self.send_message(chat_id, f"🔐 System User Token updated: <code>{redact_secret(text)}</code>", self.main_menu())
            return
        if pending == "settings:stopwords":
            words = parse_words(text)
            self.storage.set_json("user_stopwords", words)
            self.storage.set_session(user_id, None)
            await self.send_message(chat_id, f"🧹 Stopwords saved: <b>{len(words)}</b>", self.main_menu())
            return
        if pending == "settings:allowed":
            words = parse_words(text)
            self.storage.set_json("user_allowed_words", words)
            self.storage.set_session(user_id, None)
            await self.send_message(chat_id, f"🟢 Allowed words saved: <b>{len(words)}</b>", self.main_menu())
            return
        if pending == "fanpages:remove":
            self.storage.block_fan_page(text)
            self.storage.set_session(user_id, None)
            await self.send_message(chat_id, f"🗑️ FanPage <code>{html.escape(text)}</code> removed and blocked locally.", self.main_menu())
            return
        if pending == "actions:undo":
            result = await self._undo(text)
            self.storage.set_session(user_id, None)
            await self.send_message(chat_id, result, self.main_menu())

    async def handle_callback(self, callback: dict[str, Any]) -> None:
        user_id = callback.get("from", {}).get("id")
        message = callback.get("message") or {}
        chat_id = message.get("chat", {}).get("id")
        message_id = message.get("message_id")
        data = str(callback.get("data") or "")
        callback_id = callback.get("id")
        if callback_id:
            await self.answer_callback(callback_id)
        if chat_id is None or message_id is None:
            return
        if not self.is_admin(user_id):
            await self.send_message(chat_id, "⛔ Access denied.")
            return

        if data == "menu:home":
            await self.edit_message(chat_id, message_id, "🤖 Agent control menu", self.main_menu())
        elif data == "agent:start":
            self.storage.set_running(True)
            await self.edit_message(chat_id, message_id, "▶️ Agent started. New comments will be processed.", self.main_menu())
        elif data == "agent:stop":
            self.storage.set_running(False)
            await self.edit_message(chat_id, message_id, "⏸ Agent stopped. Webhooks will still be logged.", self.main_menu())
        elif data == "agent:status":
            await self.edit_message(chat_id, message_id, self.format_status(), self.main_menu())
        elif data == "fanpages:list":
            await self.edit_message(chat_id, message_id, self.format_fanpages(), self.fanpages_menu())
        elif data == "fanpages:refresh":
            count, errors = await self._refresh_pages()
            details = f"🔄 FanPages refreshed: <b>{count}</b>"
            if errors:
                details += "\n\n⚠️ " + "\n".join(html.escape(item) for item in errors)
            await self.edit_message(chat_id, message_id, details + "\n\n" + self.format_fanpages(), self.fanpages_menu())
        elif data == "fanpages:remove_prompt":
            self.storage.set_session(int(user_id), "fanpages:remove")
            await self.edit_message(chat_id, message_id, "Send FanPage ID to remove 🗑️", self.back_menu())
        elif data == "actions:list":
            await self.edit_message(chat_id, message_id, self.format_actions(), self.actions_menu())
        elif data == "actions:undo_prompt":
            self.storage.set_session(int(user_id), "actions:undo")
            await self.edit_message(chat_id, message_id, "Send Action ID to undo ↩️", self.back_menu())
        elif data.startswith("actions:undo:"):
            result = await self._undo(data.split(":", 2)[2])
            await self.edit_message(chat_id, message_id, result, self.main_menu())
        elif data == "settings:menu":
            await self.edit_message(chat_id, message_id, self.format_settings(), self.settings_menu())
        elif data == "settings:token":
            self.storage.set_session(int(user_id), "settings:token")
            await self.edit_message(chat_id, message_id, "Send new System User Token 🔐", self.back_menu())
        elif data == "settings:stopwords":
            self.storage.set_session(int(user_id), "settings:stopwords")
            await self.edit_message(chat_id, message_id, "Send stopwords separated by commas or new lines 🧹", self.back_menu())
        elif data == "settings:allowed":
            self.storage.set_session(int(user_id), "settings:allowed")
            await self.edit_message(chat_id, message_id, "Send allowed words separated by commas or new lines 🟢", self.back_menu())

    def fanpages_menu(self) -> dict[str, Any]:
        return {
            "inline_keyboard": [
                [{"text": "🔄 Refresh", "callback_data": "fanpages:refresh"}],
                [{"text": "🗑️ Remove by ID", "callback_data": "fanpages:remove_prompt"}],
                [{"text": "⬅️ Back", "callback_data": "menu:home"}],
            ]
        }

    def actions_menu(self) -> dict[str, Any]:
        rows = [[{"text": "↩️ Undo by ID", "callback_data": "actions:undo_prompt"}]]
        for action in self.storage.list_actions(limit=5):
            if action["reversible"] and not action["undone_at"]:
                rows.append([{"text": f"↩️ Undo {action['action_id']}", "callback_data": f"actions:undo:{action['action_id']}"}])
        rows.append([{"text": "⬅️ Back", "callback_data": "menu:home"}])
        return {"inline_keyboard": rows}

    def settings_menu(self) -> dict[str, Any]:
        return {
            "inline_keyboard": [
                [{"text": "🔐 Change System User Token", "callback_data": "settings:token"}],
                [{"text": "🧹 Users Stopwords List", "callback_data": "settings:stopwords"}],
                [{"text": "🟢 Users Allowed List", "callback_data": "settings:allowed"}],
                [{"text": "⬅️ Back", "callback_data": "menu:home"}],
            ]
        }

    def format_status(self) -> str:
        pages = self.storage.list_fan_pages(enabled_only=True)
        actions = self.storage.list_actions(limit=1)
        running = "running ▶️" if self.storage.is_running() else "stopped ⏸"
        last_action = actions[0]["created_at"] if actions else "no actions yet"
        return (
            f"📡 Status: <b>{running}</b>\n"
            f"📄 Active FanPages: <b>{len(pages)}</b>\n"
            f"🧾 Last action: <code>{html.escape(str(last_action))}</code>"
        )

    def format_fanpages(self) -> str:
        pages = self.storage.list_fan_pages()
        if not pages:
            return "📄 No FanPages loaded yet. Press Refresh."
        lines = ["📄 <b>FanPages</b>"]
        for page in pages[:30]:
            status = "✅" if page["enabled"] else "⏸"
            subscribed = "🔔" if page["subscribed"] else "🔕"
            lines.append(f"{status} {subscribed} <b>{html.escape(page['name'])}</b>\n<code>{html.escape(page['page_id'])}</code>")
        return "\n\n".join(lines)

    def format_actions(self) -> str:
        actions = self.storage.list_actions(limit=10)
        if not actions:
            return "🧾 Action log is empty."
        lines = ["🧾 <b>Action Log</b>"]
        for action in actions:
            undo = "↩️ undone" if action["undone_at"] else ("undoable" if action["reversible"] else "final")
            lines.append(
                "\n".join(
                    [
                        f"<code>{action['action_id']}</code> {action['action_type']} ({html.escape(action['status'])})",
                        f"Comment: <code>{html.escape(str(action['comment_id'] or '-'))}</code>",
                        f"Reason: {html.escape(str(action['reason'] or '-'))}",
                        f"State: {undo}",
                    ]
                )
            )
        return "\n\n".join(lines)

    def format_settings(self) -> str:
        stopwords = self.storage.get_json("user_stopwords", [])
        allowed = self.storage.get_json("user_allowed_words", [])
        token = self.storage.get_system_token()
        return (
            "⚙️ <b>Settings</b>\n"
            f"🔐 System User Token: <code>{redact_secret(token)}</code>\n"
            f"🧹 Stopwords: <b>{len(stopwords)}</b>\n"
            f"🟢 Allowed words: <b>{len(allowed)}</b>\n"
            "🗑️ Delete mode: <b>hide</b>"
        )

    async def _refresh_pages(self) -> tuple[int, list[str]]:
        if self.agent is None:
            return 0, ["Agent is not ready"]
        return await self.agent.refresh_fan_pages()

    async def _undo(self, action_id: str) -> str:
        if self.agent is None:
            return "⚠️ Agent is not ready."
        try:
            return await self.agent.undo_action(action_id.strip())
        except Exception as exc:
            return f"⚠️ Undo failed: {html.escape(str(exc))}"


def parse_words(text: str) -> list[str]:
    chunks = []
    for line in text.splitlines():
        chunks.extend(line.split(","))
    return [item.strip() for item in chunks if item.strip()]

