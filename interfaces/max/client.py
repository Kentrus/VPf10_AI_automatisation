"""
HTTP-клиент MAX Bot API: long polling, отправка/редактирование сообщений, загрузка файлов.
Документация: https://dev.max.ru/docs-api
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import aiohttp
from aiohttp import ClientTimeout, FormData

logger = logging.getLogger(__name__)


class MaxApiError(Exception):
    """Ошибка ответа MAX API (тело JSON с полем code)."""

    def __init__(self, status: int, payload: dict[str, Any]):
        self.status = status
        self.payload = payload
        self.code = str(payload.get("code") or "")
        super().__init__(f"MAX API {status}: {self.code} {payload!r}")


class MaxBotClient:
    """Клиент к platform-api.max.ru с заголовком Authorization: <token>."""

    def __init__(
        self,
        token: str,
        base_url: str = "https://platform-api.max.ru",
        *,
        request_timeout: float = 120.0,
        updates_timeout: int = 60,
    ):
        self._token = (token or "").strip()
        self._base = base_url.rstrip("/")
        self._request_timeout = request_timeout
        self._updates_timeout = min(90, max(0, updates_timeout))
        self._session: aiohttp.ClientSession | None = None

    @property
    def closed(self) -> bool:
        return self._session is None or self._session.closed

    async def __aenter__(self) -> MaxBotClient:
        await self.open()
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.close()

    async def open(self) -> None:
        if self._session and not self._session.closed:
            return
        headers = {"Authorization": self._token}
        timeout = ClientTimeout(total=self._request_timeout + self._updates_timeout + 15)
        self._session = aiohttp.ClientSession(headers=headers, timeout=timeout)

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
        self._session = None

    def _require_session(self) -> aiohttp.ClientSession:
        if not self._session or self._session.closed:
            raise RuntimeError("MaxBotClient: сессия не открыта (вызовите open() или async with)")
        return self._session

    async def _json_or_text(self, resp: aiohttp.ClientResponse) -> Any:
        try:
            return await resp.json(content_type=None)
        except (json.JSONDecodeError, aiohttp.ContentTypeError):
            return await resp.text()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        long_poll: bool = False,
    ) -> Any:
        session = self._require_session()
        url = f"{self._base}{path}"
        kw: dict[str, Any] = {"params": params or {}}
        if json_body is not None:
            kw["json"] = json_body
        if long_poll:
            kw["timeout"] = ClientTimeout(total=self._updates_timeout + 15)
        else:
            kw["timeout"] = ClientTimeout(total=self._request_timeout)

        async with session.request(method, url, **kw) as resp:
            data = await self._json_or_text(resp)
            if resp.status >= 400:
                payload = data if isinstance(data, dict) else {"message": str(data)}
                raise MaxApiError(resp.status, payload)
            return data

    async def get_updates(
        self,
        marker: int | None = None,
        *,
        types: str = "message_created,bot_started",
        limit: int = 100,
    ) -> tuple[list[dict[str, Any]], int | None]:
        """
        GET /updates (long polling).
        Возвращает (список сырых update-объектов, marker для следующего запроса).
        """
        params: dict[str, Any] = {
            "types": types,
            "limit": limit,
            "timeout": self._updates_timeout,
        }
        if marker is not None:
            params["marker"] = marker
        data = await self._request("GET", "/updates", params=params, long_poll=True)
        if not isinstance(data, dict):
            return [], None
        updates = data.get("updates") or []
        if not isinstance(updates, list):
            updates = []
        raw_marker = data.get("marker")
        next_marker: int | None = int(raw_marker) if raw_marker is not None else None
        return updates, next_marker

    async def send_message(
        self,
        *,
        text: str | None = None,
        user_id: int | None = None,
        chat_id: int | None = None,
        attachments: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """POST /messages — тело: text, attachments; query: user_id или chat_id."""
        params: dict[str, Any] = {}
        if user_id is not None:
            params["user_id"] = user_id
        if chat_id is not None:
            params["chat_id"] = chat_id
        body: dict[str, Any] = {}
        if text is not None:
            body["text"] = text
        if attachments:
            body["attachments"] = attachments

        last_err: Exception | None = None
        for attempt in range(8):
            try:
                data = await self._request("POST", "/messages", params=params, json_body=body)
                if isinstance(data, dict) and "message" in data:
                    return data["message"]
                if isinstance(data, dict):
                    return data
                return {}
            except MaxApiError as e:
                last_err = e
                if e.code == "attachment.not.ready":
                    await asyncio.sleep(1.0 * (attempt + 1))
                    continue
                raise
        if last_err:
            raise last_err
        raise RuntimeError("send_message: не удалось отправить сообщение")

    async def edit_message(self, message_id: str, *, text: str | None = None) -> None:
        """PUT /messages?message_id=..."""
        body: dict[str, Any] = {}
        if text is not None:
            body["text"] = text
        await self._request(
            "PUT",
            "/messages",
            params={"message_id": message_id},
            json_body=body,
        )

    async def get_upload_slot(self, upload_type: str) -> dict[str, Any]:
        """POST /uploads?type=file|audio|image|video"""
        return await self._request("POST", "/uploads", params={"type": upload_type})

    async def _upload_content_range(self, upload_url: str, file_bytes: bytes, filename: str) -> None:
        """Режим загрузки, когда POST /uploads уже вернул token (как в официальном TS SDK)."""
        size = len(file_bytes)
        if size == 0:
            raise ValueError("пустой файл для загрузки")
        end = size - 1
        headers = {
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Range": f"bytes 0-{end}/{size}",
            "Content-Type": "application/x-binary; charset=x-user-defined",
            "X-File-Name": filename,
            "X-Uploading-Mode": "parallel",
            "Connection": "keep-alive",
        }
        timeout = ClientTimeout(total=self._request_timeout)
        async with aiohttp.ClientSession(timeout=timeout) as s:
            async with s.post(upload_url, data=file_bytes, headers=headers) as resp:
                if resp.status >= 400:
                    body = await resp.text()
                    raise MaxApiError(resp.status, {"message": body[:500]})

    async def upload_multipart(self, upload_url: str, file_bytes: bytes, filename: str) -> dict[str, Any]:
        """Загрузка на выданный CDN URL (поле data, как в официальном TS-клиенте)."""
        form = FormData()
        form.add_field(
            "data",
            file_bytes,
            filename=filename,
            content_type="application/octet-stream",
        )
        timeout = ClientTimeout(total=self._request_timeout)
        async with aiohttp.ClientSession(timeout=timeout) as up_sess:
            async with up_sess.post(upload_url, data=form) as resp:
                text = await resp.text()
                resp.raise_for_status()
                try:
                    return json.loads(text) if text else {}
                except json.JSONDecodeError:
                    logger.warning("upload_multipart: не JSON в ответе: %s", text[:200])
                    return {}

    async def upload_file_token(self, file_bytes: bytes, filename: str) -> str:
        """
        Резервирует слот file, заливает байты, возвращает token для attachments.
        """
        slot = await self.get_upload_slot("file")
        if not isinstance(slot, dict):
            raise MaxApiError(500, {"message": "invalid uploads response"})
        upload_url = slot.get("url")
        if not upload_url:
            raise MaxApiError(500, {"message": "uploads response without url", "raw": slot})
        pre_token = slot.get("token")
        if isinstance(pre_token, str) and pre_token.strip():
            await self._upload_content_range(str(upload_url), file_bytes, filename)
            return pre_token.strip()
        result = await self.upload_multipart(str(upload_url), file_bytes, filename)
        token = result.get("token")
        if not token:
            raise MaxApiError(500, {"message": "upload response without token", "raw": result})
        return str(token)

    async def download_by_url(self, url: str) -> tuple[bytes, str | None]:
        """
        Скачивание вложения (часто требуется Authorization, как в MAX).
        Возвращает (байты, Content-Type из ответа) — нужно для корректного расширения у Whisper.
        """
        session = self._require_session()
        async with session.get(url) as resp:
            if resp.status == 401:
                async with aiohttp.ClientSession(timeout=ClientTimeout(total=self._request_timeout)) as s:
                    async with s.get(url) as r2:
                        r2.raise_for_status()
                        ct = r2.headers.get("Content-Type")
                        data = await r2.read()
                        return data, ct
            resp.raise_for_status()
            ct = resp.headers.get("Content-Type")
            data = await resp.read()
            return data, ct
