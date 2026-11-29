import io
from unittest.mock import patch

from fastapi.testclient import TestClient


def _upload(client: TestClient, headers: dict, content: bytes, filename: str, content_type: str):
    return client.post(
        "/files/upload",
        files={"file": (filename, io.BytesIO(content), content_type)},
        headers=headers,
    )


def test_upload_ok(client: TestClient, auth_headers: dict):
    fake_result = {"secure_url": "https://res.cloudinary.com/demo/image/upload/v1/test.jpg"}
    with patch("cloudinary.uploader.upload", return_value=fake_result):
        res = _upload(client, auth_headers, b"fake-image-data", "photo.jpg", "image/jpeg")

    assert res.status_code == 200
    data = res.json()["data"]
    assert data["url"] == fake_result["secure_url"]
    assert data["filename"] == "photo.jpg"
    assert data["contentType"] == "image/jpeg"


def test_upload_unsupported_format(client: TestClient, auth_headers: dict):
    res = _upload(client, auth_headers, b"data", "script.exe", "application/exe")

    assert res.status_code == 422


def test_upload_file_too_large(client: TestClient, auth_headers: dict, monkeypatch):
    monkeypatch.setattr("app.routers.files.MAX_ATTACHMENT_SIZE_BYTES", 10)
    content = b"x" * 11

    res = _upload(client, auth_headers, content, "big.jpg", "image/jpeg")

    assert res.status_code == 422


def test_upload_cloudinary_timeout(client: TestClient, auth_headers: dict):
    with patch("cloudinary.uploader.upload", side_effect=TimeoutError):
        res = _upload(client, auth_headers, b"data", "photo.jpg", "image/jpeg")

    assert res.status_code == 504


def test_upload_cloudinary_error(client: TestClient, auth_headers: dict):
    with patch("cloudinary.uploader.upload", side_effect=Exception("cloudinary down")):
        res = _upload(client, auth_headers, b"data", "photo.jpg", "image/jpeg")

    assert res.status_code == 503
