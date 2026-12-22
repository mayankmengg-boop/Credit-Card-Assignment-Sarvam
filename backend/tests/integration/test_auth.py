from httpx import AsyncClient

from tests.conftest import register


async def test_register_sets_cookie_and_me_works(client: AsyncClient) -> None:
    user = await register(client)
    assert user["role"] == "customer" and user["auth_providers"] == ["password"]
    me = await client.get("/api/v1/me")
    assert me.status_code == 200 and me.json()["email"] == "priya@example.com"


async def test_admin_role_from_allow_list(client: AsyncClient) -> None:
    user = await register(client, email="Admin@NivaraBank.in")
    assert user["role"] == "admin" and user["email"] == "admin@nivarabank.in"


async def test_duplicate_email_is_409_case_insensitive(client: AsyncClient) -> None:
    await register(client)
    resp = await client.post(
        "/api/v1/auth/register",
        json={"email": "PRIYA@example.com", "full_name": "P S", "password": "secret123"},
    )
    assert resp.status_code == 409
    assert resp.headers["content-type"].startswith("application/problem+json")
    assert resp.json()["code"] == "email_already_registered"


async def test_weak_password_is_422_with_field_errors(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/v1/auth/register", json={"email": "a@example.com", "full_name": "Ab", "password": "onlyletters"}
    )
    assert resp.status_code == 422
    body = resp.json()
    assert body["code"] == "validation_error" and body["errors"][0]["field"] == "password"


async def test_login_logout_flow(client: AsyncClient) -> None:
    await register(client)
    await client.post("/api/v1/auth/logout")
    assert (await client.get("/api/v1/me")).status_code == 401
    resp = await client.post(
        "/api/v1/auth/login", json={"email": "priya@example.com", "password": "secret123"}
    )
    assert resp.status_code == 200
    assert (await client.get("/api/v1/me")).status_code == 200


async def test_wrong_password_and_unknown_email_look_identical(client: AsyncClient) -> None:
    await register(client)
    a = await client.post("/api/v1/auth/login", json={"email": "priya@example.com", "password": "bad"})
    b = await client.post("/api/v1/auth/login", json={"email": "nobody@example.com", "password": "bad"})
    assert a.status_code == b.status_code == 401
    assert a.json()["code"] == b.json()["code"] == "invalid_credentials"
    assert a.json()["detail"] == b.json()["detail"]


async def test_login_rate_limited_after_5_failures(client: AsyncClient) -> None:
    await register(client)
    for _ in range(5):
        r = await client.post("/api/v1/auth/login", json={"email": "priya@example.com", "password": "bad"})
        assert r.status_code == 401
    r = await client.post("/api/v1/auth/login", json={"email": "priya@example.com", "password": "secret123"})
    assert r.status_code == 429 and "retry-after" in r.headers


async def test_csrf_header_required_on_mutations(client: AsyncClient) -> None:
    r = await client.post(
        "/api/v1/auth/login",
        json={"email": "x@example.com", "password": "x"},
        headers={"X-Requested-With": ""},
    )
    assert r.status_code == 403 and r.json()["code"] == "csrf_failed"
    r = await client.post(
        "/api/v1/auth/login",
        json={"email": "x@example.com", "password": "x"},
        headers={"Origin": "https://evil.example"},
    )
    assert r.status_code == 403


async def test_unauthenticated_is_401(client: AsyncClient) -> None:
    r = await client.get("/api/v1/me")
    assert r.status_code == 401 and r.json()["code"] == "unauthenticated" and r.json()["request_id"]
