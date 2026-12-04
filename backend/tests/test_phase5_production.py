"""Phase 5 verification tests: rate limiting, file size limits, headers, and isolation."""

import uuid

from httpx import AsyncClient

from app.core.config import get_settings
from app.core.rate_limit import RateLimiter


async def test_rate_limiter_enforces_limit_per_user() -> None:
    limiter = RateLimiter(max_requests=2, window_seconds=60)
    limiter._redis_unavailable = True  # exercise in-memory sliding window deterministically

    user_a = uuid.uuid4()
    user_b = uuid.uuid4()

    await limiter.check(user_a)
    await limiter.check(user_a)

    # Third request for user_a within window must raise 429
    try:
        await limiter.check(user_a)
        raise AssertionError("Expected 429 HTTPException")
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 429

    # user_b has an independent bucket
    await limiter.check(user_b)


async def test_file_size_limit_and_request_id_header(
    client: AsyncClient,
    monkeypatch,
) -> None:
    reg = await client.post(
        "/auth/register",
        json={"email": "limits@example.com", "password": "strongpassword123"},
    )
    assert "X-Request-ID" in reg.headers
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    # Lower max file size to 1 MB for test speed and verify 413 rejection
    monkeypatch.setenv("MAX_FILE_SIZE_MB", "1")
    get_settings.cache_clear()
    oversized = b"%PDF-1.4\n" + (b"0" * (1024 * 1024 + 100))
    resp = await client.post(
        "/documents",
        headers=headers,
        files={"file": ("huge.pdf", oversized, "application/pdf")},
    )
    assert resp.status_code == 413


async def test_cross_user_document_isolation(client: AsyncClient) -> None:
    reg_a = await client.post(
        "/auth/register",
        json={"email": "iso_a@example.com", "password": "strongpassword123"},
    )
    reg_b = await client.post(
        "/auth/register",
        json={"email": "iso_b@example.com", "password": "strongpassword123"},
    )
    headers_a = {"Authorization": f"Bearer {reg_a.json()['access_token']}"}
    headers_b = {"Authorization": f"Bearer {reg_b.json()['access_token']}"}

    upload_a = await client.post(
        "/documents",
        headers=headers_a,
        files={"file": ("private.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
    )
    doc_id = upload_a.json()["id"]

    # User B cannot view or delete User A's document
    get_b = await client.get(f"/documents/{doc_id}", headers=headers_b)
    assert get_b.status_code == 404

    del_b = await client.delete(f"/documents/{doc_id}", headers=headers_b)
    assert del_b.status_code == 404
