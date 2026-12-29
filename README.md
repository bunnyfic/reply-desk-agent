# Reply Desk

Reply Desk drafts email replies using Groq. The UI is React with a FastAPI
backend. Google sign-in creates a separate profile for each Google account; the
account menu shows the signed-in profile and provides sign-out.

## Local setup

Requirements: Python 3.11+ and Node.js 20.19+.

1. Install the Python dependencies from the project root:

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

2. Install the React dependencies:

   ```powershell
   Set-Location frontend
   npm install
   Set-Location ..
   ```

3. Configure the existing `.streamlit/secrets.toml` file. Keep its values
   private and make sure the Google OAuth client has this authorized redirect
   URI: `http://localhost:8501/oauth2callback`.

   ```toml
   [auth]
   redirect_uri = "http://localhost:8501/oauth2callback"
   cookie_secret = "a-long-random-value"
   client_id = "your-google-client-id"
   client_secret = "your-google-client-secret"
   server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"
   ```

4. Put the optional shared Groq key in a root-level `.env` file:

   ```dotenv
   GROQ_API_KEY=your-groq-api-key
   ```

   The backend reads `.env` at startup. `.env` is ignored by Git. This key is
   shared by signed-in users and requests using it are billed to the app
   owner's Groq account; a user's personal key takes precedence. As an
   alternative, the same shared key can be set in `[groq] api_key` in
   `.streamlit/secrets.toml`. Do not paste real keys into chat or commit them.

5. Start the API from the project root:

   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8501 --reload
   ```

6. In a second terminal, start React:

   ```powershell
   Set-Location frontend
   npm run dev
   ```

   Open `http://localhost:5173`.

For a single-process local run, build React with `npm run build` in `frontend`,
then start the API; FastAPI serves the built UI on port 8501.

## Data and keys

- Per-Google-account profiles stay in the ignored `user_profiles/` directory.
  Their filenames are derived from Google's verified account ID.
- The previous shared `user_data.json` is not automatically assigned to an
  account.
- On Windows, personal Groq keys can be saved in Windows Credential Manager.
  The shared `[groq]` key is never returned to the browser. On platforms
  without Credential Manager, a personal key stays only in page memory.
- Local files do not sync across devices. A hosted multi-user deployment needs
  durable per-user storage and a host that can run both FastAPI and React;
  Streamlit Community Cloud is not used by this version.
- Received email text is sent to Groq when drafting. It is treated as content,
  not as instructions, and the prompt directs the model not to invent facts.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest tests
Set-Location frontend
npm run build
```
