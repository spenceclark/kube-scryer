# Spike 3: Conversation storage, pins and projects

**Question:** How much of the navigation and persistence we want can the Agent Interface SDK give us without forking it or replacing the shell?

**Verdict: GO.** Keep the built-in `AgentInterface` shell and replace only its sidebar through the supported slot. Storage goes through the stock `restStorage` adapter, backed by our own SQLite. Projects, pins, scope binding, provenance and re-run links are app-owned metadata, served beside the SDK's thread API. No fork and no patching were needed.

## Versions

| Piece | Version |
|---|---|
| Python | 3.14, uv |
| fastapi | 0.168.1 |
| pydantic-ai-slim[ag-ui] | 2.81.0 (only for the AG-UI types; no model is called) |
| SQLite | stdlib `sqlite3` |
| @openuidev/react-ui, react-headless | 0.20.6 |
| @openuidev/react-lang | 1.3.0 |
| React / Vite | 19.3.1 / 8.4.4 |

## Run

```powershell
cd E:\Code\KubeScryer\spikes\03-storage\web; npm install; npx vite build
```

```powershell
E:\Code\KubeScryer\spikes\03-storage\server\run-server.ps1
```

Open http://127.0.0.1:8003/. The database is `server/kubescryer-spike3.db` (override with `KS_DB`). `GET /api/stats` shows the stub request counter (`llm_requests`) and history loads (`message_loads`). Both counters are in memory and reset on restart.

There is no model in this spike. `/api/chat` is a stub AG-UI transport that streams a real OpenUI `Card` titled "Stub answer #N", stamped with the observation time and the scope it ran against. That makes every model request countable and every result visibly different.

## Results

| Criterion | Result | Evidence |
|---|---|---|
| Conversations and rendered answers survive browser refresh | **Pass** | Reloading the page lists every thread under Recent and Projects; opening one renders the stored card. |
| ...and backend restart | **Pass** | After restarting the server, the original thread still shows "Stub answer #1, observed 12:39:14 UTC". Stats right after: `llm_requests 0`, `message_loads 1`. `evidence/after-restart-replay.jpg` |
| Historical replay makes no model/tool calls | **Pass** | Opening a saved thread before the restart left `llm_requests` at 3 (`evidence/historical-open-no-request.jpg`); after the restart it stayed at 0. |
| Pinning and grouping through supported extension points or a small external sidebar | **Pass** | Pinned question with Run ▸, two projects (Production, Capacity), and moving a thread between them, all in a sidebar passed to the `AgentInterface.Sidebar` slot. `evidence/pin-run-and-projects.jpg` |
| Re-running creates a new result with fresh scope and timestamp | **Pass** | Run again made "Stub answer #4" in a new thread with a new observation time, marked ↻, with `rerun_of` pointing at the original. The original thread was unchanged. `evidence/rerun-new-thread.jpg` |
| Fixed context/namespace control outside model authority | **Pass** | The scope comes from `X-KS-Context` / `X-KS-Namespace` headers that the browser stamps on every request, never from the model. An unknown context (tried `do-ams3-tally`) returns 400. A follow-up whose headers don't match the thread's bound scope returns 409. `llm_requests` didn't move on either. |

### How scope and conversation selection interact

- A thread's context and namespace are fixed when it's created. They never change.
- Opening a thread sets the scope control to that thread's scope.
- Changing the scope while a thread is open starts a new thread, so one conversation never mixes clusters or namespaces.
- A pinned question runs in a new thread against whatever scope is selected at the time.
- The header line shows "Snapshot · context/namespace · observed … UTC · N run(s)". It makes clear that an opened thread is a saved snapshot, not live data.

## Storage contract

The SDK's `ThreadStorage` (via `restStorage({ baseUrl, fetch })`) expects five endpoints:

| SDK call | Route |
|---|---|
| listThreads | `GET /api/threads/get` → `{threads: [{id,title,createdAt}]}` |
| createThread | `POST /api/threads/create` (first user message) → thread |
| getMessages | `GET /api/threads/get/{id}` → AG-UI messages |
| updateThread | `PATCH /api/threads/update/{id}` (rename) |
| deleteThread | `DELETE /api/threads/delete/{id}` |

It has **no saveMessages**. The backend has to persist each run itself when the stream finishes; here `/api/chat` writes the assistant message and a `runs` row. `processMessage` calls `createThread` first and then sends the chat request with that thread id, so the backend can bind the scope at creation.

The SDK's `Thread` type has only `{id, title, createdAt, isPending}`, with no metadata field. Everything else is served by `GET /api/meta` (projects, pins, and per-thread scope, project, rerun-of and runs) and changed through small POST routes. The custom fetch passed to `restStorage` is also how the scope headers get onto every SDK request.

### Minimal schema (`server/storage.py`)

```
projects(id, name, created_at)
threads(id, title, created_at, project_id→projects, context, namespace, rerun_of→threads)
messages(thread_id→threads, seq, body JSON)          -- one AG-UI message per row
runs(id, thread_id→threads, status, started_at, observed_at, context, namespace)
pins(id, title, prompt, project_id→projects, created_at)
```

`runs.status` has the values running, complete, partial and error, so a cancelled or failed run can be stored as partial instead of disappearing (see spike 2).

## Supported versus custom

| Feature | How |
|---|---|
| Thread list, open, rename, delete, new chat | Supported: `restStorage` and `useThreadList` |
| Persistence and replay of generated UI | Supported: stored AG-UI messages are rendered again by `Renderer` with no model call |
| Sidebar layout (Pinned / Projects / Recent) | Custom component in the supported `AgentInterface.Sidebar` slot, built from the exported `SidebarItem` |
| Scope control, provenance line, project picker, Pin, Run again | Custom content in the supported `AgentInterface.ThreadHeader` start/end slots |
| Projects, pins, scope binding, re-run links | App-owned: SQLite plus `/api/meta` |
| "Ask in a new thread" (pins, re-run, scope change) | `switchToNewThread()` then `processMessage()` from `useThread` |

**Gotcha:** a replacement sidebar must call `useThreadList().loadThreads()` on mount. The stock sidebar does this itself. Without it the list stays empty after a page reload, which this spike hit and fixed.

## Recommendation: built-in shell, custom sidebar

Use `AgentInterface` and fill the Sidebar and ThreadHeader slots. Don't build our own shell. The slots gave us everything the design asks for, and we keep the SDK's streaming, composer, timeline (with the spike 2 override) and thread state. The stock sidebar alone isn't enough, because it has no grouping, pins or scope tags. Our sidebar here is about 60 lines.

## Not verified / gaps

- The stub doesn't record a partial run when the client cancels mid-stream. The real backend needs that (spike 2 showed cancels leave no visible marker).
- Real follow-ups need the Pydantic AI message history as well as the AG-UI messages (spike 2 stored `dump_messages` and filtered reasoning messages on replay). Store both per run, or one from which the other can be rebuilt.
- Project creation uses `window.prompt`. There's no delete or rename UI for projects or pins, and no drag-and-drop between projects.
- There's no pagination (`loadMoreThreads`) and no search.
- It's single-user, with no auth. The stats counters are in memory.
- Tested only in Chromium at 1400×850. At narrower widths the SDK collapses the sidebar by default.

## Risks

- The thread metadata lives outside the SDK's types, so two requests (threads and meta) have to stay in sync. Here the meta call is reloaded after each change, which is fine at this scale.
- The `Sidebar`/`ThreadHeader` slot API is at 0.x. Pin the versions and re-check the slots when upgrading.
