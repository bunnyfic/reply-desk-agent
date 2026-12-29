import base64
import hashlib
import json
import os
from copy import deepcopy
from pathlib import Path

DATA_FILE = Path(__file__).with_name("user_data.json")
USER_DATA_DIR = Path(__file__).with_name("user_profiles")
DEFAULTS = {
    "profile": {
        "name": "",
        "role": "",
        "company": "",
        "signature": "",
        "about": "",
    },
    "settings": {
        "prompt": "You write email replies on behalf of the user.",
        "behaviour": "Answer every question in the email. Keep it concise. Never invent facts, dates or promises; put [placeholders] for missing details.",
        "personality": "Helpful, confident and considerate.",
        "tone": "Professional and friendly",
        "sample": "",
    },
    "signature_image": "",
    "chats": [],
}


def user_data_path_for_user(user_id: str) -> Path:
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError("A signed-in user is required to locate profile data.")
    digest = hashlib.sha256(user_id.encode("utf-8")).hexdigest()
    return USER_DATA_DIR / f"{digest}.json"


def load_user_data(path: Path = DATA_FILE) -> dict:
    data = deepcopy(DEFAULTS)
    postgres_url = os.environ.get("POSTGRES_URL")
    if postgres_url:
        import psycopg2

        key = path.stem
        with psycopg2.connect(postgres_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    CREATE TABLE IF NOT EXISTS reply_desk_user_data (
                        key TEXT PRIMARY KEY,
                        data JSONB NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                    """
                )
                cursor.execute(
                    "SELECT data FROM reply_desk_user_data WHERE key = %s",
                    (key,),
                )
                row = cursor.fetchone()
        if row:
            saved = row[0] if isinstance(row[0], dict) else json.loads(row[0])
            for part in data:
                if part not in saved:
                    continue
                if isinstance(data[part], dict):
                    data[part].update(saved[part])
                else:
                    data[part] = saved[part]
        return data

    if path.exists():
        saved = json.loads(path.read_text(encoding="utf-8"))
        for part in data:
            if part not in saved:
                continue
            if isinstance(data[part], dict):
                data[part].update(saved[part])
            else:
                data[part] = saved[part]
    return data


def save_user_data(data: dict, path: Path = DATA_FILE) -> None:
    postgres_url = os.environ.get("POSTGRES_URL")
    if postgres_url:
        import psycopg2
        from psycopg2.extras import Json

        key = path.stem
        with psycopg2.connect(postgres_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    CREATE TABLE IF NOT EXISTS reply_desk_user_data (
                        key TEXT PRIMARY KEY,
                        data JSONB NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                    """
                )
                cursor.execute(
                    """
                    INSERT INTO reply_desk_user_data (key, data)
                    VALUES (%s, %s)
                    ON CONFLICT (key) DO UPDATE
                    SET data = EXCLUDED.data, updated_at = NOW()
                    """,
                    (key, Json(data)),
                )
        return

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def encode_signature_image(image: bytes) -> str:
    return base64.b64encode(image).decode("ascii")


def decode_signature_image(image: str) -> bytes:
    return base64.b64decode(image, validate=True)
