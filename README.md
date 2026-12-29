<div align="center">

# ✉️ Reply Desk

**Reads your Gmail and drafts personalised email replies with AI.**

<p>
  <img src="https://cdn.simpleicons.org/react/61DAFB" width="28" height="28" alt="React" title="React">
  &nbsp;&nbsp;
  <img src="https://cdn.simpleicons.org/typescript/3178C6" width="28" height="28" alt="TypeScript" title="TypeScript">
  &nbsp;&nbsp;
  <img src="https://cdn.simpleicons.org/vite/646CFF" width="28" height="28" alt="Vite" title="Vite">
  &nbsp;&nbsp;
  <img src="https://cdn.simpleicons.org/fastapi/009688" width="28" height="28" alt="FastAPI" title="FastAPI">
  &nbsp;&nbsp;
  <img src="https://cdn.simpleicons.org/python/3776AB" width="28" height="28" alt="Python" title="Python">
  &nbsp;&nbsp;
  <img src="https://cdn.simpleicons.org/google/4285F4" width="28" height="28" alt="Google OAuth" title="Google OAuth">
  &nbsp;&nbsp;
  <img src="https://cdn.simpleicons.org/gmail/EA4335" width="28" height="28" alt="Gmail API" title="Gmail API">
  &nbsp;&nbsp;
  <img src="https://github.com/groq.png?size=56" width="28" height="28" alt="Groq" title="Groq">
  &nbsp;&nbsp;
  <img src="https://cdn.simpleicons.org/vercel/888888" width="28" height="28" alt="Vercel" title="Vercel">
</p>

[**Live app**](https://reply-desk-agent.vercel.app)

</div>

## Features

- Sign in with Google
- Read received Gmail messages (read-only access)
- Draft, edit, regenerate and copy replies in a chat-style screen
- Set your profile, tone, personality, writing sample and signature
- Light and dark themes

Reply Desk never sends, deletes or changes your email.

## How it works

1. Pick a Gmail message or paste an email.
2. Reply Desk sends it to Groq with your profile and style settings, so the reply is personalised.
3. Review, edit and copy the draft.

## Run locally

You need Python 3.11+, Node.js 20.19+, a Google OAuth web client with the Gmail API enabled, and a Groq API key.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
cd frontend
npm install
cd ..
```

Create `.env`:

```dotenv
GROQ_API_KEY=your-groq-key
```

Create `.streamlit/secrets.toml`:

```toml
[auth]
redirect_uri = "http://localhost:8501/oauth2callback"
cookie_secret = "a-long-random-value"
client_id = "your-google-client-id"
client_secret = "your-google-client-secret"
server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"
```

Start the backend:

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --port 8501 --reload
```

In a second terminal, start the frontend and open http://localhost:5173:

```powershell
cd frontend
npm run dev
```

## Deploy on Vercel

Import the repository and add these environment variables:

| Name | Value |
|---|---|
| `GOOGLE_CLIENT_ID` | OAuth client ID |
| `GOOGLE_CLIENT_SECRET` | OAuth client secret |
| `GOOGLE_SERVER_METADATA_URL` | `https://accounts.google.com/.well-known/openid-configuration` |
| `GOOGLE_REDIRECT_URI` | `https://your-app.vercel.app/oauth2callback` |
| `SESSION_SECRET` | long random text |
| `FRONTEND_URL` | `https://your-app.vercel.app/` |
| `COOKIE_SECURE` | `true` |
| `GROQ_API_KEY` | Groq API key |

Add the same redirect URI to your Google OAuth client.

## Project structure

```text
api/        Vercel entry point
backend/    FastAPI routes, Google sign-in, Gmail API
frontend/   React app
tests/      Python tests
prompts.py  AI instructions
llm_client.py  Groq client
```

## Privacy

- Profiles and chats are saved in your browser, so they don't sync across devices.
- An email is sent to Groq only when you ask for a draft.
- Never commit `.env` or `secrets.toml`.
