"""Thin client for the backend's /internal/v1 API (docs/api/openapi.yaml)."""

from typing import Any

import httpx


class BackendError(Exception):
    def __init__(
        self, status: int, code: str, detail: str | None, body: dict[str, Any] | None = None
    ) -> None:
        super().__init__(f"{status} {code}: {detail}")
        self.status = status
        self.code = code
        self.detail = detail
        self.body = body or {}


class BackendClient:
    def __init__(
        self, base_url: str, token: str, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=f"{base_url}/internal/v1",
            headers={"X-Internal-Token": token},
            timeout=httpx.Timeout(8.0, connect=3.0),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _request(self, method: str, path: str, json: Any = None) -> Any:
        try:
            resp = await self._http.request(method, path, json=json)
        except httpx.HTTPError as exc:
            raise BackendError(0, "network_error", str(exc)) from exc
        if resp.status_code >= 400:
            try:
                body = resp.json()
            except ValueError:
                body = {}
            if not isinstance(body, dict):
                body = {}
            raise BackendError(resp.status_code, body.get("code", "error"), body.get("detail"), body)
        return resp.json() if resp.content else None

    async def get_context(self, session_id: str) -> dict[str, Any]:
        result: dict[str, Any] = await self._request("GET", f"/sessions/{session_id}/context")
        return result

    async def set_status(self, session_id: str, status: str, **fields: Any) -> dict[str, Any]:
        body = {"status": status, **{k: v for k, v in fields.items() if v is not None}}
        result: dict[str, Any] = await self._request("POST", f"/sessions/{session_id}/status", body)
        return result

    async def post_events(
        self, session_id: str, transcript: list[dict[str, Any]], trace: list[dict[str, Any]]
    ) -> dict[str, Any]:
        result: dict[str, Any] = await self._request(
            "POST", f"/sessions/{session_id}/events", {"transcript": transcript, "trace": trace}
        )
        return result

    async def kb_search(self, query: str, card_slug: str | None = None, top_k: int = 3) -> dict[str, Any]:
        body: dict[str, Any] = {"query": query, "top_k": top_k}
        if card_slug:
            body["card_slug"] = card_slug
        result: dict[str, Any] = await self._request("POST", "/kb/search", body)
        return result

    # ---- S2: catalog, profile, recommendation, eligibility ----

    async def list_cards(self) -> list[dict[str, Any]]:
        result: dict[str, Any] = await self._request("GET", "/cards")
        return list(result["items"])

    async def update_profile(self, session_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = await self._request("PATCH", f"/sessions/{session_id}/profile", fields)
        return result

    async def recommend(self, session_id: str, priority: str | None = None) -> dict[str, Any]:
        body = {"priority": priority} if priority else {}
        result: dict[str, Any] = await self._request("POST", f"/sessions/{session_id}/recommendations", body)
        return result

    async def check_eligibility(self, session_id: str, card_slug: str) -> dict[str, Any]:
        result: dict[str, Any] = await self._request(
            "POST", f"/sessions/{session_id}/eligibility", {"card_slug": card_slug}
        )
        return result

    # ---- S3: leads ----

    async def create_lead(self, session_id: str, lead: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = await self._request("POST", f"/sessions/{session_id}/leads", lead)
        return result
