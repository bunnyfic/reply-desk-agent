from __future__ import annotations

import base64
import binascii
import json
import os
import secrets
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from authlib.integrations.starlette_client import OAuth
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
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
    return await oauth.google.authorize_redirect(request, redirect_uri)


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
