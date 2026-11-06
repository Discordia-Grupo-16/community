import uuid

import pytest
from fastapi.testclient import TestClient

from app.database import get_session
from app.main import app
from app.models import ServerMember


@pytest.fixture
def staff_client(client: TestClient, db):
    def override_get_session():
        yield db

    app.dependency_overrides[get_session] = override_get_session
    yield client


def _create_server(client: TestClient, headers: dict, name: str) -> str:
    response = client.post("/servers/", data={"name": name}, headers=headers)
    assert response.status_code == 201
    return response.json()["data"]["id"]


def _staff_headers() -> dict[str, str]:
    return {"X-User-Role": "staff"}


def test_admin_server_list_requires_staff_role(staff_client: TestClient):
    response = staff_client.get("/admin/servers")
    assert response.status_code == 403

    response = staff_client.get(
        "/admin/servers",
        headers={"X-User-Role": "user"},
    )
    assert response.status_code == 403


def test_staff_can_list_servers_with_member_counts(
    staff_client: TestClient, auth_headers: dict, db
):
    first_name = f"Staff list {uuid.uuid4()}"
    second_name = f"Staff list {uuid.uuid4()}"
    first_id = _create_server(staff_client, auth_headers, first_name)
    second_id = _create_server(staff_client, auth_headers, second_name)

    db.add(
        ServerMember(
            server_id=uuid.UUID(first_id),
            user_id=uuid.uuid4(),
        )
    )
    db.flush()

    response = staff_client.get("/admin/servers", headers=_staff_headers())

    assert response.status_code == 200
    body = response.json()
    servers = {server["id"]: server for server in body["data"]}
    assert servers[first_id]["name"] == first_name
    assert servers[first_id]["memberCount"] == 2
    assert servers[second_id]["memberCount"] == 1
    assert body["meta"]["total"] >= 2
    assert body["meta"]["limit"] == 20
    assert body["meta"]["offset"] == 0
    assert "createdAt" in servers[first_id]


def test_staff_search_is_trimmed_case_insensitive_and_literal(
    staff_client: TestClient, auth_headers: dict
):
    matching_name = f"Literal_%{uuid.uuid4()}"
    _create_server(staff_client, auth_headers, matching_name)
    _create_server(staff_client, auth_headers, f"Literal X{uuid.uuid4()}")

    response = staff_client.get(
        "/admin/servers",
        params={"search": f"  {matching_name.upper()}  "},
        headers=_staff_headers(),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["meta"]["total"] == 1
    assert [server["name"] for server in body["data"]] == [matching_name]


def test_staff_server_list_paginates(staff_client: TestClient, auth_headers: dict):
    prefix = f"Paginated {uuid.uuid4()}"
    for suffix in (" A", " B", " C"):
        _create_server(staff_client, auth_headers, prefix + suffix)

    first_page = staff_client.get(
        "/admin/servers",
        params={"search": prefix, "limit": 2, "offset": 0},
        headers=_staff_headers(),
    )
    second_page = staff_client.get(
        "/admin/servers",
        params={"search": prefix, "limit": 2, "offset": 2},
        headers=_staff_headers(),
    )

    assert first_page.status_code == 200
    assert second_page.status_code == 200
    assert len(first_page.json()["data"]) == 2
    assert len(second_page.json()["data"]) == 1
    assert first_page.json()["meta"] == {"total": 3, "limit": 2, "offset": 0}
    assert second_page.json()["meta"] == {"total": 3, "limit": 2, "offset": 2}


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"search": "x" * 101},
    ],
)
def test_staff_server_list_rejects_invalid_query_params(staff_client: TestClient, params: dict):
    response = staff_client.get(
        "/admin/servers",
        params=params,
        headers=_staff_headers(),
    )
    assert response.status_code == 422
