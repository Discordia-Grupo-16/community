import uuid

from fastapi.testclient import TestClient

from app import models, permissions


def _create_server(client: TestClient, headers: dict) -> str:
    response = client.post("/servers/", data={"name": "Banned words"}, headers=headers)
    assert response.status_code == 201
    return response.json()["data"]["id"]


def test_banned_words_crud_and_pagination(client: TestClient, auth_headers: dict, published: list):
    server_id = _create_server(client, auth_headers)
    published.clear()
    correlation_id = "banned-word-correlation"
    created = []
    for word in ("alpha", "beta", "gamma"):
        response = client.post(
            "/banned_words",
            json={"server_id": server_id, "word": word},
            headers={**auth_headers, "X-Correlation-Id": correlation_id},
        )
        assert response.status_code == 201
        assert response.json()["data"]["word"] == word
        created.append(response.json()["data"]["id"])
    assert [event_type for event_type, _ in published] == [
        "community.banned-word.created",
        "community.banned-word.created",
        "community.banned-word.created",
    ]
    assert published[0][1] == {
        "serverId": server_id,
        "wordId": created[0],
        "word": "alpha",
    }

    all_words = client.get(
        f"/banned_words?server_id={server_id}",
        headers=auth_headers,
    )
    assert all_words.status_code == 200
    expected_page = [item["id"] for item in all_words.json()["data"]][1:3]

    response = client.get(
        f"/banned_words?server_id={server_id}&limit=2&offset=1",
        headers=auth_headers,
    )
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["data"]] == expected_page
    assert response.json()["meta"] == {"total": 3, "limit": 2, "offset": 1}

    response = client.delete(
        f"/banned_words/{created[1]}?server_id={server_id}",
        headers={**auth_headers, "X-Correlation-Id": correlation_id},
    )
    assert response.status_code == 204
    assert published[-1] == (
        "community.banned-word.deleted",
        {"serverId": server_id, "wordId": created[1], "word": "beta"},
    )
    response = client.get(f"/banned_words?server_id={server_id}", headers=auth_headers)
    assert [item["id"] for item in response.json()["data"]] == [
        item["id"] for item in all_words.json()["data"] if item["id"] != created[1]
    ]


def test_banning_same_word_is_idempotent(client: TestClient, auth_headers: dict, published: list):
    server_id = _create_server(client, auth_headers)
    published.clear()

    first = client.post(
        "/banned_words",
        json={"server_id": server_id, "word": "alpha"},
        headers=auth_headers,
    )
    repeated = client.post(
        "/banned_words",
        json={"server_id": server_id, "word": " alpha "},
        headers=auth_headers,
    )

    assert first.status_code == repeated.status_code == 201
    assert first.json() == repeated.json()
    assert [event_type for event_type, _ in published] == ["community.banned-word.created"]

    listed = client.get(f"/banned_words?server_id={server_id}", headers=auth_headers)
    assert listed.status_code == 200
    assert listed.json()["meta"]["total"] == 1
    assert len(listed.json()["data"]) == 1


def test_banned_words_are_normalized_before_storage_and_duplicate_check(
    client: TestClient, auth_headers: dict, published: list
):
    server_id = _create_server(client, auth_headers)
    published.clear()

    responses = [
        client.post(
            "/banned_words",
            json={"server_id": server_id, "word": word},
            headers=auth_headers,
        )
        for word in ("  Spám  ", "spam", "SPAM")
    ]

    assert all(response.status_code == 201 for response in responses)
    assert responses[0].json() == responses[1].json() == responses[2].json()
    assert responses[0].json()["data"]["word"] == "spam"
    assert [event_type for event_type, _ in published] == ["community.banned-word.created"]

    listed = client.get(f"/banned_words?server_id={server_id}", headers=auth_headers)
    assert listed.status_code == 200
    assert listed.json()["meta"]["total"] == 1
    assert [item["word"] for item in listed.json()["data"]] == ["spam"]


def test_banned_words_requires_server_and_moderate_members_permission(
    client: TestClient, auth_headers: dict, db
):
    missing_server_id = str(uuid.uuid4())
    response = client.post(
        "/banned_words",
        json={"server_id": missing_server_id, "word": "alpha"},
        headers=auth_headers,
    )
    assert response.status_code == 404
    response = client.get(
        f"/banned_words?server_id={missing_server_id}",
        headers=auth_headers,
    )
    assert response.status_code == 404

    server_id = _create_server(client, auth_headers)

    role_ids = {}
    for role_name, permission in (
        ("Moderator", permissions.MODERATE_MEMBERS),
        ("Server manager", permissions.MANAGE_SERVER),
    ):
        role_response = client.post(
            f"/servers/{server_id}/roles/",
            data={"name": role_name},
            headers=auth_headers,
        )
        assert role_response.status_code == 201
        role_id = role_response.json()["data"]["id"]
        role = db.query(models.Role).filter(models.Role.id == uuid.UUID(role_id)).first()
        role.permissions = permission
        member = models.ServerMember(server_id=uuid.UUID(server_id), user_id=uuid.uuid4())
        db.add(member)
        db.flush()
        db.add(models.MemberRole(member_id=member.id, role_id=role.id))
        db.flush()
        role_ids[role_name] = {"headers": {"X-User-Id": str(member.user_id)}}

    moderator_headers = role_ids["Moderator"]["headers"]
    server_manager_headers = role_ids["Server manager"]["headers"]

    created = client.post(
        "/banned_words",
        json={"server_id": server_id, "word": "alpha"},
        headers=moderator_headers,
    )
    assert created.status_code == 201
    word_id = created.json()["data"]["id"]

    response = client.post(
        "/banned_words",
        json={"server_id": server_id, "word": "beta"},
        headers=server_manager_headers,
    )
    assert response.status_code == 403
    response = client.get(f"/banned_words?server_id={server_id}", headers=server_manager_headers)
    assert response.status_code == 403
    response = client.delete(
        f"/banned_words/{word_id}?server_id={server_id}",
        headers=server_manager_headers,
    )
    assert response.status_code == 403

    response = client.get(f"/banned_words?server_id={server_id}", headers=moderator_headers)
    assert response.status_code == 200
    response = client.delete(
        f"/banned_words/{word_id}?server_id={server_id}",
        headers=moderator_headers,
    )
    assert response.status_code == 204


def test_banned_words_returns_not_found_for_missing_word_or_server(
    client: TestClient, auth_headers: dict
):
    server_id = _create_server(client, auth_headers)
    missing_word_id = str(uuid.uuid4())
    response = client.delete(
        f"/banned_words/{missing_word_id}?server_id={server_id}",
        headers=auth_headers,
    )
    assert response.status_code == 404

    missing_server_id = str(uuid.uuid4())
    response = client.delete(
        f"/banned_words/{missing_word_id}?server_id={missing_server_id}",
        headers=auth_headers,
    )
    assert response.status_code == 404


def test_ban_word_rejects_invalid_body_and_word(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    invalid_requests = [
        {},
        {"server_id": server_id},
        {"word": "alpha"},
        {"server_id": "not-a-uuid", "word": "alpha"},
        {"server_id": server_id, "word": ""},
        {"server_id": server_id, "word": " "},
        {"server_id": server_id, "word": "x" * 21},
    ]

    for body in invalid_requests:
        response = client.post("/banned_words", json=body, headers=auth_headers)
        assert response.status_code == 422, body
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json()["status"] == 422
        assert response.json()["instance"] == "/banned_words"

    word_schema = client.get("/openapi.json").json()["components"]["schemas"]["BanWordRequest"][
        "properties"
    ]["word"]
    assert word_schema["minLength"] == 1
    assert word_schema["maxLength"] == 20


def test_banned_word_list_rejects_invalid_query_parameters(client: TestClient, auth_headers: dict):
    invalid_queries = [
        "",
        "?server_id=not-a-uuid",
        f"?server_id={uuid.uuid4()}&limit=0",
        f"?server_id={uuid.uuid4()}&limit=101",
        f"?server_id={uuid.uuid4()}&offset=-1",
        f"?server_id={uuid.uuid4()}&limit=abc",
    ]

    for query in invalid_queries:
        response = client.get(f"/banned_words{query}", headers=auth_headers)
        assert response.status_code == 422, query


def test_unban_word_rejects_invalid_path_and_query_parameters(
    client: TestClient, auth_headers: dict
):
    server_id = str(uuid.uuid4())
    invalid_requests = [
        ("/not-a-uuid", f"?server_id={server_id}"),
        (f"/{uuid.uuid4()}", ""),
        (f"/{uuid.uuid4()}", "?server_id=not-a-uuid"),
    ]

    for path, query in invalid_requests:
        response = client.delete(f"/banned_words{path}{query}", headers=auth_headers)
        assert response.status_code == 422, f"{path}{query}"
