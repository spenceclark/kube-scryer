"""HTTP API: the OpenUI thread contract, app metadata, and the AG-UI chat endpoint."""

import time
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from ag_ui.core import BaseEvent, UserMessage
from ag_ui.core import Message as AGUIMessage
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictBool, TypeAdapter, ValidationError
from pydantic_ai import AgentRunResult
from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter, ToolReturnPart
from pydantic_ai.models import Model
from pydantic_ai.ui.ag_ui import AGUIAdapter
from pydantic_ai.usage import RunUsage

from kubescryer.agent import (
    RUN_TIMEOUT_SECONDS,
    USAGE_LIMITS,
    SafeAdapter,
    build_agent,
)
from kubescryer.cluster.client import KubeError
from kubescryer.cluster.registry import Cluster, ClusterError, ClusterRegistry
from kubescryer.cluster.session import ClusterSession
from kubescryer.config import Settings
from kubescryer.field_tools import build_field_toolset
from kubescryer.inference import PRESETS, Inference, MissingTokenError, Preset
from kubescryer.inspector.http import InspectedClient
from kubescryer.inspector.lookup import json_bytes
from kubescryer.inspector.records import InspectorStore, Recorder, current_recorder
from kubescryer.inspector.routes import inspector_routes
from kubescryer.inspector.spans import Allowlist, Tracing
from kubescryer.log import log
from kubescryer.pricing import estimated_cost
from kubescryer.security import LocalOnlyMiddleware
from kubescryer.sharing import LABELS, Shared
from kubescryer.storage import (
    Message,
    Pin,
    Preferences,
    Project,
    Run,
    RunStatus,
    Store,
    Thread,
    Usage,
)
from kubescryer.tools import RunDeps, build_toolset, tool_names
from kubescryer.turns import TurnRecorder

ALL_NAMESPACES = "All"  # cannot clash: real namespace names are lower case
MAX_QUESTION = 8_000

type Setting = Literal[Shared, "field_selection", "inspector"]
type Connect = Callable[[Cluster], ClusterSession]


class ThreadOut(BaseModel):
    """The Thread shape AgentInterface expects."""

    id: str
    title: str
    createdAt: float

    @classmethod
    def of(cls, thread: Thread) -> ThreadOut:
        return cls(id=thread.id, title=thread.title, createdAt=thread.created_at)


class ThreadList(BaseModel):
    threads: list[ThreadOut]


class NewThread(BaseModel):
    messages: list[dict[str, Any]] = Field(min_length=1)


class Title(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class Name(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class Move(BaseModel):
    project_id: str | None


class NewPin(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1, max_length=MAX_QUESTION)
    project_id: str | None = None


class Switch(BaseModel):
    on: StrictBool


class ThreadMeta(BaseModel):
    thread: Thread
    runs: list[Run]


class ModelNamed(BaseModel):
    model: str  # the one the user was shown when they agreed


class InferenceOut(Inference):
    token_found: bool


class Meta(BaseModel):
    model: str
    contexts: list[str]
    acknowledged: list[str]
    settings: Preferences
    inference: InferenceOut
    presets: list[Preset]
    projects: list[Project]
    pins: list[Pin]
    threads: dict[str, ThreadMeta]


class NamespaceInfo(BaseModel):
    name: str
    readable: bool


class ClusterInfo(BaseModel):
    cluster_wide: bool
    excess: list[str]
    namespaces: list[NamespaceInfo]
    namespaces_complete: bool


class ScopeHeaders(BaseModel):
    context: str
    namespace: str


def _scope_headers(
    x_ks_context: Annotated[str, Header()] = "", x_ks_namespace: Annotated[str, Header()] = ""
) -> ScopeHeaders:
    if not x_ks_context or not x_ks_namespace:
        raise HTTPException(400, "Choose a cluster context and namespace first")
    return ScopeHeaders(context=x_ks_context, namespace=x_ks_namespace)


type SelectedScope = Annotated[ScopeHeaders, Depends(_scope_headers)]


def _title_of(messages: list[dict[str, Any]]) -> str:
    content = messages[0].get("content")
    text = content.strip() if isinstance(content, str) else ""
    return text[:80] or "New question"


def _usage(used: RunUsage) -> Usage | None:
    """What a run spent, or None when it ended before the model reported anything."""
    if not used.has_values():
        return None
    return Usage(
        requests=used.requests,
        input_tokens=used.input_tokens,
        cache_read_tokens=used.cache_read_tokens,
        cache_write_tokens=used.cache_write_tokens,
        output_tokens=used.output_tokens,
        cost_usd=None if used.cost is None else float(used.cost),
    )


def _history(stored: str | None) -> list[ModelMessage]:
    return ModelMessagesTypeAdapter.validate_json(stored) if stored else []


def _rebuilt_history(history: list[ModelMessage], seen: list[Message]) -> str:
    parsed = TypeAdapter(list[AGUIMessage]).validate_python(seen)
    return ModelMessagesTypeAdapter.dump_json(
        [*history, *AGUIAdapter[None, str].load_messages(parsed)]
    ).decode()


def scoped_question(question: str, thread: Thread, now: float, not_shared: list[Shared]) -> str:
    """The user turn as the model sees it. Scope and time live here, not in the cached prompt."""
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    off = f' not_shared_by_user="{_labels(not_shared)}"' if not_shared else ""
    return (
        f'<scope context="{thread.context}" namespace="{thread.namespace}" now="{stamp}"{off}/>\n'
        f"{question}"
    )


def _labels(names: list[Shared]) -> str:
    return ", ".join(LABELS[name] for name in names)


@dataclass(frozen=True)
class Turn:
    """What came before a run: the displayed messages, the new question, the model's history."""

    earlier: list[Message]
    asked: Message
    history: list[ModelMessage]
    field_selection: bool
    recorder: Recorder | None = None


def _told(name: str, error: KubeError) -> str:
    """For the user, with what their sign-in plugin said."""
    return f"{name}: {error}" + (f". It said: {error.detail}" if error.detail else "")


class Backend:
    """Shared state behind the routes."""

    def __init__(
        self,
        settings: Settings,
        model: str | Model | None = None,
        connect: Connect | None = None,
    ) -> None:
        self.settings = settings
        self._test_model = model
        self._default = Inference.parse(settings.model)
        self._built: tuple[Inference, str | None, bool, Model] | None = None
        self.store = Store(settings.database)
        self.clusters = ClusterRegistry(settings.clusters_dir)
        self.active: set[str] = set()  # threads with a run in progress
        self._connect = connect or self._open_session
        self._sessions: dict[str, tuple[Cluster, ClusterSession]] = {}
        self.inspector = InspectorStore(settings.inspector_limits)
        self._tracing: Tracing | None = None

    def _open_session(self, cluster: Cluster) -> ClusterSession:
        return ClusterSession(cluster, self.settings.mcp_binary, self.settings.home / "mcp")

    async def session(self, name: str) -> ClusterSession:
        """A connection. A re-registered cluster gets a new one."""
        cluster = self.cluster(name)
        known = self._sessions.get(name)
        try:
            session = known[1] if known and known[0] == cluster else self._connect(cluster)
        except KubeError as e:
            raise HTTPException(502, _told(name, e)) from e
        self._sessions[name] = (cluster, session)
        return session

    async def cluster_info(self, name: str) -> ClusterInfo:
        session = await self.session(name)
        try:
            names, complete = await session.access.namespaces()
            targets = await session.access.targets("", "pods", None)
            excess = await session.excess()
        except KubeError as e:
            raise HTTPException(502, _told(name, e)) from e
        return ClusterInfo(
            cluster_wide=targets.cluster_wide,
            excess=excess,
            namespaces=[NamespaceInfo(name=n, readable=n not in targets.unreadable) for n in names],
            namespaces_complete=complete,
        )

    def preferences(self) -> Preferences:
        return self.store.preferences(field_selection=self.settings.field_selection)

    def inference(self) -> Inference:
        return self.store.inference() or self._default

    def tracing(self) -> Tracing:
        """Made for the first inspected run, so with the inspector off there is none."""
        if self._tracing is None:
            names = tool_names(build_toolset()) | tool_names(build_field_toolset())
            self._tracing = Tracing(Allowlist(names), self.settings.otlp_endpoint)
        return self._tracing

    def close(self) -> None:
        self.inspector.clear()
        if self._tracing:
            self._tracing.provider.shutdown()

    def model(self, chosen: Inference, *, inspected: bool = False) -> str | Model:
        """The client for a choice, kept while neither the choice nor the token changes."""
        if self._test_model is not None:
            return self._test_model
        token = chosen.token()
        if self._built is None or self._built[:3] != (chosen, token, inspected):
            try:
                model = chosen.build(InspectedClient() if inspected else None)
                self._built = (chosen, token, inspected, model)
            except MissingTokenError as e:
                raise HTTPException(400, f"{e}. Set it, or change it in Settings") from e
        return self._built[3]

    def thread(self, thread_id: str) -> Thread:
        thread = self.store.get_thread(thread_id)
        if thread is None:
            raise HTTPException(404, "Unknown conversation")
        return thread

    def cluster(self, name: str) -> Cluster:
        try:
            cluster = self.clusters.get(name)
        except ClusterError as e:
            raise HTTPException(400, str(e)) from e
        if cluster is None:
            raise HTTPException(400, f"Cluster {name!r} is not registered with KubeScryer")
        return cluster

    def _record(  # noqa: PLR0913, PLR0917
        self,
        run: Run,
        thread: Thread,
        inference: Inference,
        session: ClusterSession,
        history: list[ModelMessage],
        capture: bool,
    ) -> Recorder:
        tokens = (inference.token() if inference.token_env else None, session.api.token)
        return self.inspector.start(
            run_id=run.id,
            thread_id=thread.id,
            context=thread.context,
            model=inference.model,
            capture=capture,
            secrets=[t for t in tokens if t],
            tool_result_bytes=sum(
                json_bytes(part.content)
                for message in history
                for part in message.parts
                if isinstance(part, ToolReturnPart)
            ),
        )

    async def chat(self, request: Request, scope: ScopeHeaders, *, capture: bool) -> Response:
        asking = SafeAdapter[RunDeps, str].build_run_input(await request.body())
        thread = self.thread(asking.thread_id)
        inference = self.inference()
        sharing = self.preferences()
        adapter = await SafeAdapter[RunDeps, str].from_request(
            request,
            agent=build_agent(
                self.model(inference, inspected=sharing.inspector),
                inference.settings(),
                # Not the current setting: the history holds calls to the tools it started with.
                field_selection=thread.field_selection,
                capabilities=[self.tracing().capability] if sharing.inspector else [],
            ),
            manage_message_history="server",
        )
        if (thread.context, thread.namespace) != (scope.context, scope.namespace):
            # The scope is bound to the thread: a different selection must start a new one.
            raise HTTPException(
                409, f"This conversation is bound to {thread.context} / {thread.namespace}"
            )
        if thread.context not in self.store.acknowledged(inference.label):
            raise HTTPException(403, "Confirm sending this cluster's data to the model first")
        if thread.id in self.active:
            raise HTTPException(409, "This conversation is still answering")
        last = adapter.run_input.messages[-1] if adapter.run_input.messages else None
        if not isinstance(last, UserMessage) or not isinstance(last.content, str):
            raise HTTPException(400, "Expected a question")
        if len(last.content) > MAX_QUESTION:
            raise HTTPException(400, "The question is too long")
        namespace = None if thread.namespace == ALL_NAMESPACES else thread.namespace
        session = await self.session(thread.context)
        if thread.id in self.active:  # checked again: connecting gave others a chance to start
            raise HTTPException(409, "This conversation is still answering")
        thread = self.thread(thread.id)  # another question may have ended while connecting
        held: list[Shared] = [name for name in sharing.off() if name in thread.shared]
        if held:
            # Every follow-up sends the whole conversation again, with what was read before.
            raise HTTPException(
                409,
                f"This chat may already hold {_labels(held)}, which you no longer share. "
                "Start a new chat, or use Run again",
            )
        self.store.add_shared(thread, sharing.on())
        deps = RunDeps(session, namespace, sharing)

        earlier = self.store.get_messages(thread.id)
        history = _history(self.store.get_model_history(thread.id))
        asked: Message = {"id": last.id, "role": "user", "content": last.content}
        run = self.store.start_run(thread.id, inference.label, last.id)
        last.content = scoped_question(last.content, thread, run.started_at, sharing.off())
        adapter.run_input.messages = [last]
        self.inspector.clear_bodies(keep_context=thread.context)
        recorder = (
            self._record(run, thread, inference, session, history, capture)
            if sharing.inspector
            else None
        )
        turn = Turn(earlier, asked, history, thread.field_selection, recorder)
        return adapter.streaming_response(self._stream(adapter, deps, run, turn))

    async def _stream(
        self,
        adapter: AGUIAdapter[RunDeps, str],
        deps: RunDeps,
        run: Run,
        turn: Turn,
    ) -> AsyncIterator[BaseEvent]:
        """Run the agent, and store the turn however it ends: complete, failed or cancelled."""
        recorder = TurnRecorder()
        new_history: str | None = None
        used = RunUsage()  # counts up during the run, so a stopped run still knows what it spent
        status: RunStatus = "partial"

        def on_complete(result: AgentRunResult[Any]) -> None:
            nonlocal new_history
            new_history = ModelMessagesTypeAdapter.dump_json(result.all_messages()).decode()

        self.active.add(run.thread_id)
        current_recorder.set(turn.recorder)
        log(
            "run.start",
            run=run.id,
            field_selection=turn.field_selection,
            not_shared=deps.sharing.off(),
        )
        try:
            events = adapter.run_stream(
                message_history=turn.history,
                deps=deps,
                usage=used,
                usage_limits=USAGE_LIMITS,
                timeout=RUN_TIMEOUT_SECONDS,
                on_complete=on_complete,
            )
            async for event in events:
                recorder.record(event)
                yield event
            status = "error" if recorder.failed or new_history is None else "complete"
        finally:
            self.active.discard(run.thread_id)
            if turn.recorder:
                turn.recorder.finish()
            answer = recorder.finish()
            if new_history is None:
                # No final result to store, so continue from what the user saw.
                new_history = _rebuilt_history(turn.history, [turn.asked, *answer])
            run.status = status
            run.finished_at = time.time()
            run.usage = _usage(used)
            run.warnings = deps.warnings
            self.store.save_turn(run, [*turn.earlier, turn.asked, *answer], new_history)
            log("run.end", run=run.id, status=status, usage=run.usage and run.usage.model_dump())


def _add_settings_routes(app: FastAPI, backend: Backend) -> None:
    store = backend.store

    @app.put("/api/inference", status_code=204)
    def choose_inference(body: dict[str, Any]) -> None:
        try:
            store.set_inference(Inference.model_validate(body))
        except ValidationError as e:
            # Only the messages: the errors also hold the input, which could be a pasted token.
            found = [str(error["msg"]).removeprefix("Value error, ") for error in e.errors()]
            raise HTTPException(400, ". ".join(dict.fromkeys(found))) from None

    @app.put("/api/settings/{name}", status_code=204)
    async def change_setting(name: Setting, body: Switch) -> None:
        store.set_preference(name, body.on)
        if name == "inspector" and not body.on:
            backend.inspector.clear()

    @app.post("/api/clusters/{name}/acknowledge", status_code=204)
    def acknowledge(name: str, body: ModelNamed | None = None) -> None:
        backend.cluster(name)
        model = backend.inference().label
        if body and body.model != model:
            raise HTTPException(409, "The model was changed in Settings. Ask again")
        store.acknowledge(name, model)

    _ = (choose_inference, change_setting, acknowledge)


def create_app(
    settings: Settings, model: str | Model | None = None, connect: Connect | None = None
) -> FastAPI:
    backend = Backend(settings, model, connect)
    store = backend.store

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        yield
        backend.close()

    app = FastAPI(
        title="KubeScryer", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan
    )
    app.add_middleware(LocalOnlyMiddleware, port=settings.port)
    app.state.backend = backend

    # The restStorage contract ------------------------------------------------------------

    @app.get("/api/threads/get")
    def list_threads() -> ThreadList:
        return ThreadList(threads=[ThreadOut.of(t) for t in store.list_threads()])

    @app.post("/api/threads/create")
    def create_thread(
        body: NewThread, scope: SelectedScope, x_ks_rerun_of: Annotated[str | None, Header()] = None
    ) -> ThreadOut:
        backend.cluster(scope.context)
        original = store.get_thread(x_ks_rerun_of) if x_ks_rerun_of else None
        thread = store.create_thread(
            _title_of(body.messages),
            scope.context,
            scope.namespace,
            original.id if original else None,
            field_selection=backend.preferences().field_selection,
        )
        if original and original.project_id:
            store.move_thread(thread.id, original.project_id)
        return ThreadOut.of(thread)

    @app.get("/api/threads/get/{thread_id}")
    def get_messages(thread_id: str) -> list[dict[str, Any]]:
        backend.thread(thread_id)
        return store.get_messages(thread_id)

    @app.patch("/api/threads/update/{thread_id}")
    def update_thread(thread_id: str, body: Title) -> ThreadOut:
        backend.thread(thread_id)
        store.rename_thread(thread_id, body.title)
        return ThreadOut.of(backend.thread(thread_id))

    @app.delete("/api/threads/delete/{thread_id}", status_code=204)
    async def delete_thread(thread_id: str) -> None:
        store.delete_thread(thread_id)
        backend.inspector.forget_thread(thread_id)

    # App-owned metadata ------------------------------------------------------------------

    @app.get("/api/meta")
    def meta() -> Meta:
        threads = {t.id: ThreadMeta(thread=t, runs=[]) for t in store.list_threads()}
        for run in store.list_runs():
            if run.usage and run.usage.cost_usd is None:
                run.usage.cost_usd = estimated_cost(run)
            if entry := threads.get(run.thread_id):
                entry.runs.append(run)
        inference = backend.inference()
        return Meta(
            model=inference.label,
            contexts=backend.clusters.names(),
            acknowledged=sorted(store.acknowledged(inference.label)),
            settings=backend.preferences(),
            inference=InferenceOut(
                **inference.model_dump(), token_found=inference.token() is not None
            ),
            presets=PRESETS,
            projects=store.list_projects(),
            pins=store.list_pins(),
            threads=threads,
        )

    @app.get("/api/clusters/{name}")
    async def cluster_info(name: str) -> ClusterInfo:
        return await backend.cluster_info(name)

    @app.post("/api/threads/{thread_id}/project", status_code=204)
    def move_thread(thread_id: str, body: Move) -> None:
        backend.thread(thread_id)
        store.move_thread(thread_id, body.project_id)

    @app.post("/api/projects")
    def create_project(body: Name) -> Project:
        return store.create_project(body.name)

    @app.patch("/api/projects/{project_id}", status_code=204)
    def rename_project(project_id: str, body: Name) -> None:
        store.rename_project(project_id, body.name)

    @app.delete("/api/projects/{project_id}", status_code=204)
    def delete_project(project_id: str) -> None:
        store.delete_project(project_id)

    @app.post("/api/pins")
    def create_pin(body: NewPin) -> Pin:
        return store.create_pin(body.title, body.prompt, body.project_id)

    @app.delete("/api/pins/{pin_id}", status_code=204)
    def delete_pin(pin_id: str) -> None:
        store.delete_pin(pin_id)

    _add_settings_routes(app, backend)
    app.include_router(inspector_routes(backend.inspector, lambda: backend.preferences().inspector))

    # Chat ----------------------------------------------------------------------------------

    @app.post("/api/chat")
    async def chat(
        request: Request, scope: SelectedScope, x_ks_capture: Annotated[str, Header()] = ""
    ) -> Response:
        return await backend.chat(request, scope, capture=x_ks_capture == "1")

    _ = (list_threads, create_thread, get_messages, update_thread, delete_thread, meta)
    _ = (cluster_info, move_thread, create_project, rename_project, delete_project)
    _ = (create_pin, delete_pin, chat)

    if settings.web_dist.is_dir():
        app.mount("/", StaticFiles(directory=settings.web_dist, html=True), name="web")
    return app
