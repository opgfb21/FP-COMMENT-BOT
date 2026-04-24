from __future__ import annotations

import asyncio
import html
import json
from typing import Any

from app.config import Settings
from app.meta_client import MetaApiError, MetaClient
from app.moderation import decide_comment
from app.storage import Storage
from app.telegram_bot import TelegramBot


class CommentAgent:
    def __init__(self, *, settings: Settings, storage: Storage, meta: MetaClient, telegram: TelegramBot):
        self.settings = settings
        self.storage = storage
        self.meta = meta
        self.telegram = telegram
        self.queue: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue()
        self.worker_task: asyncio.Task[None] | None = None

    def start_worker(self) -> None:
        if self.worker_task is None or self.worker_task.done():
            self.worker_task = asyncio.create_task(self._worker())

    async def stop_worker(self) -> None:
        if self.worker_task and not self.worker_task.done():
            self.worker_task.cancel()
            try:
                await self.worker_task
            except asyncio.CancelledError:
                pass

    async def enqueue_meta_payload(self, payload: dict[str, Any]) -> int:
        count = 0
        for entry in payload.get("entry", []):
            page_id = str(entry.get("id") or "")
            for change in entry.get("changes", []):
                field = str(change.get("field") or "")
                value = change.get("value") or {}
                comment_id = value.get("comment_id")
                post_id = value.get("post_id")
                verb = value.get("verb")
                event_id = self.storage.create_event(
                    page_id=page_id or None,
                    post_id=str(post_id) if post_id else None,
                    comment_id=str(comment_id) if comment_id else None,
                    verb=str(verb) if verb else None,
                    field=field,
                    payload={"entry": entry, "change": change},
                )
                await self.queue.put((event_id, {"page_id": page_id, "change": change}))
                count += 1
        return count

    async def _worker(self) -> None:
        while True:
            event_id, event = await self.queue.get()
            try:
                await self.process_event(event_id, event)
            except Exception as exc:
                self.storage.update_event(event_id, status="failed", error=str(exc))
                await self.telegram.notify_admins(f"⚠️ Event <code>{event_id}</code> failed: {html.escape(str(exc))}")
            finally:
                self.queue.task_done()

    async def process_event(self, event_id: str, event: dict[str, Any]) -> None:
        change = event["change"]
        field = change.get("field")
        value = change.get("value") or {}
        page_id = str(event.get("page_id") or value.get("page_id") or "")
        comment_id = value.get("comment_id")
        post_id = value.get("post_id")
        verb = value.get("verb")

        if field != "feed" or not comment_id:
            self.storage.create_action(
                event_id=event_id,
                action_type="ignore",
                status="success",
                reversible=False,
                page_id=page_id,
                post_id=str(post_id) if post_id else None,
                comment_id=str(comment_id) if comment_id else None,
                reason="non_comment_webhook",
                raw_payload=event,
            )
            self.storage.update_event(event_id, status="ignored")
            return

        if verb and verb not in {"add", "edit", "edited", "update"}:
            self.storage.create_action(
                event_id=event_id,
                action_type="ignore",
                status="success",
                reversible=False,
                page_id=page_id,
                post_id=str(post_id) if post_id else None,
                comment_id=str(comment_id),
                reason=f"unsupported_verb:{verb}",
                raw_payload=event,
            )
            self.storage.update_event(event_id, status="ignored")
            return

        page = self.storage.get_fan_page(page_id)
        if page is None or not page["enabled"]:
            self.storage.create_action(
                event_id=event_id,
                action_type="ignore",
                status="success",
                reversible=False,
                page_id=page_id,
                post_id=str(post_id) if post_id else None,
                comment_id=str(comment_id),
                reason="fanpage_not_enabled",
                raw_payload=event,
            )
            self.storage.update_event(event_id, status="ignored")
            return

        if not self.storage.is_running():
            self.storage.create_action(
                event_id=event_id,
                action_type="queued_noop",
                status="success",
                reversible=False,
                page_id=page_id,
                post_id=str(post_id) if post_id else None,
                comment_id=str(comment_id),
                reason="agent_stopped",
                raw_payload=event,
            )
            self.storage.update_event(event_id, status="paused")
            return

        token = page["access_token"] or self.storage.get_system_token()
        comment = await self.meta.get_comment(str(comment_id), token)
        author = comment.get("from") or {}
        if str(author.get("id") or "") == page_id:
            self.storage.create_action(
                event_id=event_id,
                action_type="ignore",
                status="success",
                reversible=False,
                page_id=page_id,
                post_id=str(post_id) if post_id else None,
                comment_id=str(comment_id),
                reason="own_page_comment",
                raw_payload=comment,
            )
            self.storage.update_event(event_id, status="ignored")
            return

        text = str(comment.get("message") or value.get("message") or "")
        decision = decide_comment(
            text,
            user_stopwords=self.storage.get_json("user_stopwords", []),
            user_allowed_words=self.storage.get_json("user_allowed_words", []),
            default_language=self.settings.default_language,
        )
        self.storage.save_comment(comment, page_id=page_id, post_id=str(post_id) if post_id else None, language=decision.language)

        if decision.action == "hide":
            await self._hide_comment(event_id, page_id, str(post_id) if post_id else None, str(comment_id), token, text, decision)
        elif decision.action == "reply" and decision.reply_text:
            await self._reply_comment(event_id, page_id, str(post_id) if post_id else None, str(comment_id), token, text, decision)
        else:
            action_id = self.storage.create_action(
                event_id=event_id,
                action_type="ignore",
                status="success",
                reversible=False,
                page_id=page_id,
                post_id=str(post_id) if post_id else None,
                comment_id=str(comment_id),
                language=decision.language,
                reason=decision.reason,
                confidence=decision.confidence,
                comment_text=text,
                raw_payload=comment,
            )
            await self.telegram.notify_admins(
                f"👀 Ignored comment <code>{action_id}</code>\n"
                f"Reason: <b>{html.escape(decision.reason)}</b>\n"
                f"Text: {html.escape(text[:300])}"
            )
        self.storage.update_event(event_id, status="processed")

    async def _hide_comment(self, event_id: str, page_id: str, post_id: str | None, comment_id: str, token: str, text: str, decision: Any) -> None:
        await self.meta.hide_comment(comment_id, token, hidden=True)
        action_id = self.storage.create_action(
            event_id=event_id,
            action_type="hide_comment",
            status="success",
            reversible=True,
            page_id=page_id,
            post_id=post_id,
            comment_id=comment_id,
            language=decision.language,
            reason=decision.reason,
            confidence=decision.confidence,
            comment_text=text,
        )
        await self.telegram.notify_admins(
            f"🗑️ Hidden comment <code>{action_id}</code>\n"
            f"Language: <b>{html.escape(decision.language)}</b>\n"
            f"Reason: <b>{html.escape(decision.reason)}</b>\n"
            f"Comment: {html.escape(text[:300])}"
        )

    async def _reply_comment(self, event_id: str, page_id: str, post_id: str | None, comment_id: str, token: str, text: str, decision: Any) -> None:
        payload = await self.meta.reply_to_comment(comment_id, token, decision.reply_text)
        reply_id = str(payload.get("id") or "")
        action_id = self.storage.create_action(
            event_id=event_id,
            action_type="reply_comment",
            status="success",
            reversible=bool(reply_id),
            page_id=page_id,
            post_id=post_id,
            comment_id=comment_id,
            reply_comment_id=reply_id or None,
            language=decision.language,
            reason=decision.reason,
            confidence=decision.confidence,
            comment_text=text,
            response_text=decision.reply_text,
            raw_payload=payload,
        )
        await self.telegram.notify_admins(
            f"✅ Replied to comment <code>{action_id}</code>\n"
            f"Language: <b>{html.escape(decision.language)}</b>\n"
            f"Reply: {html.escape(decision.reply_text)}\n"
            f"Comment: {html.escape(text[:300])}"
        )

    async def refresh_fan_pages(self) -> tuple[int, list[str]]:
        token = self.storage.get_system_token()
        errors: list[str] = []
        pages = await self.meta.refresh_pages(token, business_id=self.settings.meta_business_id)
        count = 0
        for page in pages:
            self.storage.upsert_fan_page(page)
            count += 1
            page_id = str(page.get("id"))
            page_token = page.get("access_token") or token
            try:
                await self.meta.subscribe_page(page_id, page_token, fields="feed")
                self.storage.mark_page_subscribed(page_id, True)
            except MetaApiError as exc:
                errors.append(f"{page.get('name') or page_id}: {exc}")
                self.storage.mark_page_subscribed(page_id, False)
        return count, errors

    async def undo_action(self, action_id: str) -> str:
        action = self.storage.get_action(action_id)
        if action is None:
            return f"⚠️ Action <code>{html.escape(action_id)}</code> not found."
        if action["undone_at"]:
            return f"↩️ Action <code>{html.escape(action_id)}</code> is already undone."
        if not action["reversible"]:
            return f"🚫 Action <code>{html.escape(action_id)}</code> is not reversible."

        page_id = action["page_id"]
        page = self.storage.get_fan_page(str(page_id)) if page_id else None
        token = (page["access_token"] if page and page["access_token"] else None) or self.storage.get_system_token()

        try:
            if action["action_type"] == "hide_comment":
                await self.meta.hide_comment(str(action["comment_id"]), token, hidden=False)
                self.storage.mark_action_undone(action_id, status="success")
                return f"↩️ Comment unhidden for action <code>{html.escape(action_id)}</code>."
            if action["action_type"] == "reply_comment" and action["reply_comment_id"]:
                await self.meta.delete_comment(str(action["reply_comment_id"]), token)
                self.storage.mark_action_undone(action_id, status="success")
                return f"↩️ Bot reply deleted for action <code>{html.escape(action_id)}</code>."
            self.storage.mark_action_undone(action_id, status="failed", error="unknown reversible action")
            return f"⚠️ Cannot undo action type <b>{html.escape(action['action_type'])}</b>."
        except Exception as exc:
            self.storage.mark_action_undone(action_id, status="failed", error=str(exc))
            return f"⚠️ Undo failed for <code>{html.escape(action_id)}</code>: {html.escape(str(exc))}"

    async def replay_payload(self, payload_json: str) -> int:
        payload = json.loads(payload_json)
        return await self.enqueue_meta_payload(payload)
