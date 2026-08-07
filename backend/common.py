import asyncio
import base64
import hashlib
import json
import mimetypes
import random
import re
import shutil
import tempfile
import traceback
import weakref
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import aiohttp
from astrbot.api import logger, star
from astrbot.api.event import AstrMessageEvent
from astrbot.api.event import filter
from astrbot.api.event import MessageEventResult
from astrbot.api.message_components import Image, Plain
from astrbot.core.agent.message import TextPart
from astrbot.core.config.astrbot_config import AstrBotConfig
from quart import Response, jsonify, request, send_file


PLUGIN_NAME = "astrbot_plugin_smart_imagechat_hub"
PLUGIN_VERSION = "v2.9.2"
SKIP_PROACTIVE_EMOJI_EXTRA_KEY = "smart_imagesender_skip_proactive_emoji"
PENDING_PROACTIVE_EMOJI_EXTRA_KEY = "smart_imagesender_pending_proactive_emoji"
PROACTIVE_EMOJI_DECISION_EXTRA_KEY = "smart_imagesender_proactive_emoji_decision"
PENDING_MEME_COMBAT_IMAGE_EXTRA_KEY = "smart_imagesender_pending_meme_combat_image"
USER_SEARCH_EXPLICIT_WAKE_EXTRA_KEY = "smart_imagesender_explicit_user_search_wake"
USER_SEARCH_CONFIG_KEY = "user_search_flow"
AUTO_COLLECTION_CONFIG_KEY = "auto_image_collection"
SCHEDULED_BACKUP_CONFIG_KEY = "scheduled_backup"
MODEL_FALLBACK_CONFIG_KEY = "model_fallback_options"
PAGE_LIBRARY_DEFAULT_VIEW_MODE_CONFIG_KEY = "page_library_default_view_mode"
LIBRARY_BUILDER_CONFIG_KEY = "library_builder"
IMAGE_FILES_CONFIG_KEY = "library_builder.image_files"
IMAGE_TAGS_CONFIG_KEY = "image_tags"
GLOBAL_TAGS_CONFIG_KEY = "library_builder.global_tags"
PROGRESS_LINK_CONFIG_KEY = "library_builder.empty_config_for_hint_only"
TAG_CATEGORY_CONFIG_KEY = "caption_tag_category_settings"
DEFAULT_CAPTION_PROVIDER_CONFIG_KEY = "default_image_caption_provider_id"
PROACTIVE_EMOJI_CONFIG_KEY = "proactive_emoji_reply"
MEME_COMBAT_CONFIG_KEY = "meme_combat"
LEGACY_IMAGE_TAGS_CONFIG_KEY = "manual_tags"
CAPTION_PROMPT_VERSION = 2
BACKUP_FORMAT_VERSION = 1
SCHEDULED_BACKUP_FOLDER = "scheduled_backups"
SUPPORTED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
IMAGE_CENTER_PAGE_NAME = "image-center-page"
PROGRESS_PAGE_PATH = f"/main/plugin-page/{PLUGIN_NAME}/{IMAGE_CENTER_PAGE_NAME}"
CONFIG_PAGE_PATH = f"/main/extension?open_config={PLUGIN_NAME}"
LIBRARY_WATCH_INTERVAL_SECONDS = 2.0
MANUAL_LIBRARY_SOURCE = "manual_upload"
COLLECTED_LIBRARY_SOURCE = "auto_collected"
EXTERNAL_LIBRARY_SOURCE = "external_imported"
IMAGEBED_LIBRARY_SOURCE = "imagebed_imported"
PENDING_COLLECTION_FOLDER = "auto_collection/pending_pool"
COLLECTED_COLLECTION_FOLDER = "auto_collection/solidified_library"
EXTERNAL_IMPORT_FOLDER = "external_import/imported_library"
IMAGEBED_IMPORT_CONFIG_KEY = "imagebed_import"
IMAGEBED_IMPORT_PENDING_FOLDER = "imagebed_import/pending_pool"
IMAGEBED_IMPORT_LIBRARY_FOLDER = "imagebed_import/imported_library"
IMAGEBED_IMPORT_THUMBNAIL_FOLDER = "imagebed_import/thumbnails"
AUTO_COLLECTION_POOL_FILENAME = "auto_collection_pool.json"
AUTO_COLLECTION_DISCARDED_FILENAME = "auto_collection_discarded.json"
AUTO_ACCEPT_FILTER_DEFAULT_PROMPT = (
    "你是图片图库入库审核助手。请判断这张图片是否适合加入\"表情包斗图图库\"。\n"
    "如果图片符合以下任何一种\"跳过\"情况，请输出 {\"skip\": true, \"reason\": \"简要说明\"}：\n"
    "1. 图片中包含任何可识别的二维码/条形码，例如：收款码、付款码（微信、支付宝等）、加群码、"
    "邀请码、小程序码、红包码、名片码、商品码、登录码、防伪码等；即使二维码较小或位于图片角落也必须识别并跳过；\n"
    "2. 图片不是表情包/梗图，而是普通内容，例如：风景照、人物自拍或合照、证件照、美食实物照、"
    "商品图、影视截图、新闻或资料页面、纯文字公告；\n"
    "3. 图片是用户截图，例如：手机或电脑屏幕截图、聊天记录截图、朋友圈/微博截图、网页截图、"
    "系统设置或应用界面截图、长截图等；\n"
    "4. 图片为纯色、空白、加载失败占位图或明显损坏的低质量图片。\n"
    "只有真正适合斗图/表情包使用的图片才输出 {\"skip\": false, \"reason\": \"简要说明\"}，"
    "例如：搞笑表情包、梗图、二次元或真人改图、带趣味文字的表情、可用于回应的有趣图片。\n"
    "注意：\n"
    "- 判断依据必须来自图片本身，不要猜测；\n"
    "- 只要图中出现可识别的二维码，即使主体是表情包改图，仍然要跳过；\n"
    "- 只输出一个 JSON 对象，不要输出解释或 Markdown。"
)
LEGACY_AUTO_ACCEPT_FILTER_PROMPT = (
    "你是图片图库入库审核助手。请判断这张图片是否适合加入\"表情包斗图图库\"。\n"
    "如果图片符合以下任何一种\"跳过\"情况，请输出 {\"skip\": true, \"reason\": \"简要说明\"}：\n"
    "1. 图片中包含二维码、条形码、小程序码、收款码、加群码、邀请码、防伪码等可识别的码；\n"
    "2. 图片不是表情包/梗图，而是普通内容，例如：风景照、人物自拍或合照、证件照、美食实物照、"
    "商品图、影视截图、新闻或资料页面、纯文字公告；\n"
    "3. 图片是用户截图，例如：手机或电脑屏幕截图、聊天记录截图、朋友圈/微博截图、网页截图、"
    "系统设置或应用界面截图、长截图等；\n"
    "4. 图片为纯色、空白、加载失败占位图或明显损坏的低质量图片。\n"
    "只有真正适合斗图/表情包使用的图片才输出 {\"skip\": false, \"reason\": \"简要说明\"}，"
    "例如：搞笑表情包、梗图、二次元或真人改图、带趣味文字的表情、可用于回应的有趣图片。\n"
    "注意：\n"
    "- 判断依据必须来自图片本身，不要猜测；\n"
    "- 即使主体是表情包改图，只要图中出现可识别的二维码，仍然要跳过；\n"
    "- 只输出一个 JSON 对象，不要输出解释或 Markdown。"
)
AUTO_ACCEPT_REJECT_QR_KEYWORDS = (
    "二维码",
    "条形码",
    "收款码",
    "付款码",
    "收付款码",
    "支付码",
    "加群码",
    "群二维码",
    "进群码",
    "邀请码",
    "小程序码",
    "红包码",
    "名片码",
    "商品码",
    "登录码",
    "防伪码",
    "qrcode",
    "qr code",
    "qr",
    "barcode",
    "bar code",
    "wechatpay",
    "alipay",
)
AUTO_ACCEPT_REJECT_QR_NEGATIONS = (
    "没有",
    "无",
    "未检测到",
    "未发现",
    "未见",
    "不含",
    "不存在",
    "不是",
    "并非",
    "没",
    "no ",
    "not ",
    "without ",
    "don't",
    "doesn't",
)
EXTERNAL_IMPORT_STATE_FILENAME = "external_import_state.json"
EXTERNAL_IMPORT_THUMBNAIL_FOLDER = "external_import/thumbnails"
IMAGEBED_IMPORT_STATE_FILENAME = "imagebed_import_state.json"
IMAGEBED_IMPORT_DISCARDED_FILENAME = "imagebed_import_discarded.json"
_AUTO_COLLECTION_PLUGIN_REF: Any | None = None


class CaptionGenerationError(RuntimeError):
    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.detail = detail or message


def set_auto_collection_plugin(plugin: Any) -> None:
    global _AUTO_COLLECTION_PLUGIN_REF  # noqa: PLW0603
    _AUTO_COLLECTION_PLUGIN_REF = weakref.ref(plugin)


def clear_auto_collection_plugin(plugin: Any) -> None:
    global _AUTO_COLLECTION_PLUGIN_REF  # noqa: PLW0603
    plugin_ref = _AUTO_COLLECTION_PLUGIN_REF
    current = plugin_ref() if callable(plugin_ref) else None
    if current is plugin:
        _AUTO_COLLECTION_PLUGIN_REF = None


def get_auto_collection_plugin() -> Any | None:
    plugin_ref = _AUTO_COLLECTION_PLUGIN_REF
    return plugin_ref() if callable(plugin_ref) else None


def _qq_id_candidates(value: Any, *, split_composite: bool = True) -> set[str]:
    text = str(value or "").strip()
    if not text:
        return set()
    candidates = {text}
    digit_parts = re.findall(r"\d+", text)
    if text.isdigit() or split_composite or len(digit_parts) == 1:
        candidates.update(part for part in digit_parts if len(part) >= 5)
    return candidates


def _normalize_qq_id_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, str):
        items = re.split(r"[\n,，、;；\s]+", raw)
    else:
        items = [raw]

    qq_ids: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item or "").strip()
        if not text:
            continue
        candidates = re.findall(r"\d+", text) or [text]
        for candidate in candidates:
            qq_id = str(candidate or "").strip()
            if qq_id and qq_id not in seen:
                seen.add(qq_id)
                qq_ids.append(qq_id)
    return qq_ids


def _raw_sender_user_id(raw_message: Any) -> Any:
    if isinstance(raw_message, dict):
        if raw_message.get("user_id") is not None:
            return raw_message.get("user_id")
        if raw_message.get("sender_id") is not None:
            return raw_message.get("sender_id")
        sender = raw_message.get("sender")
        if isinstance(sender, dict):
            return sender.get("user_id") or sender.get("id")
    sender = getattr(raw_message, "sender", None)
    return getattr(sender, "user_id", None) or getattr(sender, "id", None)


def _event_sender_qq_candidates(event: AstrMessageEvent) -> set[str]:
    message_obj = getattr(event, "message_obj", None)
    sender = getattr(message_obj, "sender", None)
    raw_message = getattr(message_obj, "raw_message", None)

    authoritative: set[str] = set()
    for value in (
        getattr(sender, "user_id", None),
        getattr(sender, "id", None),
        _raw_sender_user_id(raw_message),
    ):
        authoritative.update(_qq_id_candidates(value))

    candidates = set(authoritative)
    sender_id = event.get_sender_id()
    candidates.update(
        _qq_id_candidates(sender_id, split_composite=not bool(authoritative))
    )
    return candidates


AUTO_COLLECTION_QUEUE_MAXSIZE = 24
AUTO_COLLECTION_IMAGE_CONVERT_TIMEOUT_SECONDS = 8
AUTO_COLLECTION_DOWNLOAD_CHUNK_BYTES = 64 * 1024
PROGRESS_PAGE_CONFIG_VALUE = (
    "/#/plugin-page/astrbot_plugin_smart_imagechat_hub/image-center-page"
)
TAG_CATEGORY_PRESETS = {
    "image_type": "图像类别",
    "person_features": "人物特征",
    "body_shape": "身材",
    "emotion": "情绪",
    "action": "动作",
    "image_text": "图片中的文本",
}
TAG_CATEGORY_LABEL_TO_KEY = {
    label: key for key, label in TAG_CATEGORY_PRESETS.items()
}
SEARCH_CANDIDATE_LIMIT = 16
SEARCH_SELECTION_POOL_SIZE = 3
WAKE_FILTER_IMAGE_REQUEST_HINTS = (
    "表情包",
    "表情",
    "照片",
    "图片",
    "美图",
    "梗图",
    "头像",
    "壁纸",
    "图",
)
SEARCH_QUERY_STOPWORDS = {
    "来",
    "来点",
    "来个",
    "来一张",
    "来几张",
    "给我",
    "帮我",
    "看看",
    "看看吧",
    "有",
    "有没有",
    "吗",
    "嘛",
    "呢",
    "啊",
    "呀",
    "吧",
    "呗",
    "请",
    "求",
    "找",
    "找找",
    "发",
    "发个",
    "发一张",
    "一张",
    "一张图",
    "一张照片",
    "一张表情包",
    "一张美图",
    "图片",
    "照片",
    "表情包",
    "美图",
    "图",
    "图像",
    "这个",
    "那个",
    "这种",
    "那种",
    "一些",
    "一点",
    "一点点",
    "一下",
    "都行",
    "可以",
    "想要",
    "我要",
    "我想",
    "请给",
    "整点",
    "安排",
    "搞点",
    "点",
    "张",
    "个",
}


def _is_explicit_user_search_wake(event: AstrMessageEvent) -> bool:
    return bool(
        event.get_extra(USER_SEARCH_EXPLICIT_WAKE_EXTRA_KEY, False)
        or event.is_private_chat()
        or event.is_at_or_wake_command
    )


def _message_has_config_wake_prefix(
    event: AstrMessageEvent,
    cfg: AstrBotConfig,
) -> bool:
    message = (event.get_message_str() or "").strip()
    if not message:
        return False
    cfg_get = getattr(cfg, "get", None)
    raw_prefixes = cfg_get("wake_prefix", []) if callable(cfg_get) else []
    if isinstance(raw_prefixes, str):
        raw_prefixes = [raw_prefixes]
    if not isinstance(raw_prefixes, list):
        return False

    for raw_prefix in raw_prefixes:
        wake_prefix = str(raw_prefix or "").strip()
        if not wake_prefix:
            continue
        if message.startswith(wake_prefix):
            return True
        if len(wake_prefix) < 2:
            continue
        if not re.search(r"[A-Za-z0-9_\u4e00-\u9fff]", wake_prefix):
            continue
        if re.fullmatch(r"[A-Za-z0-9_]+", wake_prefix):
            pattern = rf"(?<![A-Za-z0-9_]){re.escape(wake_prefix)}(?![A-Za-z0-9_])"
            if re.search(pattern, message, re.I):
                return True
        elif wake_prefix in message:
            return True
    return False


def _message_has_image_request_hint(event: AstrMessageEvent) -> bool:
    message = (event.get_message_str() or "").strip()
    return any(hint in message for hint in WAKE_FILTER_IMAGE_REQUEST_HINTS)


class WakeImageRequestFilter(filter.CustomFilter):
    """Only activate the plugin when this is a wake event."""

    def filter(self, event: AstrMessageEvent, cfg: AstrBotConfig) -> bool:
        # `is_wake_up()` can be true because another handler already woke the
        # event. This flow must only run when the current message explicitly
        # wakes the bot, including direct private chats.
        explicit_wake = _is_explicit_user_search_wake(event)
        if not explicit_wake and _message_has_image_request_hint(event):
            explicit_wake = _message_has_config_wake_prefix(event, cfg)
        if explicit_wake:
            event.set_extra(USER_SEARCH_EXPLICIT_WAKE_EXTRA_KEY, True)
        return explicit_wake


class AutoImageCollectionMessageFilter(filter.CustomFilter):
    """Only activate the collector for incoming group messages that carry images."""

    def filter(self, event: AstrMessageEvent, cfg: AstrBotConfig) -> bool:
        plugin = get_auto_collection_plugin()
        if plugin is None:
            return False

        raw_cfg = plugin.config.get(AUTO_COLLECTION_CONFIG_KEY, {})
        if not isinstance(raw_cfg, dict):
            return False
        collection_cfg = {
            "enabled": bool(raw_cfg.get("enabled", False)),
            "source_groups": [
                str(item or "").strip()
                for item in (
                    raw_cfg.get("source_groups", [])
                    if isinstance(raw_cfg.get("source_groups", []), list)
                    else re.split(r"[\n,，、;； ]+", str(raw_cfg.get("source_groups", "")))
                )
                if str(item or "").strip()
            ],
        }
        if not collection_cfg["enabled"]:
            return False

        group_id = str(event.get_group_id() or "").strip()
        if not group_id:
            return False
        if group_id not in set(collection_cfg["source_groups"]):
            return False

        sender_id = str(event.get_sender_id() or "").strip()
        self_id = str(event.get_self_id() or "").strip()
        if sender_id and self_id and sender_id == self_id:
            return False

        images = [comp for comp in event.get_messages() if isinstance(comp, Image)]
        has_image = bool(images)
        if not has_image:
            return False

        ignored_sender_ids = set(
            _normalize_qq_id_list(raw_cfg.get("ignored_sender_ids", []))
        )
        if ignored_sender_ids and (
            _event_sender_qq_candidates(event) & ignored_sender_ids
        ):
            return False

        if not plugin._auto_collection_has_fast_capacity(
            bool(raw_cfg.get("auto_accept", False)),
        ):
            return False
        plugin._enqueue_auto_collection(
            group_id,
            sender_id,
            tuple(images),
            plugin._to_int(raw_cfg.get("max_file_size_kb"), 1024),
            bool(raw_cfg.get("auto_accept", False)),
        )
        return False


class MemeCombatMessageFilter(filter.CustomFilter):
    """Observe group image traffic without activating the plugin handler."""

    def filter(self, event: AstrMessageEvent, cfg: AstrBotConfig) -> bool:
        plugin = get_auto_collection_plugin()
        if plugin is None:
            return False

        raw_cfg = plugin.config.get(MEME_COMBAT_CONFIG_KEY, {})
        if not isinstance(raw_cfg, dict) or not bool(raw_cfg.get("enabled", False)):
            return False

        group_id = str(event.get_group_id() or "").strip()
        if not group_id:
            return False

        images = tuple(comp for comp in event.get_messages() if isinstance(comp, Image))
        group_state = getattr(plugin, "_meme_combat_groups", {})
        state = group_state.get(group_id) if isinstance(group_state, dict) else None
        has_active_streak = isinstance(state, dict) and bool(state.get("streak"))
        if not images and not has_active_streak:
            return False

        plugin._enqueue_meme_combat_event(event)
        return False
