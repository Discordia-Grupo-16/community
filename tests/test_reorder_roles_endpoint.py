"""PUT /servers/{server_id}/roles/order y el ETag de GET /roles/ (SCRUM-65, Reordenar jerarquía de roles)."""

import uuid

from fastapi.testclient import TestClient

from app import role_order

CHANGED = (
    "La lista de roles cambió mientras la ordenabas. Revisá el orden actual y volvé a intentar"
)


def _server(client: TestClient, headers: dict) -> str:
    res = client.post("/servers/", data={"name": "Grupo 16"}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _role(client: TestClient, headers: dict, server_id: str, name: str) -> str:
    res = client.post(f"/servers/{server_id}/roles/", data={"name": name}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _list(client: TestClient, headers: dict, server_id: str):
    res = client.get(f"/servers/{server_id}/roles/", headers=headers)
    assert res.status_code == 200
    return [role["id"] for role in res.json()["data"]], res.headers.get("etag")


def _put(client: TestClient, headers: dict, server_id: str, role_ids: list[str], etag=None):
    extra = {} if etag is None else {"If-Match": etag}
    return client.put(
        f"/servers/{server_id}/roles/order",
        json={"role_ids": role_ids},
        headers={**headers, **extra},
    )


def _assert_problem(response, status_code: int, detail: str) -> None:
    assert response.status_code == status_code
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["detail"] == detail


def _setup(client: TestClient, headers: dict):
    """Un servidor con everyone, X e Y, de abajo hacia arriba."""
    server_id = _server(client, headers)
    _role(client, headers, server_id, "Y")
    _role(client, headers, server_id, "X")
    ids, etag = _list(client, headers, server_id)
    return server_id, ids, etag


# --- El ETag de la lista ---


def test_the_role_list_has_an_etag_and_is_not_stored(client: TestClient, auth_headers: dict):
    server_id = _server(client, auth_headers)

    res = client.get(f"/servers/{server_id}/roles/", headers=auth_headers)

    assert res.status_code == 200
    assert res.headers.get("etag", "").startswith('"')
    assert res.headers.get("cache-control") == "no-store"


def test_two_reads_give_the_same_etag(client: TestClient, auth_headers: dict):
    server_id, _, etag = _setup(client, auth_headers)

    assert etag
    assert _list(client, auth_headers, server_id)[1] == etag


def test_editing_permissions_does_not_change_the_etag(client: TestClient, auth_headers: dict):
    server_id, ids, etag = _setup(client, auth_headers)

    res = client.patch(
        f"/servers/{server_id}/roles/{ids[1]}",
        json={"permissions": ["KICK_MEMBERS"]},
        headers=auth_headers,
    )

    assert res.status_code == 200
    assert etag
    assert _list(client, auth_headers, server_id)[1] == etag


# --- CA1 de SCRUM-65, Reordenar jerarquía de roles ---


def test_reordering_answers_the_new_order_and_its_etag(
    client: TestClient, auth_headers: dict, published
):
    server_id, (everyone, x, y), etag = _setup(client, auth_headers)
    published.clear()

    res = _put(client, auth_headers, server_id, [everyone, y, x], etag)

    assert res.status_code == 200
    body = res.json()["data"]
    assert [role["id"] for role in body] == [everyone, y, x]
    assert [role["position"] for role in body] == [0, 1, 2]
    assert res.headers["etag"] != etag
    assert _list(client, auth_headers, server_id) == ([everyone, y, x], res.headers["etag"])
    assert published == [(role_order.ROLES_REORDERED_EVENT, {"serverId": server_id})]


def test_an_unknown_server_is_a_404(client: TestClient, auth_headers: dict):
    res = _put(client, auth_headers, str(uuid.uuid4()), [str(uuid.uuid4())], '"x"')

    _assert_problem(res, 404, "Servidor no encontrado")


def test_a_stale_etag_with_another_order_is_a_412(client: TestClient, auth_headers: dict):
    server_id, (everyone, x, y), etag = _setup(client, auth_headers)
    assert _put(client, auth_headers, server_id, [everyone, y, x], etag).status_code == 200

    res = _put(client, auth_headers, server_id, [x, everyone, y], etag)

    _assert_problem(res, 412, CHANGED)


def test_repeating_the_same_reorder_succeeds_and_announces_once(
    client: TestClient, auth_headers: dict, published
):
    server_id, (everyone, x, y), etag = _setup(client, auth_headers)
    published.clear()
    first = _put(client, auth_headers, server_id, [everyone, y, x], etag)

    again = _put(client, auth_headers, server_id, [everyone, y, x], etag)

    assert again.status_code == 200
    assert again.json()["data"] == first.json()["data"]
    assert again.headers["etag"] == first.headers["etag"]
    assert len(published) == 1


def test_without_if_match_it_is_a_428(client: TestClient, auth_headers: dict):
    server_id, (everyone, x, y), _ = _setup(client, auth_headers)

    res = _put(client, auth_headers, server_id, [everyone, y, x])

    _assert_problem(res, 428, "Falta la versión de la lista de roles. Volvé a cargarla")


def test_a_repeated_id_is_a_422(client: TestClient, auth_headers: dict):
    server_id, (everyone, x, _), etag = _setup(client, auth_headers)

    res = _put(client, auth_headers, server_id, [everyone, x, x], etag)

    _assert_problem(res, 422, "La lista de roles tiene repetidos")


def test_the_reorder_route_does_not_shadow_the_role_routes(client: TestClient, auth_headers: dict):
    server_id, (_, x, _), _ = _setup(client, auth_headers)

    res = client.delete(f"/servers/{server_id}/roles/{x}", headers=auth_headers)

    assert res.status_code == 204
