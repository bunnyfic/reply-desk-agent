import base64
import json

import pytest
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner

import backend.main as backend
import credential_store
import llm_client
from storage import DEFAULTS, load_user_data, save_user_data


@pytest.fixture(autouse=True)
def clear_groq_environment_key(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)


def signed_in_client(user_id="google-sub-test"):
    client = TestClient(backend.app)
    session = {
        "user": {
            "sub": user_id,
            "name": "Test User",
            "email": "test@example.test",
            "picture": "",
        }
    }
    session_bytes = base64.b64encode(json.dumps(session).encode("utf-8"))
    cookie = TimestampSigner(backend.SESSION_SECRET).sign(session_bytes).decode("utf-8")
    client.cookies.set("session", cookie)
    return client


def test_api_requires_google_login():
    response = TestClient(backend.app).get("/api/me")

    assert response.status_code == 401


def test_auth_status_is_available_before_sign_in(monkeypatch):
    monkeypatch.setattr(backend, "google_auth_configured", lambda: True)

    response = TestClient(backend.app).get("/api/auth-status")

    assert response.status_code == 200
    assert response.json() == {
        "google_configured": True,
        "authenticated": False,
    }


def test_me_returns_signed_in_profile_without_secret_values(tmp_path, monkeypatch):
    profile_file = tmp_path / "profile.json"
    monkeypatch.setattr(backend, "user_profile_path", lambda _user: profile_file)
    monkeypatch.setattr(
        credential_store,
        "windows_credential_manager_available",
        lambda: False,
    )
    monkeypatch.setattr(backend, "GROQ_SETTINGS", {"api_key": "test-secret-not-real"})
    client = signed_in_client()

    response = client.get("/api/me")
    payload = response.json()

    assert response.status_code == 200
    assert payload["user"]["email"] == "test@example.test"
    assert payload["profile"] == DEFAULTS["profile"]
    assert payload["api_key"]["server_configured"] is True
    assert "test-secret-not-real" not in response.text


def test_profile_and_style_are_saved_to_user_specific_storage(tmp_path, monkeypatch):
    profile_file = tmp_path / "profile.json"
    monkeypatch.setattr(backend, "user_profile_path", lambda _user: profile_file)
    client = signed_in_client()
    profile = {**DEFAULTS["profile"], "name": "Test User"}
    image = base64.b64encode(b"signature-image").decode("ascii")

    profile_response = client.put(
        "/api/profile",
        json={"profile": profile, "signature_image": image},
    )
    settings = {**DEFAULTS["settings"], "tone": "Friendly"}
    style_response = client.put("/api/style", json={"settings": settings})

    saved = load_user_data(profile_file)
    assert profile_response.status_code == 200
    assert style_response.status_code == 200
    assert saved["profile"] == profile
    assert saved["signature_image"] == image
    assert saved["settings"] == settings


def test_chat_history_is_saved_to_the_signed_in_profile(tmp_path, monkeypatch):
    profile_file = tmp_path / "profile.json"
    monkeypatch.setattr(backend, "user_profile_path", lambda _user: profile_file)
    chats = [{
        "id": "chat-1",
        "title": "Project review",
        "updated_at": "2026-12-28T00:00:00Z",
        "messages": [
            {"role": "user", "content": "Can Friday work?"},
            {"role": "assistant", "content": "Thanks for asking."},
        ],
    }]

    response = signed_in_client().put("/api/chats", json={"chats": chats})

    assert response.status_code == 200
    assert load_user_data(profile_file)["chats"] == chats


def test_groq_model_request_uses_personal_key_before_shared_key(monkeypatch):
    client_object = object()
    received_keys = []
    monkeypatch.setattr(backend, "GROQ_SETTINGS", {"api_key": "test-server-key"})
    monkeypatch.setattr(
        credential_store,
        "windows_credential_manager_available",
        lambda: False,
    )
    monkeypatch.setattr(
        llm_client,
        "create_groq_client",
        lambda key: (received_keys.append(key), client_object)[1],
    )
    monkeypatch.setattr(
        llm_client,
        "available_groq_models",
        lambda client: ["mock-model"],
    )
    client = signed_in_client()

    response = client.post(
        "/api/groq/models",
        json={"api_key": "test-personal-key"},
    )

    assert response.status_code == 200
    assert response.json() == ["mock-model"]
    assert received_keys == ["test-personal-key"]
    assert "test-personal-key" not in response.text


def test_shared_groq_key_is_used_without_returning_it(monkeypatch):
    client_object = object()
    received_keys = []
    monkeypatch.setattr(backend, "GROQ_SETTINGS", {"api_key": "test-server-key"})
    monkeypatch.setattr(
        credential_store,
        "windows_credential_manager_available",
        lambda: False,
    )
    monkeypatch.setattr(
        llm_client,
        "create_groq_client",
        lambda key: (received_keys.append(key), client_object)[1],
    )
    monkeypatch.setattr(
        llm_client,
        "available_groq_models",
        lambda client: ["mock-model"],
    )

    response = signed_in_client().post("/api/groq/models", json={})

    assert response.status_code == 200
    assert response.json() == ["mock-model"]
    assert received_keys == ["test-server-key"]
    assert "test-server-key" not in response.text


def test_environment_groq_key_precedes_toml_fallback(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-env-key")
    monkeypatch.setattr(backend, "GROQ_SETTINGS", {"api_key": "test-toml-key"})

    assert backend.server_groq_key() == "test-env-key"


def test_draft_endpoint_calls_client_without_real_api(monkeypatch):
    client_object = object()
    monkeypatch.setattr(backend, "GROQ_SETTINGS", {"api_key": "test-server-key"})
    monkeypatch.setattr(
        backend,
        "read_user_data",
        lambda _user: {
            **DEFAULTS,
            "profile": {**DEFAULTS["profile"], "name": "Test User"},
        },
    )
    monkeypatch.setattr(
        credential_store,
        "windows_credential_manager_available",
        lambda: False,
    )
    monkeypatch.setattr(
        llm_client,
        "create_groq_client",
        lambda _key: client_object,
    )
    monkeypatch.setattr(
        llm_client,
        "draft_reply",
        lambda client, model, prompt, email, notes: "Subject: Re: Test\n\nThanks.",
    )

    response = signed_in_client().post(
        "/api/drafts",
        json={
            "email": "Please review the attached note.",
            "notes": "Acknowledge receipt",
            "model": "mock-model",
        },
    )

    assert response.status_code == 200
    assert response.json()["draft"].startswith("Subject:")
