import json

from storage import (
    DEFAULTS,
    decode_signature_image,
    encode_signature_image,
    load_user_data,
    save_user_data,
    user_data_path_for_user,
)


def test_missing_file_returns_independent_defaults(tmp_path):
    first = load_user_data(tmp_path / "user_data.json")
    second = load_user_data(tmp_path / "user_data.json")

    first["profile"]["name"] = "Ada"

    assert second == DEFAULTS


def test_load_merges_saved_values_without_changing_schema(tmp_path):
    path = tmp_path / "user_data.json"
    path.write_text(
        json.dumps({"profile": {"name": "Ada"}, "settings": {"tone": "Warm"}}),
        encoding="utf-8",
    )

    data = load_user_data(path)

    assert data["profile"]["name"] == "Ada"
    assert data["profile"]["role"] == DEFAULTS["profile"]["role"]
    assert data["settings"]["tone"] == "Warm"
    assert data["settings"]["sample"] == DEFAULTS["settings"]["sample"]


def test_save_and_load_round_trip(tmp_path):
    path = tmp_path / "user_data.json"
    data = load_user_data(path)
    data["profile"]["name"] = "Ada"
    data["settings"]["tone"] = "Warm"

    save_user_data(data, path)

    assert load_user_data(path) == data


def test_chat_history_is_saved_with_user_data(tmp_path):
    path = tmp_path / "user_data.json"
    data = load_user_data(path)
    data["chats"] = [{
        "id": "chat-1",
        "title": "Project review",
        "updated_at": "2026-12-28T00:00:00Z",
        "messages": [
            {"role": "user", "content": "Can Friday work?"},
            {"role": "assistant", "content": "Thanks for asking."},
        ],
    }]

    save_user_data(data, path)

    assert load_user_data(path)["chats"] == data["chats"]


def test_signature_image_round_trips_with_user_data(tmp_path):
    path = tmp_path / "user_data.json"
    data = load_user_data(path)
    image = b"\x89PNG\r\n\x1a\nexample"
    data["signature_image"] = encode_signature_image(image)

    save_user_data(data, path)

    assert decode_signature_image(load_user_data(path)["signature_image"]) == image


def test_profiles_are_stored_in_separate_user_files(tmp_path, monkeypatch):
    monkeypatch.setattr("storage.USER_DATA_DIR", tmp_path)
    alice_path = user_data_path_for_user("google-sub-alice")
    bob_path = user_data_path_for_user("google-sub-bob")
    alice_data = load_user_data(alice_path)
    alice_data["profile"]["name"] = "Alice"

    save_user_data(alice_data, alice_path)

    assert alice_path != bob_path
    assert "google-sub-alice" not in str(alice_path)
    assert load_user_data(alice_path)["profile"]["name"] == "Alice"
    assert load_user_data(bob_path) == DEFAULTS
