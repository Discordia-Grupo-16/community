"""Los bits de la entrega final: invitar, reaccionar, mencionar a todos,
adjuntar, moderar miembros y ver la auditoría.

Entran juntos para que nadie elija un número por su cuenta: el valor queda
guardado en `roles.permissions` y copiado en `chat` y en el front, así que un
bit repetido o corrido le cambia los permisos a todo el mundo sin que nada
falle.
"""

import pytest
from fastapi.testclient import TestClient

from app import permissions

NEW_BITS = {
    "CREATE_INVITE": 1 << 10,
    "ADD_REACTIONS": 1 << 11,
    "MENTION_EVERYONE": 1 << 12,
    "ATTACH_FILES": 1 << 13,
    "MODERATE_MEMBERS": 1 << 14,
    "VIEW_AUDIT_LOG": 1 << 15,
}


@pytest.mark.parametrize(("name", "value"), NEW_BITS.items())
def test_the_bit_is_the_one_chat_and_the_clients_use(name: str, value: int):
    assert getattr(permissions, name) == value
    assert permissions.BY_NAME[name] == value


def test_the_old_bits_did_not_move():
    # A new permission that shifts an old one would hand it out to every role
    # that already had the old number stored.
    assert permissions.VIEW_CHANNEL == 1 << 0
    assert permissions.MANAGE_MESSAGES == 1 << 9


@pytest.mark.parametrize("name", NEW_BITS)
def test_the_owner_and_an_administrator_have_it(name: str):
    assert permissions.has(permissions.ALL, permissions.BY_NAME[name])


def test_a_new_member_can_react_and_attach_files():
    assert permissions.has(permissions.DEFAULT_ROLE_PERMISSIONS, permissions.ADD_REACTIONS)
    assert permissions.has(permissions.DEFAULT_ROLE_PERMISSIONS, permissions.ATTACH_FILES)


@pytest.mark.parametrize(
    "name", ["CREATE_INVITE", "MENTION_EVERYONE", "MODERATE_MEMBERS", "VIEW_AUDIT_LOG"]
)
def test_a_new_member_does_not_get_it_by_default(name: str):
    # These are granted on purpose. CREATE_INVITE in particular stays out so
    # that nothing changes for existing servers: only the owner invites until
    # someone gives the bit to a role.
    assert not permissions.has(permissions.DEFAULT_ROLE_PERMISSIONS, permissions.BY_NAME[name])


def test_their_names_round_trip():
    names = list(NEW_BITS)
    assert permissions.to_names(permissions.from_names(names)) == names


def test_a_role_can_grant_them_and_the_api_shows_them_by_name(
    client: TestClient, auth_headers: dict, published: list
):
    res = client.post("/servers/", data={"name": "Test Server"}, headers=auth_headers)
    server_id = res.json()["data"]["id"]
    res = client.post(f"/servers/{server_id}/roles/", data={"name": "Mod"}, headers=auth_headers)
    role_id = res.json()["data"]["id"]

    res = client.patch(
        f"/servers/{server_id}/roles/{role_id}",
        json={"permissions": list(NEW_BITS)},
        headers=auth_headers,
    )

    assert res.status_code == 200
    body = res.json()["data"]
    assert body["permissions"] == sum(NEW_BITS.values())
    assert sorted(body["permission_names"]) == sorted(NEW_BITS)
