import hashlib
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.api.deps import get_submission_repository
from app.config import settings
from app.main import app


class FakeRepository:
    def __init__(self):
        self.submissions = {}

    async def find_by_fingerprint(self, sha256, options_hash):
        return self.submissions.get((sha256, options_hash))

    async def add(self, submission):
        key = (submission.sha256, submission.options_hash)
        return self.submissions.setdefault(key, submission)


@pytest.fixture
def upload_client(tmp_path, monkeypatch):
    repository = FakeRepository()

    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(settings, "max_upload_size", 1024 * 1024)

    app.dependency_overrides[get_submission_repository] = lambda: repository

    try:
        yield TestClient(app), repository, tmp_path
    finally:
        app.dependency_overrides.pop(get_submission_repository, None)


def image_bytes(image_format="PNG"):
    buffer = BytesIO()
    Image.new("RGB", (10, 10), "red").save(
        buffer, format=image_format
    )
    return buffer.getvalue()


def send_image(client, content, filename="test.png", data=None):
    return client.post(
        "/api/upload",
        files={"file": (filename, content, "image/png")},
        data=data or {},
    )


@pytest.mark.parametrize(
    ("image_format", "mime"),
    [
        ("PNG", "image/png"),
        ("JPEG", "image/jpeg"),
        ("BMP", "image/bmp"),
        ("GIF", "image/gif"),
        ("WEBP", "image/webp"),
        ("TIFF", "image/tiff"),
    ],
)
def test_supported_images(upload_client, image_format, mime):
    client, repository, directory = upload_client
    content = image_bytes(image_format)

    response = send_image(client, content)
    assert response.status_code == 200

    result = response.json()
    sha256 = hashlib.sha256(content).hexdigest()

    assert result["sha256"] == sha256
    assert result["status"] == "queued"
    assert result["submission_id"]
    assert (directory / f"{sha256}.bin").read_bytes() == content

    submission = next(iter(repository.submissions.values()))
    assert submission.mime == mime
    assert submission.size == len(content)


def test_disguised_executable_rejected(upload_client):
    client, repository, directory = upload_client

    response = send_image(client, b"MZ" + b"\x00" * 100)

    assert response.status_code == 415
    assert not repository.submissions
    assert not list(directory.iterdir())


def test_empty_file_rejected(upload_client):
    client, repository, directory = upload_client

    response = send_image(client, b"")

    assert response.status_code == 415
    assert not repository.submissions
    assert not list(directory.iterdir())


def test_oversized_file_rejected(upload_client, monkeypatch):
    client, repository, directory = upload_client
    monkeypatch.setattr(settings, "max_upload_size", 64)

    response = send_image(client, image_bytes())

    assert response.status_code == 413
    assert not repository.submissions
    assert not list(directory.iterdir())


def test_oversized_request_rejected(upload_client, monkeypatch):
    client, repository, directory = upload_client
    monkeypatch.setattr(settings, "max_upload_size", 64)

    response = send_image(client, b"x" * (2 * 1024 * 1024))

    assert response.status_code == 413
    assert not repository.submissions
    assert not list(directory.iterdir())


def test_path_traversal_is_harmless(upload_client):
    client, repository, directory = upload_client
    content = image_bytes()

    response = send_image(client, content, "../../x.png")

    assert response.status_code == 200

    sha256 = hashlib.sha256(content).hexdigest()
    assert list(directory.iterdir()) == [
        directory / f"{sha256}.bin"
    ]

    submission = next(iter(repository.submissions.values()))
    assert submission.filename == "x.png"


def test_identical_upload_is_deduplicated(upload_client):
    client, repository, directory = upload_client
    content = image_bytes()

    first = send_image(client, content)
    second = send_image(client, content, "another.png")

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert len(repository.submissions) == 1
    assert len(list(directory.iterdir())) == 1


def test_different_options_create_new_submission(upload_client):
    client, repository, directory = upload_client
    content = image_bytes()

    first = send_image(client, content)
    second = send_image(client, content, data={"deep": "true"})

    assert first.status_code == second.status_code == 200
    assert first.json()["sha256"] == second.json()["sha256"]
    assert first.json()["submission_id"] != second.json()["submission_id"]
    assert len(repository.submissions) == 2
    assert len(list(directory.iterdir())) == 1


def test_password_not_logged_or_returned(upload_client, caplog):
    client, repository, _ = upload_client
    password = "test-secret-password-123"

    response = send_image(
        client,
        image_bytes(),
        data={"password": password},
    )

    assert response.status_code == 200
    assert password not in response.text
    assert password not in caplog.text
    assert len(repository.submissions) == 1


def test_different_passwords_create_new_submission(upload_client):
    client, repository, _ = upload_client
    content = image_bytes()

    first = send_image(client, content, data={"password": "first"})
    second = send_image(client, content, data={"password": "second"})

    assert first.status_code == second.status_code == 200
    assert first.json()["submission_id"] != second.json()["submission_id"]
    assert len(repository.submissions) == 2


def test_chunked_request_limit(upload_client, monkeypatch):
    client, repository, directory = upload_client
    monkeypatch.setattr(settings, "max_upload_size", 64)

    def chunks():
        yield (
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="file"; '
            b'filename="test.png"\r\n'
            b"Content-Type: image/png\r\n\r\n"
        )
        for _ in range(32):
            yield b"x" * 65536
        yield b"\r\n--boundary--\r\n"

    response = client.post(
        "/api/upload",
        content=chunks(),
        headers={
            "Content-Type": "multipart/form-data; boundary=boundary"
        },
    )

    assert response.status_code == 413
    assert not repository.submissions
    assert not list(directory.iterdir())


def test_same_password_deduplicates(upload_client):
    client, repository, _ = upload_client
    content = image_bytes()
    options = {"password": "sample-password", "deep": "true"}

    first = send_image(client, content, data=options)
    second = send_image(client, content, data=options)

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert len(repository.submissions) == 1


def test_invalid_deep_option(upload_client):
    client, repository, directory = upload_client

    response = send_image(
        client,
        image_bytes(),
        data={"deep": "invalid"},
    )

    assert response.status_code == 422
    assert not repository.submissions
    assert not list(directory.iterdir())
