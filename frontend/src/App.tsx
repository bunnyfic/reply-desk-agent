import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
} from "react";

type Workspace = "reply" | "profile";
type Theme = "light" | "dark";
type MobileDrawer = "chats" | "gmail" | null;

type UserInfo = {
  name: string;
  email: string;
  picture: string;
};

type Profile = {
  name: string;
  role: string;
  company: string;
  signature: string;
  about: string;
};

type StyleSettings = {
  prompt: string;
  behaviour: string;
  personality: string;
  tone: string;
  sample: string;
};

type KeyStatus = {
  personal_saved: boolean;
  server_configured: boolean;
  credential_manager_available: boolean;
};

type MeResponse = {
  user: UserInfo;
  profile: Profile;
  settings: StyleSettings;
  signature_image: string;
  chats: ChatRecord[];
  api_key: KeyStatus;
};

type BrowserData = {
  profile: Profile;
  settings: StyleSettings;
  signature_image: string;
  chats: ChatRecord[];
};

type ChatMessage = {
  role: "user" | "assistant";
  content: string;
};

type ChatRecord = {
  id: string;
  title: string;
  updated_at: string;
  messages: ChatMessage[];
};

type GmailMessage = {
  id: string;
  thread_id: string;
  subject: string;
  from: string;
  date: string;
  snippet: string;
  body: string;
  label_ids: string[];
  is_unread: boolean;
};

type GmailResponse = {
  messages: GmailMessage[];
  next_page_token: string;
  result_size_estimate: number;
};

type ApiError = {
  detail?: string;
};

async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(path, {
    ...init,
    headers,
    credentials: "include",
  });
  const body: unknown = await response.json().catch(() => ({}));
  if (!response.ok) {
    const message =
      typeof body === "object" &&
      body !== null &&
      "detail" in body &&
      typeof (body as ApiError).detail === "string"
        ? (body as ApiError).detail
        : "The request could not be completed.";
    throw new Error(message);
  }
  return body as T;
}

function initials(name: string, email: string): string {
  const source = name.trim() || email.trim();
  return source
    .split(/[\s@.]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() ?? "")
    .join("");
}

function gmailDate(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(date);
}

function imageDataUrl(encoded: string): string {
  const contentType = encoded.startsWith("/9j/") ? "image/jpeg" : "image/png";
  return `data:${contentType};base64,${encoded}`;
}

function browserStore(): Promise<IDBObjectStore> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open("reply-desk-browser", 1);
    request.onupgradeneeded = () => {
      const database = request.result;
      if (!database.objectStoreNames.contains("accounts")) {
        database.createObjectStore("accounts");
      }
    };
    request.onerror = () => reject(request.error ?? new Error("Could not open browser storage."));
    request.onblocked = () => reject(new Error("Browser storage is blocked."));
    request.onsuccess = () => {
      const transaction = request.result.transaction("accounts", "readwrite");
      resolve(transaction.objectStore("accounts"));
    };
  });
}

async function loadBrowserData(userId: string): Promise<BrowserData | null> {
  const store = await browserStore();
  return new Promise((resolve, reject) => {
    const request = store.get(userId);
    request.onerror = () => reject(request.error ?? new Error("Could not read browser data."));
    request.onsuccess = () => resolve((request.result as BrowserData | undefined) ?? null);
  });
}

async function saveBrowserData(userId: string, data: BrowserData): Promise<void> {
  const store = await browserStore();
  return new Promise((resolve, reject) => {
    const request = store.put(data, userId);
    request.onerror = () => reject(request.error ?? new Error("Could not save browser data."));
    request.onsuccess = () => resolve();
  });
}

function App() {
  const [session, setSession] = useState<MeResponse | null>(null);
  const [authConfigured, setAuthConfigured] = useState(false);
  const [loading, setLoading] = useState(true);
  const [workspace, setWorkspace] = useState<Workspace>("reply");
  const [theme, setTheme] = useState<Theme>(
    () => (localStorage.getItem("reply-desk-theme") as Theme) || "light",
  );
  const [personalKey, setPersonalKey] = useState("");
  const [models, setModels] = useState<string[]>([]);
  const [model, setModel] = useState("openai/gpt-oss-120b");
  const [email, setEmail] = useState("");
  const [conversationEmail, setConversationEmail] = useState("");
  const [notes, setNotes] = useState("");
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [authTab, setAuthTab] = useState<"signin" | "signup">("signin");
  const [chats, setChats] = useState<ChatRecord[]>([]);
  const [activeChatId, setActiveChatId] = useState("");
  const [guidanceOpen, setGuidanceOpen] = useState(false);
  const [gmailMessages, setGmailMessages] = useState<GmailMessage[]>([]);
  const [gmailNextPageToken, setGmailNextPageToken] = useState("");
  const [gmailLoading, setGmailLoading] = useState(false);
  const [gmailConnected, setGmailConnected] = useState(true);
  const [gmailError, setGmailError] = useState("");
  const [mobileDrawer, setMobileDrawer] = useState<MobileDrawer>(null);
  const [chatPanelOpen, setChatPanelOpen] = useState(true);
  const [gmailPanelOpen, setGmailPanelOpen] = useState(true);
  const conversationFeed = useRef<HTMLDivElement>(null);
  const draftEditor = useRef<HTMLTextAreaElement>(null);
  const emailEditor = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("reply-desk-theme", theme);
  }, [theme]);

  useEffect(() => {
    if (session?.user.email) void loadGmail(true);
  }, [session?.user.email]);

  useEffect(() => {
    let active = true;
    async function loadSession() {
      try {
        const status = await api<{
          google_configured: boolean;
          authenticated: boolean;
        }>("/api/auth-status");
        if (!active) return;
        setAuthConfigured(status.google_configured);
        if (!status.authenticated) return;

        const result = await api<MeResponse>("/api/me");
        if (!active) return;
        let browserData: BrowserData | null = null;
        try {
          browserData = await loadBrowserData(result.user.email || result.user.name);
        } catch (storageError) {
          if (active) {
            setError(
              storageError instanceof Error
                ? storageError.message
                : "Could not read browser storage.",
            );
          }
        }
        const mergedResult = browserData
          ? {
              ...result,
              profile: browserData.profile,
              settings: browserData.settings,
              signature_image: browserData.signature_image,
              chats: browserData.chats,
            }
          : result;
        setSession(mergedResult);
        const savedChats = Array.isArray(mergedResult.chats)
          ? mergedResult.chats
          : [];
        setChats(savedChats);
        if (savedChats.length) setActiveChatId(savedChats[0].id);
        if (result.api_key.personal_saved || result.api_key.server_configured) {
          try {
            const availableModels = await api<string[]>("/api/groq/models", {
              method: "POST",
              body: JSON.stringify({}),
            });
            if (active && availableModels.length) {
              setModels(availableModels);
              setModel(
                availableModels.includes("openai/gpt-oss-120b")
                  ? "openai/gpt-oss-120b"
                  : availableModels[0],
              );
            }
          } catch (loadError) {
            if (active) {
              setError(
                loadError instanceof Error
                  ? loadError.message
                  : "Could not load Groq models.",
              );
            }
          }
        }
      } catch (loadError) {
        if (active) {
          setError(
            loadError instanceof Error
              ? loadError.message
              : "Could not load your Reply Desk profile.",
          );
        }
      } finally {
        if (active) setLoading(false);
      }
    }
    void loadSession();
    return () => {
      active = false;
    };
  }, []);

  async function loadGmail(reset: boolean) {
    setGmailLoading(true);
    setGmailError("");
    try {
      const pageToken = reset ? "" : gmailNextPageToken;
      const query = pageToken ? `&page_token=${encodeURIComponent(pageToken)}` : "";
      const data = await api<GmailResponse>(
        `/api/gmail/messages?max_results=20${query}`,
      );
      setGmailMessages((current) =>
        reset ? data.messages : [...current, ...data.messages],
      );
      setGmailNextPageToken(data.next_page_token);
      setGmailConnected(true);
    } catch (requestError) {
      const requestMessage =
        requestError instanceof Error ? requestError.message : "";
      if (requestMessage.includes("Gmail access is not connected")) {
        setGmailConnected(false);
      } else {
        setGmailError(requestMessage || "Gmail could not be loaded.");
      }
    } finally {
      setGmailLoading(false);
    }
  }

  function useGmailMessage(item: GmailMessage) {
    setEmail(item.body || item.snippet);
    setConversationEmail("");
    setDraft("");
    setError("");
    setMessage("Gmail message loaded into the reply composer.");
    setWorkspace("reply");
    setMobileDrawer(null);
    window.setTimeout(() => emailEditor.current?.focus(), 0);
  }

  function toggleChatsPanel() {
    if (window.matchMedia("(max-width: 860px)").matches) {
      setMobileDrawer("chats");
    } else {
      setChatPanelOpen((open) => !open);
    }
  }

  function toggleGmailPanel() {
    if (window.matchMedia("(max-width: 860px)").matches) {
      setMobileDrawer("gmail");
    } else {
      setGmailPanelOpen((open) => !open);
    }
  }

  async function copyGmailMessage(item: GmailMessage) {
    const text = [
      `Subject: ${item.subject}`,
      `From: ${item.from}`,
      `Date: ${item.date}`,
      "",
      item.body || item.snippet,
    ].join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setMessage("Gmail message copied to clipboard.");
    } catch {
      setError("Could not copy the Gmail message.");
    }
  }

  const needsSetup = useMemo(
    () => Boolean(session && !session.profile.name.trim()),
    [session],
  );
  const threadEmail = busy && email.trim() ? email : conversationEmail;

  async function persistChats(nextChats: ChatRecord[]) {
    setChats(nextChats);
    if (!session) return;
    try {
      await saveBrowserData(session.user.email || session.user.name, {
        profile: session.profile,
        settings: session.settings,
        signature_image: session.signature_image,
        chats: nextChats,
      });
    } catch (saveError) {
      setError(
        saveError instanceof Error
          ? saveError.message
          : "Could not save this chat.",
      );
    }
  }

  function openChat(chat: ChatRecord) {
    setMobileDrawer(null);
    setWorkspace("reply");
    setActiveChatId(chat.id);
    setEmail("");
    setNotes("");
    setError("");
    setMessage("");
    setGuidanceOpen(false);
    const userMessage = [...chat.messages]
      .reverse()
      .find((item) => item.role === "user");
    const assistantMessage = [...chat.messages]
      .reverse()
      .find((item) => item.role === "assistant");
    setConversationEmail(userMessage?.content ?? "");
    setDraft(assistantMessage?.content ?? "");
  }

  function startNewChat() {
    setMobileDrawer(null);
    setWorkspace("reply");
    setActiveChatId("");
    setEmail("");
    setConversationEmail("");
    setNotes("");
    setDraft("");
    setError("");
    setMessage("");
    setGuidanceOpen(false);
  }

  useEffect(() => {
    if (draftEditor.current) {
      draftEditor.current.style.height = "auto";
      draftEditor.current.style.height = `${draftEditor.current.scrollHeight}px`;
    }
    if (conversationFeed.current) {
      conversationFeed.current.scrollTop = conversationFeed.current.scrollHeight;
    }
  }, [threadEmail, draft, busy]);

  useEffect(() => {
    if (emailEditor.current) {
      emailEditor.current.style.height = "auto";
      emailEditor.current.style.height = `${Math.max(72, Math.min(emailEditor.current.scrollHeight, 220))}px`;
    }
  }, [email]);

  async function refreshModels(apiKey = personalKey) {
    setError("");
    try {
      const availableModels = await api<string[]>("/api/groq/models", {
        method: "POST",
        body: JSON.stringify({ api_key: apiKey || null }),
      });
      setModels(availableModels);
      if (availableModels.length && !availableModels.includes(model)) {
        setModel(
          availableModels.includes("openai/gpt-oss-120b")
            ? "openai/gpt-oss-120b"
            : availableModels[0],
        );
      }
      setMessage("Groq models loaded.");
    } catch (loadError) {
      setError(
        loadError instanceof Error
          ? loadError.message
          : "Could not load Groq models.",
      );
    }
  }

  async function saveProfile(
    event: FormEvent<HTMLFormElement>,
    profile: Profile,
    signatureImage: string,
  ) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      if (!session) throw new Error("Sign in before saving your profile.");
      await saveBrowserData(session.user.email || session.user.name, {
        profile,
        settings: session.settings,
        signature_image: signatureImage,
        chats,
      });
      setSession((current) =>
        current ? { ...current, profile, signature_image: signatureImage } : current,
      );
      setMessage("Profile saved.");
    } catch (saveError) {
      setError(
        saveError instanceof Error ? saveError.message : "Could not save your profile.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function saveStyle(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!session) return;
    setBusy(true);
    setError("");
    try {
      await saveBrowserData(session.user.email || session.user.name, {
        profile: session.profile,
        settings: session.settings,
        signature_image: session.signature_image,
        chats,
      });
      setMessage("Writing style saved.");
    } catch (saveError) {
      setError(
        saveError instanceof Error ? saveError.message : "Could not save your style.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function saveKey(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!personalKey.trim()) {
      setError("Enter a personal Groq key first.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const result = await api<{ saved: boolean; persistent: boolean; message?: string }>(
        "/api/groq/key",
        {
          method: "POST",
          body: JSON.stringify({
            api_key: personalKey,
            remember: session?.api_key.credential_manager_available ?? false,
          }),
        },
      );
      if (session && result.persistent) {
        setSession({
          ...session,
          api_key: { ...session.api_key, personal_saved: true },
        });
        setPersonalKey("");
      }
      setMessage(
        result.persistent
          ? "Personal key saved securely on this device."
          : result.message ?? "Personal key will stay in this browser session.",
      );
      await refreshModels(result.persistent ? "" : personalKey);
    } catch (saveError) {
      setError(
        saveError instanceof Error ? saveError.message : "Could not save the key.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function clearKey() {
    setBusy(true);
    setError("");
    try {
      const result = await api<{ cleared: boolean; persistent: boolean }>(
        "/api/groq/key",
        { method: "DELETE" },
      );
      setPersonalKey("");
      if (session) {
        setSession({
          ...session,
          api_key: { ...session.api_key, personal_saved: false },
        });
      }
      setModels([]);
      setMessage(
        result.persistent
          ? "Personal key cleared from this device."
          : "Personal key cleared from this session.",
      );
    } catch (clearError) {
      setError(
        clearError instanceof Error
          ? clearError.message
          : "Could not clear the personal key.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function generateDraft(receivedEmail = email) {
    if (!receivedEmail.trim()) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const result = await api<{ draft: string | null }>("/api/drafts", {
        method: "POST",
        body: JSON.stringify({
          email: receivedEmail,
          notes,
          model: model || "openai/gpt-oss-120b",
          api_key: personalKey || null,
          profile: session?.profile,
          settings: session?.settings,
        }),
      });
      const generatedDraft = result.draft ?? "";
      if (!generatedDraft.trim()) {
        setError("The model returned an empty draft. Please try again.");
        return;
      }
      setConversationEmail(receivedEmail);
      setEmail("");
      setDraft(generatedDraft);
      const chatId =
        activeChatId ||
        (typeof crypto.randomUUID === "function"
          ? crypto.randomUUID()
          : `chat-${Date.now()}`);
      // Regenerating or editing replaces the last exchange; a new email is added below it.
      const saved = chats.find((chat) => chat.id === activeChatId);
      const replaceLast = !conversationEmail || receivedEmail === conversationEmail;
      const history = replaceLast
        ? saved?.messages.slice(0, -2) ?? []
        : saved?.messages ?? [];
      const titleSource = receivedEmail.trim().replace(/\s+/g, " ");
      const newTitle = titleSource.length > 42 ? `${titleSource.slice(0, 42)}…` : titleSource;
      const record: ChatRecord = {
        id: chatId,
        title: history.length && saved ? saved.title : newTitle,
        updated_at: new Date().toISOString(),
        messages: [
          ...history,
          { role: "user", content: receivedEmail },
          { role: "assistant", content: generatedDraft },
        ],
      };
      const nextChats = [
        record,
        ...chats.filter((chat) => chat.id !== chatId),
      ].slice(0, 500);
      setActiveChatId(chatId);
      await persistChats(nextChats);
    } catch (draftError) {
      setError(
        draftError instanceof Error
          ? draftError.message
          : "Could not generate the reply.",
      );
    } finally {
      setBusy(false);
    }
  }

  const activeMessages = chats.find((chat) => chat.id === activeChatId)?.messages ?? [];
  // While a new email is being drafted, the latest saved exchange is still history.
  const addingNew = busy && email.trim() !== "" && conversationEmail !== "" && email !== conversationEmail;
  const earlierMessages = addingNew ? activeMessages : activeMessages.slice(0, -2);
  const emptyChat = !threadEmail && !draft && !busy && earlierMessages.length === 0;
  const showDraft = draft && !addingNew;

  if (loading) {
    return (
      <main className="loading-screen" aria-live="polite">
        <div className="loader" />
        <p>Loading Reply Desk…</p>
      </main>
    );
  }

  if (!session) {
    return (
      <LoginPage
        configured={authConfigured}
        tab={authTab}
        setTab={setAuthTab}
        error={error}
      />
    );
  }

  if (needsSetup) {
    return (
      <ProfileSetup
        session={session}
        busy={busy}
        error={error}
        onSave={saveProfile}
      />
    );
  }

  return (
    <div
      className={`app-shell drawer-${mobileDrawer ?? "closed"} ${
        chatPanelOpen ? "chat-open" : "chat-closed"
      } ${gmailPanelOpen ? "gmail-open" : "gmail-closed"}`}
    >
      <header className="topbar">
        <a className="brand" href="/" aria-label="Reply Desk home">
          <span className="brand-icon" aria-hidden="true">✉</span>
          <span>Reply Desk</span>
        </a>
        <div className="topbar-actions">
          <button
            className="icon-button mobile-drawer-button"
            type="button"
            aria-label="Toggle chats sidebar"
            onClick={toggleChatsPanel}
          >
            <span aria-hidden="true">☰</span>
          </button>
          <button
            className="icon-button mobile-drawer-button"
            type="button"
            aria-label="Toggle Gmail received emails"
            onClick={toggleGmailPanel}
          >
            <span aria-hidden="true">✉</span>
          </button>
          <button
            className="icon-button theme-toggle"
            type="button"
            aria-label={`Switch to ${theme === "light" ? "dark" : "light"} theme`}
            onClick={() => setTheme(theme === "light" ? "dark" : "light")}
          >
            {theme === "light" ? "☾" : "☀"}
          </button>
          <details className="account-menu">
            <summary aria-label="Open account menu">
              {session.user.picture ? (
                <img
                  className="avatar"
                  src={session.user.picture}
                  alt=""
                  referrerPolicy="no-referrer"
                />
              ) : (
                <span className="avatar avatar-fallback">
                  {initials(session.user.name, session.user.email)}
                </span>
              )}
            </summary>
            <div className="account-popover">
              <p className="account-greeting">Signed in as</p>
              <strong>{session.user.name || session.profile.name}</strong>
              <span>{session.user.email}</span>
              <a className="button button-outline" href="/auth/logout">
                Sign out
              </a>
            </div>
          </details>
        </div>
      </header>

      <div className="workspace-layout">
        <aside className="sidebar">
          <button
            className="drawer-close"
            type="button"
            aria-label="Close chats"
            onClick={() => setMobileDrawer(null)}
          >
            ×
          </button>
          <button
            className="button button-primary new-reply"
            type="button"
            onClick={startNewChat}
          >
            <span aria-hidden="true">＋</span> New reply
          </button>
          <div className="chat-history" aria-label="Saved chats">
            <p className="history-label">Chats</p>
            {chats.length === 0 ? (
              <p className="history-empty">No saved chats yet</p>
            ) : (
              chats.map((chat) => (
                <button
                  key={chat.id}
                  className={`history-chat ${activeChatId === chat.id ? "active" : ""}`}
                  type="button"
                  onClick={() => openChat(chat)}
                >
                  <span aria-hidden="true">✉</span>
                  <span>{chat.title}</span>
                </button>
              ))
            )}
          </div>
          <button
            className={`nav-item profile-nav ${workspace === "profile" ? "active" : ""}`}
            type="button"
            onClick={() => {
              setWorkspace("profile");
              setMobileDrawer(null);
            }}
          >
            <span className="nav-icon" aria-hidden="true">⚙</span>
            Profile & settings
          </button>
          <div className="sidebar-footer">
            <span className="status-dot" />
            <span>Private to your Google account</span>
          </div>
        </aside>


        <main className="main-content">
          {error && <div className="notice notice-error" role="alert">{error}</div>}
          {message && <div className="notice notice-success" role="status">{message}</div>}

          {workspace === "reply" && (
            <section className={`chat-panel chatgpt ${emptyChat ? "is-empty" : ""}`}>
              <div
                ref={conversationFeed}
                className="conversation-feed"
                aria-live="polite"
              >
                {emptyChat && (
                  <div className="chat-empty-state">
                    <h1>What email can I help you reply to?</h1>
                  </div>
                )}

                {earlierMessages.map((item, index) => (
                  <article
                    key={index}
                    className={`message-row ${item.role === "user" ? "user-message" : "assistant-message"}`}
                  >
                    <div className="message-body">
                      <div className="message-bubble">
                        <p className="message-text">{item.content}</p>
                      </div>
                    </div>
                  </article>
                ))}

                {threadEmail && (
                  <article className="message-row user-message">
                    <div className="message-body">
                      <div className="message-bubble incoming-bubble">
                        <p className="message-text">{threadEmail}</p>
                        {!busy && conversationEmail && (
                          <button
                            className="text-button"
                            type="button"
                            onClick={() => {
                              setEmail(conversationEmail);
                              setConversationEmail("");
                              setDraft("");
                              setError("");
                              setMessage("");
                            }}
                          >
                            Edit email
                          </button>
                        )}
                      </div>
                    </div>
                  </article>
                )}

                {showDraft && (
                  <article className="message-row assistant-message">
                    <div className="message-body">
                      <div className="message-bubble assistant-bubble">
                        <textarea
                          ref={draftEditor}
                          className="text-area chat-draft-input"
                          aria-label="Edit your reply"
                          value={draft}
                          onChange={(event) => setDraft(event.target.value)}
                          onBlur={async () => {
                            if (!activeChatId || !draft.trim()) return;
                            const nextChats = chats.map((chat) =>
                              chat.id === activeChatId
                                ? {
                                    ...chat,
                                    updated_at: new Date().toISOString(),
                                    messages: chat.messages.map((message, index) =>
                                      index === chat.messages.length - 1
                                        ? { ...message, content: draft }
                                        : message,
                                    ),
                                  }
                                : chat,
                            );
                            await persistChats(nextChats);
                          }}
                          rows={1}
                        />
                        {session.signature_image && (
                          <img
                            className="signature-preview"
                            src={imageDataUrl(session.signature_image)}
                            alt="Saved signature"
                          />
                        )}
                        {session.profile.signature && (
                          <p className="signature-text">{session.profile.signature}</p>
                        )}
                        <div className="message-actions">
                          <button
                            className="button button-outline"
                            type="button"
                            onClick={() =>
                              void navigator.clipboard
                                .writeText(draft)
                                .then(() => setMessage("Draft copied to clipboard."))
                                .catch(() => setError("Could not copy to clipboard."))
                            }
                          >
                            <span aria-hidden="true">▢</span> Copy
                          </button>
                          <button
                            className="button button-outline"
                            type="button"
                            disabled={busy || !conversationEmail}
                            onClick={() => void generateDraft(conversationEmail)}
                          >
                            <span aria-hidden="true">↻</span> Regenerate
                          </button>
                        </div>
                      </div>
                    </div>
                  </article>
                )}

                {busy && (
                  <div className="assistant-typing" role="status">
                    <span className="typing-dots" aria-hidden="true"><i /><i /><i /></span>
                    Drafting a thoughtful reply…
                  </div>
                )}
              </div>

              <div className="chat-composer">
                <label className="sr-only" htmlFor="received-email">
                  Email you received
                </label>
                <textarea
                  id="received-email"
                  ref={emailEditor}
                  className="text-area composer-email"
                  placeholder="Paste the email you received"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  onKeyDown={(event) => {
                    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
                      event.preventDefault();
                      void generateDraft();
                    }
                  }}
                  rows={1}
                />
                {guidanceOpen && (
                  <div className="composer-guidance-row">
                    <label className="sr-only" htmlFor="reply-guidance">
                      Optional reply guidance
                    </label>
                    <input
                      id="reply-guidance"
                      className="text-input composer-guidance"
                      placeholder="How should the reply sound? e.g. warm and concise"
                      value={notes}
                      onChange={(event) => setNotes(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === "Escape") setGuidanceOpen(false);
                      }}
                    />
                    {notes.trim() && (
                      <button
                        className="guidance-clear"
                        type="button"
                        aria-label="Clear reply guidance"
                        onClick={() => setNotes("")}
                      >
                        ×
                      </button>
                    )}
                  </div>
                )}
                <div className="composer-toolbar">
                  <div className="composer-tools">
                    <button
                      className={`composer-tool ${guidanceOpen || notes.trim() ? "active" : ""}`}
                      type="button"
                      aria-expanded={guidanceOpen}
                      onClick={() => setGuidanceOpen((open) => !open)}
                    >
                      <span aria-hidden="true">＋</span>
                      {notes.trim() ? "Guidance added" : "Add guidance"}
                    </button>
                    <span className="composer-model">
                      <span className="status-dot" />
                      Reply Desk
                    </span>
                  </div>
                  <div className="composer-send-wrap">
                    <span className="send-hint">Ctrl/⌘ + Enter</span>
                    <button
                      className="send-button"
                      type="button"
                      aria-label="Draft reply"
                      disabled={busy || !email.trim()}
                      onClick={() => void generateDraft()}
                    >
                      <span aria-hidden="true">{busy ? "…" : "↑"}</span>
                    </button>
                  </div>
                </div>
                <p className="composer-footnote">
                  AI can make mistakes. Review your reply before sending.
                </p>
              </div>
            </section>
          )}

          {workspace === "profile" && (
            <section className="panel">
              <div className="page-heading">
                <p className="eyebrow">YOUR ACCOUNT</p>
                <h1>Profile & settings</h1>
                <p>Manage your writing profile and Groq connection.</p>
              </div>
              <ProfileForm
                profile={session.profile}
                signatureImage={session.signature_image}
                busy={busy}
                onSave={saveProfile}
              />
              <div className="settings-divider" />
              <div className="section-heading">
                <h2>Writing style</h2>
                <p>These settings are used by every reply draft.</p>
              </div>
              <form className="settings-form" onSubmit={(event) => void saveStyle(event)}>
                <TextField
                  label="Personality"
                  value={session.settings.personality}
                  onChange={(value) =>
                    setSession({ ...session, settings: { ...session.settings, personality: value } })
                  }
                />
                <TextField
                  label="Tone"
                  value={session.settings.tone}
                  onChange={(value) =>
                    setSession({ ...session, settings: { ...session.settings, tone: value } })
                  }
                />
                <TextField
                  label="Writing sample"
                  value={session.settings.sample}
                  onChange={(value) =>
                    setSession({ ...session, settings: { ...session.settings, sample: value } })
                  }
                  multiline
                  hint="Use an email you wrote. Reply Desk copies style, not its facts."
                />
                <button className="button button-primary" disabled={busy} type="submit">
                  Save writing style
                </button>
              </form>
              <div className="settings-divider" />
              <div className="section-heading">
                <h2>Model</h2>
                <p>Choose the Groq model used for new drafts.</p>
              </div>
              <select
                className="select"
                aria-label="Groq model"
                value={model}
                onChange={(event) => setModel(event.target.value)}
              >
                {models.length ? (
                  models.map((item) => <option key={item}>{item}</option>)
                ) : (
                  <option value="openai/gpt-oss-120b">Default Groq model</option>
                )}
              </select>
              <div className="settings-divider" />
              <div className="section-heading">
                <h2>Groq API</h2>
                <p>Your key is never sent back to the browser after saving.</p>
              </div>
              {session.api_key.server_configured && (
                <div className="notice notice-info">
                  A shared app key is configured. Requests without your personal
                  key use the app owner’s Groq account.
                </div>
              )}
              {session.api_key.personal_saved && (
                <div className="saved-key-row">
                  <span className="status-dot" />
                  <span>Personal key saved on this device</span>
                  <button
                    className="button button-outline"
                    type="button"
                    disabled={busy}
                    onClick={() => void clearKey()}
                  >
                    Clear
                  </button>
                </div>
              )}
              <form className="key-form" onSubmit={(event) => void saveKey(event)}>
                <label className="field-label" htmlFor="personal-groq-key">
                  {session.api_key.personal_saved ? "Replace personal key" : "Personal Groq key"}
                </label>
                <input
                  id="personal-groq-key"
                  className="text-input"
                  type="password"
                  autoComplete="new-password"
                  placeholder="Paste a Groq API key"
                  value={personalKey}
                  onChange={(event) => setPersonalKey(event.target.value)}
                />
                <p className="field-hint">
                  {session.api_key.credential_manager_available
                    ? "Saved in Windows Credential Manager for this Google account."
                    : "Kept only in this page session; it is not stored in the browser."}
                </p>
                <div className="inline-actions">
                  <button
                    className="button button-primary"
                    disabled={busy || !personalKey.trim()}
                    type="submit"
                  >
                    Save personal key
                  </button>
                  <button
                    className="button button-outline"
                    disabled={busy}
                    type="button"
                    onClick={() => void refreshModels()}
                  >
                    Test / load models
                  </button>
                </div>
              </form>
              <div className="model-status">
                {models.length
                  ? `${models.length} Groq models available`
                  : "No model list loaded yet"}
              </div>
            </section>
          )}
        </main>

        <aside className="gmail-panel" aria-label="Gmail received emails">
          <button
            className="drawer-close gmail-drawer-close"
            type="button"
            aria-label="Close Gmail received emails"
            onClick={() => setMobileDrawer(null)}
          >
            ×
          </button>
          <div className="gmail-panel-header">
            <div>
              <p className="eyebrow">YOUR GMAIL</p>
              <h2>Received emails</h2>
              <p>Choose an email to copy it or use it in the reply composer.</p>
            </div>
            {gmailConnected && (
              <button
                className="gmail-refresh"
                type="button"
                disabled={gmailLoading}
                onClick={() => void loadGmail(true)}
              >
                {gmailLoading ? "…" : "↻"}
                <span className="sr-only">Refresh Gmail</span>
              </button>
            )}
          </div>
          {!gmailConnected ? (
            <div className="gmail-connect">
              <span className="gmail-connect-icon" aria-hidden="true">✉</span>
              <h3>Connect your Gmail</h3>
              <p>Read received emails here with Gmail read-only access.</p>
              <a className="button button-primary" href="/auth/login">
                Connect Gmail
              </a>
            </div>
          ) : (
            <>
              <div className="gmail-list">
                {gmailMessages.map((item) => (
                  <article
                    key={item.id}
                    className={`gmail-message ${item.is_unread ? "unread" : ""}`}
                  >
                    <button
                      className="gmail-message-main"
                      type="button"
                      onClick={() => useGmailMessage(item)}
                    >
                      <span className="gmail-message-topline">
                        <strong>{item.from || "Unknown sender"}</strong>
                        <small>{gmailDate(item.date)}</small>
                      </span>
                      <span className="gmail-message-subject">{item.subject}</span>
                      <span className="gmail-message-preview">
                        {item.snippet || item.body.slice(0, 150)}
                      </span>
                    </button>
                    <div className="gmail-message-actions">
                      <button
                        className="gmail-use"
                        type="button"
                        onClick={() => useGmailMessage(item)}
                      >
                        Use email
                      </button>
                      <button
                        className="gmail-copy"
                        type="button"
                        aria-label={`Copy ${item.subject}`}
                        onClick={() => void copyGmailMessage(item)}
                      >
                        Copy
                      </button>
                    </div>
                  </article>
                ))}
                {!gmailLoading && gmailMessages.length === 0 && (
                  <div className="gmail-empty">
                    <span aria-hidden="true">✉</span>
                    <h3>No received emails found</h3>
                    <p>Your Gmail received messages will appear here.</p>
                  </div>
                )}
              </div>
              {gmailNextPageToken && (
                <button
                  className="gmail-load-more"
                  type="button"
                  disabled={gmailLoading}
                  onClick={() => void loadGmail(false)}
                >
                  {gmailLoading ? "Loading…" : "Load more emails"}
                </button>
              )}
              {gmailLoading && gmailMessages.length === 0 && (
                <div className="gmail-empty">
                  <div className="loader" />
                  <p>Loading your Gmail…</p>
                </div>
              )}
              {gmailError && <p className="gmail-error">{gmailError}</p>}
            </>
          )}
        </aside>
        {mobileDrawer && (
          <button
            className="mobile-drawer-overlay"
            type="button"
            aria-label="Close sidebar"
            onClick={() => setMobileDrawer(null)}
          />
        )}
      </div>
    </div>
  );
}

function LoginPage({
  configured,
  tab,
  setTab,
  error,
}: {
  configured: boolean;
  tab: "signin" | "signup";
  setTab: (tab: "signin" | "signup") => void;
  error: string;
}) {
  return (
    <main className="login-page">
      <section className="login-card">
        <a className="brand login-brand" href="/" aria-label="Reply Desk">
          <span className="brand-icon" aria-hidden="true">✉</span>
          <span>Reply Desk</span>
        </a>
        <h1>{tab === "signin" ? "Sign in" : "Create your account"}</h1>
        <p className="login-subtitle">
          {tab === "signin"
            ? "Continue with the Google account linked to your profile."
            : "Your first Google sign-in creates your private Reply Desk profile."}
        </p>
        <div className="auth-tabs" role="tablist" aria-label="Account options">
          <button
            className={tab === "signin" ? "active" : ""}
            type="button"
            role="tab"
            aria-selected={tab === "signin"}
            onClick={() => setTab("signin")}
          >
            Sign in
          </button>
          <button
            className={tab === "signup" ? "active" : ""}
            type="button"
            role="tab"
            aria-selected={tab === "signup"}
            onClick={() => setTab("signup")}
          >
            Create account
          </button>
        </div>
        <a
          className={`button button-google ${!configured ? "disabled" : ""}`}
          href={configured ? "/auth/login" : undefined}
          aria-disabled={!configured}
          onClick={(event) => {
            if (!configured) event.preventDefault();
          }}
        >
          <span className="google-g" aria-hidden="true">G</span>
          {tab === "signup" ? "Sign up with Google" : "Continue with Google"}
        </a>
        {!configured && (
          <div className="notice notice-warning">
            Google sign-in needs OAuth settings in the local secrets file.
          </div>
        )}
        {error && <div className="notice notice-error">{error}</div>}
        <p className="login-footnote">
          Google verifies your identity. Reply Desk never asks for your Google password.
        </p>
      </section>
      <p className="login-privacy">Your profile is kept separate for each Google account.</p>
    </main>
  );
}

function TextField({
  label,
  value,
  onChange,
  multiline = false,
  hint,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  multiline?: boolean;
  hint?: string;
}) {
  return (
    <label className="form-field">
      <span className="field-label">{label}</span>
      {multiline ? (
        <textarea
          className="text-area"
          rows={4}
          value={value}
          onChange={(event) => onChange(event.target.value)}
        />
      ) : (
        <input
          className="text-input"
          value={value}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
      {hint && <span className="field-hint">{hint}</span>}
    </label>
  );
}

function ProfileForm({
  profile,
  signatureImage,
  busy,
  onSave,
}: {
  profile: Profile;
  signatureImage: string;
  busy: boolean;
  onSave: (
    event: FormEvent<HTMLFormElement>,
    profile: Profile,
    signatureImage: string,
  ) => Promise<void>;
}) {
  const [draftProfile, setDraftProfile] = useState(profile);
  const [image, setImage] = useState(signatureImage);
  const [formError, setFormError] = useState("");

  useEffect(() => {
    setDraftProfile(profile);
    setImage(signatureImage);
  }, [profile, signatureImage]);

  function update(field: keyof Profile, value: string) {
    setDraftProfile((current) => ({ ...current, [field]: value }));
  }

  function handleImage(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    if (!["image/png", "image/jpeg"].includes(file.type) || file.size > 1_000_000) {
      setFormError("Choose a PNG or JPEG under 1 MB.");
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = typeof reader.result === "string" ? reader.result : "";
      setImage(dataUrl.split(",")[1] ?? "");
      setFormError("");
    };
    reader.onerror = () => setFormError("Could not read the selected image.");
    reader.readAsDataURL(file);
  }

  return (
    <form
      className="settings-form"
      onSubmit={(event) => {
        setFormError("");
        void onSave(event, draftProfile, image);
      }}
    >
      <div className="form-grid">
        <TextField
          label="Your name"
          value={draftProfile.name}
          onChange={(value) => update("name", value)}
        />
        <TextField
          label="Role"
          value={draftProfile.role}
          onChange={(value) => update("role", value)}
        />
        <TextField
          label="Company or college"
          value={draftProfile.company}
          onChange={(value) => update("company", value)}
        />
        <TextField
          label="Email signature"
          value={draftProfile.signature}
          onChange={(value) => update("signature", value)}
          multiline
        />
      </div>
      <TextField
        label="About you"
        value={draftProfile.about}
        onChange={(value) => update("about", value)}
        multiline
      />
      <label className="form-field">
        <span className="field-label">Signature image</span>
        <input
          className="file-input"
          type="file"
          accept="image/png,image/jpeg"
          onChange={handleImage}
        />
        <span className="field-hint">
          Optional PNG or JPEG, up to 1 MB. Used only for your draft preview.
        </span>
      </label>
      {image && (
        <div className="signature-editor">
          <img
            className="signature-preview"
            src={imageDataUrl(image)}
            alt="Signature preview"
          />
          <button
            className="button button-outline"
            type="button"
            onClick={() => setImage("")}
          >
            Remove image
          </button>
        </div>
      )}
      {formError && <div className="notice notice-error">{formError}</div>}
      <button className="button button-primary" disabled={busy} type="submit">
        Save profile
      </button>
    </form>
  );
}

function ProfileSetup({
  session,
  busy,
  error,
  onSave,
}: {
  session: MeResponse;
  busy: boolean;
  error: string;
  onSave: (
    event: FormEvent<HTMLFormElement>,
    profile: Profile,
    signatureImage: string,
  ) => Promise<void>;
}) {
  return (
    <main className="login-page">
      <section className="setup-card">
        <div className="setup-account">
          {session.user.picture ? (
            <img className="avatar" src={session.user.picture} alt="" />
          ) : (
            <span className="avatar avatar-fallback">
              {initials(session.user.name, session.user.email)}
            </span>
          )}
          <div>
            <strong>{session.user.name || "Google account"}</strong>
            <span>{session.user.email}</span>
          </div>
          <a href="/auth/logout">Sign out</a>
        </div>
        <div className="page-heading">
          <p className="eyebrow">ONE-TIME SETUP</p>
          <h1>Set up your profile</h1>
          <p>Add your details so your replies can sound like you.</p>
        </div>
        {error && <div className="notice notice-error">{error}</div>}
        <ProfileForm
          profile={session.profile}
          signatureImage={session.signature_image}
          busy={busy}
          onSave={onSave}
        />
      </section>
    </main>
  );
}

export default App;