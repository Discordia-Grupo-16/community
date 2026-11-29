def test_livez(client):
    response = client.get("/livez")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_ok(client):
    response = client.get("/readyz")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["checks"]["db"] == "ok"


def test_readyz_503_db(client, monkeypatch):
    import app.main as main_module

    def _fail():
        raise Exception("db down")

    monkeypatch.setattr(main_module.engine, "connect", _fail)
    response = client.get("/readyz")
    assert response.status_code == 503
    data = response.json()
    assert data["status"] == "fail"
    assert data["checks"]["db"] == "fail"


def test_readyz_503_bus(client, monkeypatch):
    import app.main as main_module

    class _DisconnectedBus:
        @property
        def is_connected(self) -> bool:
            return False

    monkeypatch.setattr(main_module.settings, "event_bus_enabled", True)
    client.app.state.bus_client = _DisconnectedBus()
    response = client.get("/readyz")
    assert response.status_code == 503
    data = response.json()
    assert data["status"] == "fail"
    assert data["checks"]["bus"] == "fail"
