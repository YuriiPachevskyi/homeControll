"""homeControll add-ons for the Librus Synergia integration (HACS,
custom_components/librus_synergia). Kept in its own component so an
integration update never overwrites it - unlike librus/apply_local_patches.py,
nothing here edits upstream files; it only uses the integration's events
and its coordinator's public methods.

1. Telegram news (packages/librus.yaml, librus_news_notify): upstream fires
   librus_synergia_new_grade / _new_message / _new_announcement per item
   (seeded silently, remembered across restarts, held until HA has
   started). They are collected for a few seconds (one refresh fires them
   together) and re-fired as ONE `librus_news` event {grades, messages,
   notices}. For each new letter the full text is fetched (which marks it
   read in Librus - the user chose that) and its attachments are saved under
   /config/librus/attachments/<message id>/ (allowlist_external_dirs, not in
   git, kept two weeks) so Telegram can send them as documents. School
   notices get their full text from the loaded data (upstream's event cuts
   it at 500 characters). At most 10 of each per event.
2. Inline attachments: /api/librus_synergia/attachment/<message id>/<attachment id>
   on top of upstream's download view (that one has the device id in the
   path and forces a download). The letter reader card
   (www/librus-message-reader.js) signs it (auth/sign_path) and opens it in
   a new tab; the last 5 files stay in memory for an hour.

Enabled by `librus_hc:` in configuration.yaml.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any
from urllib.parse import quote

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.http import KEY_HASS
from homeassistant.helpers.typing import ConfigType

_LOGGER = logging.getLogger(__name__)

DOMAIN = "librus_hc"
LIBRUS = "librus_synergia"
CONFIG_SCHEMA = cv.empty_config_schema(DOMAIN)

EVENT_GRADE = f"{LIBRUS}_new_grade"
EVENT_MESSAGE = f"{LIBRUS}_new_message"
EVENT_NOTICE = f"{LIBRUS}_new_announcement"
COLLECT_SECONDS = 10
MAX_ITEMS = 10
MAX_TEXT = 3500
ATT_DIR = "/config/librus/attachments"
ATT_KEEP_DAYS = 14


def _coordinator(hass: HomeAssistant):
    entries = hass.config_entries.async_loaded_entries(LIBRUS)
    return entries[0].runtime_data if entries else None


def _cut(text: str | None) -> str:
    text = (text or "").replace("\r\n", "\n")
    return text[:MAX_TEXT].rstrip() + "…" if len(text) > MAX_TEXT else text


def _save_attachment(message_id: str, filename: str, body: bytes) -> str:
    folder = os.path.join(ATT_DIR, str(message_id))
    os.makedirs(folder, exist_ok=True)
    safe = "".join(ch if ch.isalnum() or ch in " ._-()" else "_" for ch in filename).strip() or "attachment"
    path = os.path.join(folder, safe)
    with open(path, "wb") as fh:
        fh.write(body)
    for root, _dirs, files in os.walk(ATT_DIR, topdown=False):
        for name in files:
            full = os.path.join(root, name)
            if time.time() - os.path.getmtime(full) > ATT_KEEP_DAYS * 86400:
                os.remove(full)
        if root != ATT_DIR and not os.listdir(root):
            os.rmdir(root)
    return path


class _News:
    """Collects upstream's per-item events into one `librus_news`."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.items: dict[str, list[dict[str, Any]]] = {"grades": [], "messages": [], "notices": []}
        self._unsub = None

    @callback
    def add(self, event: Event) -> None:
        kind = {EVENT_GRADE: "grades", EVENT_MESSAGE: "messages", EVENT_NOTICE: "notices"}[event.event_type]
        self.items[kind].append(dict(event.data))
        if self._unsub is None:
            self._unsub = async_call_later(self.hass, COLLECT_SECONDS, self._flush)

    @callback
    def _flush(self, _now) -> None:
        self._unsub = None
        items, self.items = self.items, {"grades": [], "messages": [], "notices": []}
        self.hass.async_create_background_task(self._announce(items), "librus_hc news")

    async def _announce(self, items: dict[str, list[dict[str, Any]]]) -> None:
        coordinator = _coordinator(self.hass)
        data = getattr(coordinator, "data", None)
        grades = [
            {"subject": g.get("subject") or "?",
             "value": " · ".join(str(x) for x in (g.get("value"), g.get("skill")) if x),
             "date": str(g.get("date") or "")[:16]}
            for g in items["grades"][:MAX_ITEMS]
        ]
        messages = []
        for m in items["messages"][:MAX_ITEMS]:
            messages.append(await self._message(coordinator, data, m))
        notices = []
        known = {str(n.id): n for n in (getattr(data, "school_notices", None) or [])}
        for n in items["notices"][:MAX_ITEMS]:
            full = known.get(str(n.get("id")))
            notices.append({
                "subject": n.get("subject"),
                "content": _cut(full.content if full else n.get("content")),
                "start_date": getattr(full, "start_date", None),
                "end_date": getattr(full, "end_date", None),
            })
        self.hass.bus.async_fire("librus_news", {"grades": grades, "messages": messages, "notices": notices})

    async def _message(self, coordinator, data, m: dict[str, Any]) -> dict[str, Any]:
        message_id = str(m.get("id"))
        mailbox = m.get("mailbox") or "inbox"
        preview = None
        for attr in ("messages", "substitution_messages", "alert_messages", "justification_messages"):
            for msg in getattr(data, attr, None) or []:
                if str(msg.id) == message_id:
                    preview = msg.content
        item = {"sender": m.get("sender"), "topic": m.get("topic"), "content": preview or "",
                "files": [], "mailbox": mailbox}
        if coordinator is None:
            return item
        try:
            from librus_synergia.parsers import decode_message_content

            raw = await coordinator.async_fetch_message(mailbox, message_id)
            detail = (raw or {}).get("data") or {}
            item["content"] = decode_message_content(detail.get("Message", "")) or item["content"]
            for att in detail.get("attachments") or []:
                if not isinstance(att, dict) or att.get("id") is None:
                    continue
                name = att.get("filename") or f"attachment-{att['id']}"
                try:
                    file = await coordinator.async_download_attachment(str(att["id"]), message_id)
                    item["files"].append(await self.hass.async_add_executor_job(
                        _save_attachment, message_id, name, file.content))
                except Exception as err:  # one bad file must not drop the letter
                    _LOGGER.warning("Librus news: attachment %s of message %s not downloaded: %s",
                                    name, message_id, err)
        except Exception as err:
            _LOGGER.warning("Librus news: message %s not opened (%s) - sending the preview", message_id, err)
        item["content"] = _cut(item["content"])
        return item


_ATT_CACHE: dict = {}


class _AttachmentView(HomeAssistantView):
    url = "/api/librus_synergia/attachment/{message_id}/{attachment_id}"
    name = "api:librus_synergia:attachment_inline"
    requires_auth = True

    async def get(self, request, message_id: str, attachment_id: str):
        if not (message_id.isdigit() and attachment_id.isdigit()):
            return web.Response(status=400)
        coordinator = _coordinator(request.app[KEY_HASS])
        if coordinator is None:
            return web.Response(status=503, text="Librus is not loaded")
        key = (message_id, attachment_id)
        hit = _ATT_CACHE.get(key)
        if hit is None or time.time() - hit[0] > 3600:
            try:
                file = await coordinator.async_download_attachment(attachment_id, message_id)
            except Exception as err:
                _LOGGER.warning("Librus attachment %s/%s: %s", message_id, attachment_id, err)
                return web.Response(status=502, text="Could not download the attachment from Librus")
            hit = (time.time(), file.content,
                   (file.content_type or "application/octet-stream").split(";")[0].strip(),
                   file.filename or f"attachment-{attachment_id}")
            _ATT_CACHE[key] = hit
            for old in sorted(_ATT_CACHE, key=lambda k: _ATT_CACHE[k][0])[:-5]:
                del _ATT_CACHE[old]
        _, body, ctype, filename = hit
        return web.Response(body=body, content_type=ctype, headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(filename)}",
            "Cache-Control": "private, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        })


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    hass.http.register_view(_AttachmentView())
    news = _News(hass)
    for event_type in (EVENT_GRADE, EVENT_MESSAGE, EVENT_NOTICE):
        hass.bus.async_listen(event_type, news.add)
    return True
