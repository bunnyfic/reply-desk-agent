from __future__ import annotations

import base64
import binascii
import html
import json
import os
import re
import secrets
import time
import tomllib
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from authlib.integrations.starlette_client import OAuth
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
import httpx
from openai import APIError
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.sessions import SessionMiddleware

import credential_store
import llm_client
from prompts import build_system_prompt
from storage import (
    DEFAULTS,
    load_user_data,
    save_user_data,
    user_data_path_for_user,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SECRETS_FILE = PROJECT_ROOT / ".streamlit" / "secrets.toml"
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
load_dotenv(PROJECT_ROOT / ".env")
DEFAULT_FRONTEND_URL = (
    "/" if (FRONTEND_DIST / "index.html").is_file() else "http://localhost:5173/"
)
FRONTEND_URL = os.environ.get("FRONTEND_URL", DEFAULT_FRONTEND_URL)
GOOGLE_GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GOOGLE_LOGIN_SCOPE = f"openid email profile {GOOGLE_GMAIL_SCOPE}"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_MESSAGES_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"


def load_settings() -> dict[str, Any]:
    try:
        return tomllib.loads(SECRETS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise RuntimeError(
            "Could not read the local secrets file. Check its TOML syntax."
        ) from error


SETTINGS = load_settings()
AUTH_SETTINGS = (
    dict(SETTINGS.get("auth", {}))
    if isinstance(SETTINGS.get("auth", {}), Mapping)
    else {}
)
GROQ_SETTINGS = SETTINGS.get("groq", {})

for env_name, setting_name in (
    ("GOOGLE_CLIENT_ID", "client_id"),
    ("GOOGLE_CLIENT_SECRET", "client_secret"),
    ("GOOGLE_SERVER_METADATA_URL", "server_metadata_url"),
    ("GOOGLE_REDIRECT_URI", "redirect_uri"),
    ("SESSION_SECRET", "cookie_secret"),
):
    env_value = os.environ.get(env_name)
    if env_value and env_value.strip():
        AUTH_SETTINGS[setting_name] = env_value.strip()


def google_auth_configured() -> bool:
    if not isinstance(AUTH_SETTINGS, Mapping):
        return False
    return all(
        isinstance(AUTH_SETTINGS.get(field), str)
        and bool(AUTH_SETTINGS[field].strip())
        for field in (
            "client_id",
            "client_secret",
            "server_metadata_url",
            "cookie_secret",
        )
    )


def server_groq_key() -> str | None:
    environment_key = os.environ.get("GROQ_API_KEY")
    if environment_key and environment_key.strip():
        return environment_key.strip()
    if not isinstance(GROQ_SETTINGS, Mapping):
        raise RuntimeError("The [groq] secrets section must be a TOML table.")
    value = GROQ_SETTINGS.get("api_key")
    if value is None:
        return None
    if not isinstance(value, str):
        raise RuntimeError("The Groq API key must be text.")
    return value.strip() or None


oauth = OAuth()
if google_auth_configured():
    oauth.register(
        name="google",
        client_id=AUTH_SETTINGS["client_id"],
        client_secret=AUTH_SETTINGS["client_secret"],
        server_metadata_url=AUTH_SETTINGS["server_metadata_url"],
        client_kwargs={"scope": "openid email profile"},
    )

SESSION_SECRET = (
    AUTH_SETTINGS.get("cookie_secret")
    if isinstance(AUTH_SETTINGS, Mapping)
    else None
) or os.environ.get("SESSION_SECRET") or secrets.token_urlsafe(32)

app = FastAPI(title="Reply Desk API")
app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET,
    https_only=os.environ.get("COOKIE_SECURE", "").lower() == "true",
    same_site="lax",
    max_age=60 * 60 * 24 * 14,
)


class ProfileFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=120)
    role: str = Field(max_length=180)
    company: str = Field(max_length=180)
    signature: str = Field(max_length=4000)
    about: str = Field(max_length=4000)


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: ProfileFields
    signature_image: str = Field(default="", max_length=2_000_000)


class StyleFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(max_length=4000)
    behaviour: str = Field(max_length=4000)
    personality: str = Field(max_length=2000)
    tone: str = Field(max_length=2000)
    sample: str = Field(max_length=8000)


class StyleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    settings: StyleFields


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=30000)


class ChatRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=100)
    title: str = Field(max_length=200)
    updated_at: str = Field(max_length=100)
    messages: list[ChatMessage] = Field(max_length=200)


class ChatsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chats: list[ChatRecord] = Field(max_length=500)


class ApiKeyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_key: str = Field(min_length=1, max_length=1000)
    remember: bool = False


class ModelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_key: str | None = Field(default=None, max_length=1000)


class DraftRequest(ModelRequest):
    email: str = Field(min_length=1, max_length=30000)
    notes: str = Field(default="", max_length=5000)
    model: str = Field(min_length=1, max_length=200)
    profile: ProfileFields | None = None
    settings: StyleFields | None = None


class ApiKeyDeleteResponse(BaseModel):
    cleared: bool
    persistent: bool


def current_user(request: Request) -> dict[str, str]:
    user = request.session.get("user")
    if not isinstance(user, dict):
        raise HTTPException(status_code=401, detail="Sign in with Google to continue.")
    subject = user.get("sub")
    if not isinstance(subject, str) or not subject.strip():
        raise HTTPException(status_code=401, detail="Google sign-in is required.")
    return user


def user_profile_path(user: Mapping[str, str]) -> Path:
    return user_data_path_for_user(user["sub"])


def read_user_data(user: Mapping[str, str]) -> dict[str, Any]:
    try:
        return load_user_data(user_profile_path(user))
    except (OSError, json.JSONDecodeError) as error:
        raise HTTPException(
            status_code=500,
            detail="Your saved profile could not be read.",
        ) from error


def write_user_data(user: Mapping[str, str], data: dict[str, Any]) -> None:
    try:
        save_user_data(data, user_profile_path(user))
    except OSError as error:
        raise HTTPException(
            status_code=500,
            detail="Your profile could not be saved.",
        ) from error


def resolve_groq_key(user: Mapping[str, str], supplied_key: str | None) -> str:
    if supplied_key and supplied_key.strip():
        return supplied_key.strip()
    if credential_store.windows_credential_manager_available():
        try:
            personal_key = credential_store.load_groq_api_key(user["sub"])
        except credential_store.CredentialStoreError as error:
            raise HTTPException(
                status_code=503,
                detail="Could not read the saved personal key.",
            ) from error
        if personal_key:
            return personal_key
    key = server_groq_key()
    if key:
        return key
    raise HTTPException(
        status_code=400,
        detail="Enter a Groq key or configure GROQ_API_KEY in .env or local secrets.",
    )


def gmail_refresh_token(request: Request, user: Mapping[str, str]) -> str:
    session_token = request.session.get("gmail_refresh_token")
    if isinstance(session_token, str) and session_token.strip():
        return session_token.strip()
    if credential_store.windows_credential_manager_available():
        try:
            saved_token = credential_store.load_gmail_refresh_token(user["sub"])
        except credential_store.CredentialStoreError as error:
            raise HTTPException(
                status_code=503,
                detail="Could not read the saved Gmail access.",
            ) from error
        if saved_token:
            request.session["gmail_refresh_token"] = saved_token
            return saved_token
    raise HTTPException(
        status_code=403,
        detail="Gmail access is not connected. Sign in again and grant Gmail access.",
    )


def gmail_access_token(request: Request, force_refresh: bool = False) -> str:
    user = current_user(request)
    access_token = request.session.get("gmail_access_token")
    expires_at = request.session.get("gmail_access_expires_at")
    if (
        not force_refresh
        and isinstance(access_token, str)
        and access_token.strip()
        and isinstance(expires_at, (int, float))
        and expires_at > time.time() + 60
    ):
        return access_token.strip()
    refresh_token = gmail_refresh_token(request, user)
    try:
        response = httpx.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": AUTH_SETTINGS["client_id"],
                "client_secret": AUTH_SETTINGS["client_secret"],
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=20,
        )
    except httpx.HTTPError as error:
        raise HTTPException(
            status_code=502,
            detail="Google could not refresh Gmail access.",
        ) from error
    if response.status_code != 200:
        raise HTTPException(
            status_code=502,
            detail="Google could not refresh Gmail access. Sign in again.",
        )
    token = response.json()
    access_token = token.get("access_token")
    expires_in = token.get("expires_in")
    if not isinstance(access_token, str) or not access_token.strip():
        raise HTTPException(
            status_code=502,
            detail="Google did not return a Gmail access token.",
        )
    request.session["gmail_access_token"] = access_token.strip()
    request.session["gmail_access_expires_at"] = (
        time.time() + float(expires_in)
        if isinstance(expires_in, (int, float))
        else time.time() + 3500
    )
    return access_token.strip()


def decode_gmail_body(data: str) -> str:
    try:
        decoded = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
        return decoded.decode("utf-8", errors="replace")
    except (ValueError, binascii.Error):
        return ""


def html_to_text(value: str) -> str:
    value = re.sub(r"<br\s*/?>|</p>|</div>|</li>", "\n", value, flags=re.I)
    value = re.sub(r"<[^>]+>", "", value)
    return html.unescape(value).strip()


def gmail_payload_text(payload: Mapping[str, Any]) -> tuple[str, str]:
    mime_type = payload.get("mimeType")
    body = payload.get("body")
    data = body.get("data") if isinstance(body, Mapping) else None
    own_text = decode_gmail_body(data) if isinstance(data, str) else ""
    if mime_type == "text/plain" and own_text:
        return "text/plain", own_text
    if mime_type == "text/html" and own_text:
        return "text/html", own_text
    plain = ""
    html_text = ""
    parts = payload.get("parts")
    if isinstance(parts, list):
        for part in parts:
            if not isinstance(part, Mapping):
                continue
            kind, text = gmail_payload_text(part)
            if kind == "text/plain" and not plain:
                plain = text
            elif kind == "text/html" and not html_text:
                html_text = text
    if plain:
        return "text/plain", plain
    if html_text:
        return "text/html", html_text
    return "", ""


def gmail_message_record(message: Mapping[str, Any]) -> dict[str, Any]:
    payload = message.get("payload")
    payload = payload if isinstance(payload, Mapping) else {}
    headers = payload.get("headers")
    header_values: dict[str, str] = {}
    if isinstance(headers, list):
        for header in headers:
            if not isinstance(header, Mapping):
                continue
            name = header.get("name")
            value = header.get("value")
            if isinstance(name, str) and isinstance(value, str):
                header_values[name.lower()] = value
    kind, body = gmail_payload_text(payload)
    if kind == "text/html":
        body = html_to_text(body)
    return {
        "id": str(message.get("id") or ""),
        "thread_id": str(message.get("threadId") or ""),
        "subject": header_values.get("subject", "(No subject)"),
        "from": header_values.get("from", ""),
        "date": header_values.get("date", ""),
        "snippet": str(message.get("snippet") or ""),
        "body": body.strip(),
        "label_ids": message.get("labelIds", []),
        "is_unread": "UNREAD" in message.get("labelIds", []),
    }


@app.get("/api/auth-status")
def auth_status(request: Request) -> dict[str, bool]:
    user = request.session.get("user")
    authenticated = (
        isinstance(user, dict)
        and isinstance(user.get("sub"), str)
        and bool(user["sub"].strip())
    )
    return {
        "google_configured": google_auth_configured(),
        "authenticated": authenticated,
    }


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/auth/login")
async def google_login(request: Request):
    if not google_auth_configured():
        raise HTTPException(
            status_code=503,
            detail="Google OAuth is not configured in the local secrets file.",
        )
    redirect_uri = AUTH_SETTINGS.get("redirect_uri")
    if not isinstance(redirect_uri, str) or not redirect_uri.strip():
        redirect_uri = str(request.url_for("google_callback"))
    return await oauth.google.authorize_redirect(
        request,
        redirect_uri,
        scope=GOOGLE_LOGIN_SCOPE,
        access_type="offline",
        prompt="consent",
    )


@app.get("/oauth2callback", name="google_callback")
async def google_callback(request: Request):
    if not google_auth_configured():
        raise HTTPException(status_code=503, detail="Google OAuth is not configured.")
    try:
        token = await oauth.google.authorize_access_token(request)
    except Exception as error:
        raise HTTPException(
            status_code=401,
            detail="Google sign-in could not be completed. Check OAuth settings.",
        ) from error
    user_info = token.get("userinfo")
    if not isinstance(user_info, Mapping):
        raise HTTPException(
            status_code=401,
            detail="Google did not return verified profile information.",
        )
    subject = user_info.get("sub")
    if not isinstance(subject, str) or not subject.strip():
        raise HTTPException(status_code=401, detail="Google did not return a user ID.")

    request.session.clear()
    request.session["user"] = {
        "sub": subject,
        "name": str(user_info.get("name") or ""),
        "email": str(user_info.get("email") or ""),
        "picture": str(user_info.get("picture") or ""),
    }
    refresh_token = token.get("refresh_token")
    if isinstance(refresh_token, str) and refresh_token.strip():
        request.session["gmail_refresh_token"] = refresh_token.strip()
        try:
            credential_store.save_gmail_refresh_token(subject, refresh_token.strip())
        except credential_store.CredentialStoreError:
            pass
    access_token = token.get("access_token")
    expires_in = token.get("expires_in")
    if isinstance(access_token, str) and access_token.strip():
        request.session["gmail_access_token"] = access_token.strip()
        request.session["gmail_access_expires_at"] = (
            time.time() + float(expires_in)
            if isinstance(expires_in, (int, float))
            else time.time() + 3500
        )
    return RedirectResponse(FRONTEND_URL, status_code=303)


@app.get("/auth/logout")
def google_logout(request: Request):
    request.session.clear()
    return RedirectResponse(FRONTEND_URL, status_code=303)


@app.get("/api/me")
def get_me(request: Request) -> dict[str, Any]:
    user = current_user(request)
    data = read_user_data(user)
    key_storage_available = credential_store.windows_credential_manager_available()
    personal_key_saved = False
    if key_storage_available:
        try:
            personal_key_saved = (
                credential_store.load_groq_api_key(user["sub"]) is not None
            )
        except credential_store.CredentialStoreError as error:
            raise HTTPException(
                status_code=503,
                detail="Could not check the saved personal key.",
            ) from error

    return {
        "user": {
            "name": user.get("name", ""),
            "email": user.get("email", ""),
            "picture": user.get("picture", ""),
        },
        "profile": data["profile"],
        "settings": data["settings"],
        "signature_image": data["signature_image"],
        "chats": data.get("chats", []) if isinstance(data.get("chats"), list) else [],
        "api_key": {
            "personal_saved": personal_key_saved,
            "server_configured": bool(server_groq_key()),
            "credential_manager_available": key_storage_available,
        },
    }


@app.put("/api/profile")
def update_profile(payload: ProfileUpdate, request: Request) -> dict[str, bool]:
    user = current_user(request)
    if payload.signature_image:
        try:
            decoded = base64.b64decode(payload.signature_image, validate=True)
        except (ValueError, binascii.Error) as error:
            raise HTTPException(
                status_code=422,
                detail="Signature image must be valid base64 data.",
            ) from error
        if len(decoded) > 1_000_000:
            raise HTTPException(status_code=413, detail="Signature image is too large.")

    data = read_user_data(user)
    data["profile"] = payload.profile.model_dump()
    data["signature_image"] = payload.signature_image
    write_user_data(user, data)
    return {"saved": True}


@app.put("/api/style")
def update_style(payload: StyleUpdate, request: Request) -> dict[str, bool]:
    user = current_user(request)
    data = read_user_data(user)
    data["settings"] = payload.settings.model_dump()
    write_user_data(user, data)
    return {"saved": True}


@app.put("/api/chats")
def update_chats(payload: ChatsUpdate, request: Request) -> dict[str, bool]:
    user = current_user(request)
    data = read_user_data(user)
    data["chats"] = payload.model_dump()["chats"]
    write_user_data(user, data)
    return {"saved": True}


@app.post("/api/groq/key")
def save_personal_key(payload: ApiKeyInput, request: Request) -> dict[str, Any]:
    user = current_user(request)
    key = payload.api_key.strip()
    if not key:
        raise HTTPException(status_code=422, detail="Enter a Groq key.")
    available = credential_store.windows_credential_manager_available()
    if payload.remember:
        if not available:
            return {
                "saved": False,
                "persistent": False,
                "message": "Credential Manager is unavailable; the key stays in this browser session.",
            }
        try:
            credential_store.save_groq_api_key(user["sub"], key)
        except (credential_store.CredentialStoreError, ValueError) as error:
            raise HTTPException(
                status_code=503,
                detail="Could not save the key in Windows Credential Manager.",
            ) from error
        return {"saved": True, "persistent": True}
    return {"saved": True, "persistent": False}


@app.delete("/api/groq/key", response_model=ApiKeyDeleteResponse)
def clear_personal_key(request: Request):
    user = current_user(request)
    available = credential_store.windows_credential_manager_available()
    if not available:
        return {"cleared": True, "persistent": False}
    try:
        credential_store.clear_groq_api_key(user["sub"])
    except credential_store.CredentialStoreError as error:
        raise HTTPException(
            status_code=503,
            detail="Could not clear the key from Windows Credential Manager.",
        ) from error
    return {"cleared": True, "persistent": True}


@app.post("/api/groq/models")
def list_models(payload: ModelRequest, request: Request) -> list[str]:
    user = current_user(request)
    key = resolve_groq_key(user, payload.api_key)
    try:
        client = llm_client.create_groq_client(key)
        return llm_client.available_groq_models(client)
    except APIError as error:
        raise HTTPException(
            status_code=502,
            detail="Groq could not provide the model list. Check the key and network.",
        ) from error


@app.get("/api/gmail/messages")
def gmail_messages(
    request: Request,
    page_token: str = "",
    max_results: int = 20,
) -> dict[str, Any]:
    current_user(request)
    max_results = max(1, min(max_results, 50))
    access_token = gmail_access_token(request)
    params: dict[str, Any] = {
        "q": "-in:sent -in:drafts -in:chats",
        "maxResults": max_results,
    }
    if page_token.strip():
        params["pageToken"] = page_token.strip()
    try:
        response = httpx.get(
            GMAIL_MESSAGES_URL,
            params=params,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20,
        )
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail="Gmail could not be reached.") from error
    if response.status_code == 401:
        access_token = gmail_access_token(request, force_refresh=True)
        response = httpx.get(
            GMAIL_MESSAGES_URL,
            params=params,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20,
        )
    if response.status_code != 200:
        error_reason = ""
        try:
            error_body = response.json()
            error_reason = (
                error_body.get("error", {}).get("message", "")
                if isinstance(error_body, Mapping)
                else ""
            )
        except (ValueError, AttributeError):
            error_reason = response.text[:300]
        raise HTTPException(
            status_code=502,
            detail=(
                f"Gmail rejected the message list request "
                f"(HTTP {response.status_code}): {error_reason or 'No reason returned.'}"
            ),
        )
    data = response.json()
    message_ids = [
        item.get("id")
        for item in data.get("messages", [])
        if isinstance(item, Mapping) and isinstance(item.get("id"), str)
    ]

    def fetch_message(message_id: str) -> dict[str, Any] | None:
        try:
            message_response = httpx.get(
                f"{GMAIL_MESSAGES_URL}/{message_id}",
                params={"format": "full"},
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=20,
            )
        except httpx.HTTPError:
            return None
        if message_response.status_code != 200:
            return None
        message = message_response.json()
        return gmail_message_record(message) if isinstance(message, Mapping) else None

    with ThreadPoolExecutor(max_workers=min(8, len(message_ids) or 1)) as executor:
        messages = list(executor.map(fetch_message, message_ids))
    return {
        "messages": [message for message in messages if message is not None],
        "next_page_token": data.get("nextPageToken", ""),
        "result_size_estimate": data.get("resultSizeEstimate", 0),
    }


@app.post("/api/drafts")
def create_draft(payload: DraftRequest, request: Request) -> dict[str, str | None]:
    user = current_user(request)
    data = read_user_data(user)
    if payload.profile is not None and payload.settings is not None:
        data = {
            "profile": payload.profile.model_dump(),
            "settings": payload.settings.model_dump(),
            "signature_image": "",
            "chats": [],
        }
    key = resolve_groq_key(user, payload.api_key)
    try:
        client = llm_client.create_groq_client(key)
        draft = llm_client.draft_reply(
            client,
            payload.model,
            build_system_prompt(data),
            payload.email,
            payload.notes,
        )
    except APIError as error:
        raise HTTPException(
            status_code=502,
            detail="Groq could not generate the reply. Check the key and try again.",
        ) from error
    return {"draft": draft}


@app.get("/api/{unmatched_path:path}")
def unknown_api_route(unmatched_path: str):
    raise HTTPException(status_code=404, detail="API endpoint not found.")


@app.get("/")
def serve_frontend_root():
    index = FRONTEND_DIST / "index.html"
    if index.is_file():
        return FileResponse(index)
    return {
        "status": "ok",
        "message": "Start the React development server in frontend/ or build the frontend.",
    }


if (FRONTEND_DIST / "assets").is_dir():
    app.mount(
        "/assets",
        StaticFiles(directory=FRONTEND_DIST / "assets"),
        name="frontend-assets",
    )


@app.get("/{frontend_path:path}", include_in_schema=False)
def serve_frontend_path(frontend_path: str):
    if frontend_path.startswith(("api/", "auth/")):
        raise HTTPException(status_code=404, detail="Route not found.")
    index = FRONTEND_DIST / "index.html"
    if index.is_file():
        requested = (FRONTEND_DIST / frontend_path).resolve()
        if FRONTEND_DIST.resolve() in requested.parents and requested.is_file():
            return FileResponse(requested)
        return FileResponse(index)
    raise HTTPException(status_code=404, detail="React frontend has not been built.")
