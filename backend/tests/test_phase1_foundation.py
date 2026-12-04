"""Phase 1 verification tests: health, auth, and PDF upload validation."""

from httpx import AsyncClient


async def test_health_endpoint(client: AsyncClient) -> None:
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


async def test_register_login_and_me(client: AsyncClient) -> None:
    reg = await client.post(
        "/auth/register",
        json={"email": "alice@example.com", "password": "strongpassword123"},
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    assert reg.json()["user"]["email"] == "alice@example.com"

    # Duplicate registration rejected
    dup = await client.post(
        "/auth/register",
        json={"email": "alice@example.com", "password": "strongpassword123"},
    )
    assert dup.status_code == 409

    # Login succeeds
    login = await client.post(
        "/auth/login",
        json={"email": "alice@example.com", "password": "strongpassword123"},
    )
    assert login.status_code == 200
    assert login.json()["access_token"]

    # /auth/me returns user
    me = await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == "alice@example.com"


async def test_document_upload_validation(client: AsyncClient) -> None:
    reg = await client.post(
        "/auth/register",
        json={"email": "bob@example.com", "password": "strongpassword123"},
    )
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Reject unsupported extension
    bad_ext = await client.post(
        "/documents",
        headers=headers,
        files={"file": ("script.exe", b"binary payload", "application/octet-stream")},
    )
    assert bad_ext.status_code == 400

    # Reject fake PDF (missing %PDF- magic bytes)
    bad_magic = await client.post(
        "/documents",
        headers=headers,
        files={"file": ("fake.pdf", b"not actually a pdf", "application/pdf")},
    )
    assert bad_magic.status_code == 400

    # Accept valid PDF
    valid_pdf = await client.post(
        "/documents",
        headers=headers,
        files={"file": ("sample.pdf", b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n", "application/pdf")},
    )
    assert valid_pdf.status_code == 201
    data = valid_pdf.json()
    assert data["filename"] == "sample.pdf"
    assert data["status"] == "pending"

    # List & get
    listed = await client.get("/documents", headers=headers)
    assert listed.status_code == 200
    assert len(listed.json()["documents"]) == 1

    fetched = await client.get(f"/documents/{data['id']}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == data["id"]
