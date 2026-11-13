import uuid

import pytest
from fastapi.testclient import TestClient

from app.database import get_session
from app.main import app
from app.models import BannedMember, Channel, Invitation, Role, Server, ServerMember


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


def _assert_problem_response(response, *, title: str, detail: str):
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert {"type", "title", "status", "instance", "detail"} <= body.keys()
    assert body["status"] == response.status_code
    assert body["title"] == title
    assert body["detail"] == detail


def test_admin_server_list_requires_staff_role(staff_client: TestClient):
    response = staff_client.get("/admin/servers")
    assert response.status_code == 403
    _assert_problem_response(
        response,
        title="Acceso denegado",
        detail="Esta acción requiere el rol de staff de la plataforma.",
    )

    response = staff_client.get(
        "/admin/servers",
        headers={"X-User-Role": "user"},
    )
    assert response.status_code == 403
    _assert_problem_response(
        response,
        title="Acceso denegado",
        detail="Esta acción requiere el rol de staff de la plataforma.",
    )


def test_staff_can_delete_server(staff_client: TestClient, auth_headers: dict, db):
    server_id = uuid.UUID(
        _create_server(staff_client, auth_headers, f"Staff delete {uuid.uuid4()}")
    )
    db.add_all(
        [
            Channel(server_id=server_id, name="cascade-test"),
            Role(server_id=server_id, name="Cascade test role"),
            ServerMember(server_id=server_id, user_id=uuid.uuid4()),
            Invitation(
                server_id=server_id,
                code=uuid.uuid4().hex[:20],
                created_by=uuid.UUID(auth_headers["X-User-Id"]),
            ),
            BannedMember(
                server_id=server_id,
                user_id=uuid.uuid4(),
                banned_by=uuid.UUID(auth_headers["X-User-Id"]),
            ),
        ]
    )
    db.flush()

    response = staff_client.delete(
        f"/admin/servers/{server_id}",
        headers=_staff_headers(),
    )

    assert response.status_code == 204
    assert response.content == b""
    assert db.get(Server, server_id) is None
    for model in (Channel, Role, ServerMember, Invitation, BannedMember):
        assert db.query(model).filter(model.server_id == server_id).count() == 0


def test_staff_server_delete_requires_staff_role(staff_client: TestClient, auth_headers: dict, db):
    server_id = uuid.UUID(
        _create_server(staff_client, auth_headers, f"Protected staff delete {uuid.uuid4()}")
    )

    response = staff_client.delete(
        f"/admin/servers/{server_id}",
        headers={"X-User-Role": "user"},
    )

    assert response.status_code == 403
    _assert_problem_response(
        response,
        title="Acceso denegado",
        detail="Esta acción requiere el rol de staff de la plataforma.",
    )
    assert db.get(Server, server_id) is not None


def test_staff_cannot_delete_nonexistent_server(staff_client: TestClient):
    server_id = uuid.uuid4()
    response = staff_client.delete(
        f"/admin/servers/{server_id}",
        headers=_staff_headers(),
    )

    assert response.status_code == 404
    _assert_problem_response(
        response,
        title="Servidor no encontrado",
        detail="El servidor que intenta eliminar no existe.",
    )


def test_staff_server_delete_rejects_non_uuid_id(staff_client: TestClient):
    response = staff_client.delete(
        "/admin/servers/not-a-uuid",
        headers=_staff_headers(),
    )

    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["title"] == "Error de validación"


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
    assert servers[first_id]["is_suspended"] is False
    assert servers[second_id]["memberCount"] == 1
    assert servers[second_id]["is_suspended"] is False
    assert body["meta"]["total"] >= 2
    assert body["meta"]["limit"] == 20
    assert body["meta"]["offset"] == 0
    assert "createdAt" in servers[first_id]


def test_staff_server_without_extra_members_has_member_count_one(
    staff_client: TestClient, auth_headers: dict
):
    name = f"No extra members {uuid.uuid4()}"
    server_id = _create_server(staff_client, auth_headers, name)

    response = staff_client.get(
        "/admin/servers",
        params={"search": name},
        headers=_staff_headers(),
    )

    assert response.status_code == 200
    servers = response.json()["data"]
    assert len(servers) == 1
    assert servers[0]["id"] == server_id
    assert servers[0]["memberCount"] == 1
    assert servers[0]["is_suspended"] is False


def test_staff_can_suspend_server_and_list_shows_suspended(
    staff_client: TestClient, auth_headers: dict
):
    name = f"Suspended server {uuid.uuid4()}"
    server_id = _create_server(staff_client, auth_headers, name)

    suspend_response = staff_client.post(
        f"/admin/servers/{server_id}/suspension",
        headers=_staff_headers(),
    )

    assert suspend_response.status_code == 200
    assert suspend_response.json()["is_suspended"] is True

    list_response = staff_client.get(
        "/admin/servers",
        params={"search": name},
        headers=_staff_headers(),
    )

    assert list_response.status_code == 200
    servers = list_response.json()["data"]
    assert len(servers) == 1
    assert servers[0]["id"] == server_id
    assert servers[0]["is_suspended"] is True


def test_suspended_server_is_hidden_from_user_server_list(
    staff_client: TestClient, auth_headers: dict
):
    server_id = _create_server(staff_client, auth_headers, f"Hidden server {uuid.uuid4()}")

    suspend_response = staff_client.post(
        f"/admin/servers/{server_id}/suspension",
        headers=_staff_headers(),
    )
    assert suspend_response.status_code == 200

    list_response = staff_client.get("/servers/", headers=auth_headers)

    assert list_response.status_code == 200
    assert server_id not in [server["id"] for server in list_response.json()["data"]]


def test_staff_can_remove_server_suspension_and_user_can_list_it(
    staff_client: TestClient, auth_headers: dict
):
    server_id = _create_server(staff_client, auth_headers, f"Reactivated server {uuid.uuid4()}")
    suspend_response = staff_client.post(
        f"/admin/servers/{server_id}/suspension",
        headers=_staff_headers(),
    )
    assert suspend_response.status_code == 200
    assert suspend_response.json()["is_suspended"] is True

    reactivate_response = staff_client.delete(
        f"/admin/servers/{server_id}/suspension",
        headers=_staff_headers(),
    )

    assert reactivate_response.status_code == 200
    assert reactivate_response.json()["is_suspended"] is False

    list_response = staff_client.get("/servers/", headers=auth_headers)

    assert list_response.status_code == 200
    assert server_id in [server["id"] for server in list_response.json()["data"]]


def test_removing_server_suspension_requires_staff_role(
    staff_client: TestClient, auth_headers: dict
):
    server_id = _create_server(staff_client, auth_headers, f"Protected reactivation {uuid.uuid4()}")
    staff_client.post(
        f"/admin/servers/{server_id}/suspension",
        headers=_staff_headers(),
    )

    response = staff_client.delete(
        f"/admin/servers/{server_id}/suspension",
        headers={"X-User-Role": "user"},
    )

    assert response.status_code == 403
    _assert_problem_response(
        response,
        title="Acceso denegado",
        detail="Esta acción requiere el rol de staff de la plataforma.",
    )


def test_staff_cannot_remove_suspension_from_nonexistent_server(staff_client: TestClient):
    response = staff_client.delete(
        f"/admin/servers/{uuid.uuid4()}/suspension",
        headers=_staff_headers(),
    )

    assert response.status_code == 404
    _assert_problem_response(
        response,
        title="Servidor no encontrado",
        detail="El servidor que intenta eliminar no existe.",
    )


def test_staff_server_list_orders_by_created_at_desc(staff_client: TestClient, auth_headers: dict):
    prefix = f"Created order {uuid.uuid4()}"
    older_id = _create_server(staff_client, auth_headers, f"{prefix} older")
    newer_id = _create_server(staff_client, auth_headers, f"{prefix} newer")

    response = staff_client.get(
        "/admin/servers",
        params={"search": prefix},
        headers=_staff_headers(),
    )

    assert response.status_code == 200
    servers = response.json()["data"]
    assert [server["id"] for server in servers] == [newer_id, older_id]
    created_at_values = [server["createdAt"] for server in servers]
    assert created_at_values == sorted(created_at_values, reverse=True)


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
    ("params", "expected_detail"),
    [
        ({"limit": 0}, "El campo 'limit' debe ser mayor o igual a 1."),
        ({"limit": 101}, "El campo 'limit' debe ser menor o igual a 100."),
        ({"offset": -1}, "El campo 'offset' debe ser mayor o igual a 0."),
        ({"search": "x" * 101}, "El campo 'search' no puede superar los 100 caracteres."),
    ],
)
def test_staff_server_list_rejects_invalid_query_params(
    staff_client: TestClient, params: dict, expected_detail: str
):
    response = staff_client.get(
        "/admin/servers",
        params=params,
        headers=_staff_headers(),
    )
    assert response.status_code == 422
    _assert_problem_response(
        response,
        title="Error de validación",
        detail=expected_detail,
    )
