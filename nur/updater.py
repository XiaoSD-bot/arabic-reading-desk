from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from .db import connect, utc_now


CURRENT_VERSION = "1.2.0"
DEFAULT_RELEASE_API = (
    "https://api.github.com/repos/XiaoSD-bot/arabic-reading-desk/releases/latest"
)
CACHE_SETTING_KEY = "update_check_cache"
CACHE_MAX_AGE = timedelta(hours=6)


class UpdateError(RuntimeError):
    pass


def current_version() -> str:
    return os.environ.get("NUR_VERSION", CURRENT_VERSION).strip().lstrip("v")


def release_api_url() -> str:
    return os.environ.get("NUR_RELEASE_API_URL", DEFAULT_RELEASE_API)


def _version_tuple(value: str) -> tuple[int, int, int]:
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", value or "")
    if not match:
        return (0, 0, 0)
    return tuple(int(part) for part in match.groups())


def is_newer_version(candidate: str, current: str) -> bool:
    return _version_tuple(candidate) > _version_tuple(current)


def _select_installer_asset(assets: Any) -> dict[str, Any] | None:
    if not isinstance(assets, list):
        return None
    executables = [
        item
        for item in assets
        if isinstance(item, dict)
        and str(item.get("name") or "").lower().endswith(".exe")
        and item.get("browser_download_url")
    ]
    if not executables:
        return None
    selected = next(
        (
            item
            for item in executables
            if "setup" in str(item.get("name") or "").lower()
        ),
        executables[0],
    )
    return {
        "name": selected.get("name") or "Installer.exe",
        "size": int(selected.get("size") or 0),
        "download_url": selected.get("browser_download_url"),
    }


def _fetch_latest_release() -> dict[str, Any]:
    url = release_api_url()
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"ArabicReadingDesk/{current_version()}",
    }
    try:
        with httpx.Client(timeout=10.0, follow_redirects=True) as client:
            response = client.get(url, headers=headers)
            response.raise_for_status()
            data = response.json()
    except httpx.TimeoutException as exc:
        raise UpdateError("检查更新超时，请稍后再试。") from exc
    except httpx.RequestError as exc:
        raise UpdateError("暂时无法连接更新服务，请检查网络。") from exc
    except httpx.HTTPStatusError as exc:
        raise UpdateError(f"更新服务返回 {exc.response.status_code}。") from exc
    except ValueError as exc:
        raise UpdateError("更新服务返回了无法识别的内容。") from exc
    if not isinstance(data, dict) or not data.get("tag_name"):
        raise UpdateError("更新服务没有返回版本信息。")
    return data


def _read_cache() -> dict[str, Any] | None:
    conn = connect()
    try:
        row = conn.execute(
            "SELECT value FROM settings WHERE key = ?", (CACHE_SETTING_KEY,)
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    try:
        payload = json.loads(row["value"])
        checked_at = datetime.fromisoformat(payload["checked_at"])
        if checked_at.tzinfo is None:
            checked_at = checked_at.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - checked_at <= CACHE_MAX_AGE:
            return payload
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    return None


def _write_cache(release: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "release": release,
        "checked_at": utc_now(),
    }
    conn = connect()
    try:
        conn.execute(
            """
            INSERT INTO settings(key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (CACHE_SETTING_KEY, json.dumps(payload, ensure_ascii=False)),
        )
        conn.commit()
    finally:
        conn.close()
    return payload


def check_for_update(force: bool = False) -> dict[str, Any]:
    cached = None if force else _read_cache()
    cache_hit = cached is not None
    payload = cached if cached is not None else _write_cache(_fetch_latest_release())
    release = payload["release"]
    latest_version = str(release["tag_name"]).lstrip("v")
    current = current_version()
    asset = _select_installer_asset(release.get("assets"))
    return {
        "status": "update_available"
        if is_newer_version(latest_version, current)
        else "up_to_date",
        "current_version": current,
        "latest_version": latest_version,
        "release_name": release.get("name") or f"v{latest_version}",
        "release_notes": str(release.get("body") or "")[:6000],
        "release_url": release.get("html_url") or "",
        "published_at": release.get("published_at"),
        "asset": asset,
        "checked_at": payload.get("checked_at"),
        "cached": cache_hit,
    }
