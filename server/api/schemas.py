"""API request and response schemas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from server.llm.profile import normalize_base_url


class ErrorResponse(BaseModel):
    code: str
    message: str
    details: Any = None


class HealthResponse(BaseModel):
    status: str
    version: str
    data_dir: str


class CreateWorldRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class WorldPayload(BaseModel):
    id: str
    name: str
    dir_name: str
    created_at: str
    line: str
    tip: str
    round_count: int


class WorldListItem(BaseModel):
    id: str | None
    name: str | None
    dir_name: str
    created_at: str | None
    corrupt: bool
    corrupt_reason: str | None
    is_current: bool
    round_count: int


class WorldListResponse(BaseModel):
    worlds: list[WorldListItem]
    current_world_id: str | None


class WorkspaceResponse(BaseModel):
    world: WorldPayload | None


class RoundInputItem(BaseModel):
    """A story input at its place in the round's flow."""

    part: Literal["input"] = "input"
    event_id: str
    interaction_id: str
    channel: str
    kind: str
    text: str | None = None
    status: str | None = None
    node: str | None = None
    parent: str | None = None


class PluginMedia(BaseModel):
    """A media file a plugin produced for one story round."""

    url: str
    type: str
    plugin: str


class RoundNarrativeItem(BaseModel):
    """The round's narrative at its place in the flow.

    ``interaction_id`` is the interaction that wrote it (``None`` for a
    hand-written or imported narrative); ``media`` are the files plugins made
    for that interaction; ``plugin_data`` carries each plugin's own untyped
    metadata JSON for that interaction without host interpretation.
    """

    part: Literal["narrative"] = "narrative"
    node: str | None = None
    parent: str | None = None
    interaction_id: str | None = None
    media: list[PluginMedia] = Field(default_factory=list)
    plugin_data: dict[str, dict[str, Any]] = Field(default_factory=dict)


RoundFlowItem = RoundInputItem | RoundNarrativeItem


class RoundPayload(BaseModel):
    number: int
    flow: list[RoundFlowItem] = Field(default_factory=list)
    narrative: str


class StoryResponse(BaseModel):
    world: WorldPayload
    mode: str
    rounds: list[RoundPayload]


class TriggerPayload(BaseModel):
    type: Literal["player_action", "continue"]
    text: str | None = None


class GenerateRequest(BaseModel):
    trigger: TriggerPayload


class ModeRequest(BaseModel):
    mode: Literal["immersive", "creative"]


class ModeResponse(BaseModel):
    mode: str


class GenerationResponse(BaseModel):
    mode: str
    round: int


class ApproveResponse(BaseModel):
    change_set_id: str
    applied: list[str]


class RejectResponse(BaseModel):
    commit: str
    round: int | None


class CancelResponse(BaseModel):
    cancelling: bool
    commit: str | None = None
    round: int | None = None


class ChangeSetFilePayload(BaseModel):
    path: str
    op: str | None
    before: str | None
    after: str


class ChangeSetPayload(BaseModel):
    change_set_id: str
    interaction_id: str
    round: int
    interaction_no: int | None = None
    change_kind: Literal["narrative", "world"] | None
    text: str | None = None
    warnings: list[str] = Field(default_factory=list)
    files: list[ChangeSetFilePayload] = Field(default_factory=list)
    before_sha256: dict[str, str | None] | None = None
    step: int | None = None


class TreeConceptPayload(BaseModel):
    path: str
    type: str | None = None
    title: str | None = None
    description: str | None = None
    raw: str | None = None
    entity: str | None = None
    invalid: bool = False


class WorldTreeResponse(BaseModel):
    index: str | None = None
    concepts: list[TreeConceptPayload]
    player_entity: str | None = None


class PlayerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    player_entity: str | None = None


class PlayerResponse(BaseModel):
    player_entity: str | None


class PlayerActionRequest(BaseModel):
    """The player-action draft text; empty/whitespace clears the draft."""

    model_config = ConfigDict(extra="forbid")

    text: str


class PlayerActionResponse(BaseModel):
    text: str


class ExternalRootRequest(BaseModel):
    """One author-granted external read directory."""

    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=4096)


class ExternalRootsResponse(BaseModel):
    roots: list[str]


class CommitPayload(BaseModel):
    """A commit reduced to its display fields."""

    sha: str
    short: str
    subject: str
    at: str


class HistoryNodePayload(CommitPayload):
    """One node of the whole-library history graph."""

    parents: list[str] = Field(default_factory=list)
    tips: list[str] = Field(default_factory=list)
    branch_point: bool = False


class BranchPayload(BaseModel):
    name: str
    tip: str
    current: bool = False


class BranchesResponse(BaseModel):
    world: WorldPayload
    current_line: str
    lines: list[BranchPayload]


class HistoryResponse(BaseModel):
    world: WorldPayload
    current_line: str
    lines: list[BranchPayload]
    nodes: list[HistoryNodePayload]


class RollbackRequest(BaseModel):
    node_sha: str = Field(min_length=1)


class EditInputRequest(BaseModel):
    node_sha: str = Field(min_length=1)
    text: str | None = None


class BranchRequest(BaseModel):
    node_sha: str = Field(min_length=1)
    name: str = Field(min_length=1, max_length=64)


class SwitchRequest(BaseModel):
    line: str = Field(min_length=1)


class HistoryActionResponse(BaseModel):
    world: WorldPayload
    line: str
    tip: str


class EditInputResponse(BaseModel):
    world: WorldPayload
    line: str
    tip: str
    round: int


class BranchResponse(HistoryActionResponse):
    pass


class CleanupObjectsPayload(BaseModel):
    count: int
    bytes: int
    types: dict[str, int]


class CleanupPreviewResponse(BaseModel):
    objects: CleanupObjectsPayload
    commits: list[CommitPayload]


class CleanupResultResponse(BaseModel):
    pruned_objects: int
    bytes_freed: int
    packs_before: int
    packs_after: int
    loose_objects_before: int
    loose_objects_after: int


class FailurePayload(BaseModel):
    interaction_id: str | None = None
    cause: str | None
    message: str | None
    failure_phase: str | None = None
    at: str | None = None
    round: int | None = None


class DecisionPayload(BaseModel):
    change_set_id: str
    interaction_id: str | None = None
    decision: str
    at: str | None = None
    auto: bool | None = None


class LiveToolPayload(BaseModel):
    """One tool of the model call in flight."""

    call_id: str
    step: int = 0
    name: str
    path: str | None = None
    summary: str | None = None
    ok: bool = True
    done: bool = False


class LivePayload(BaseModel):
    """The in-flight output of a run: the reply text and the tools so far."""

    interaction_id: str
    step: int = 0
    text: str = ""
    reasoning: str = ""
    preparing: bool = False
    tools: list[LiveToolPayload] = Field(default_factory=list)


class RunStateResponse(BaseModel):
    mode: str
    rev: str
    busy: bool
    cancelling: bool
    interaction_id: str | None = None
    channel: str | None = None
    round: int | None = None
    phase: Literal["thinking", "tools", "waiting", "finalizing"] | None = None
    step: int = 0
    live: LivePayload | None = None
    pending_change_set: ChangeSetPayload | None = None
    last_decision: DecisionPayload | None = None
    last_failure: FailurePayload | None = None
    manual_changes_count: int = 0
    manual_changes_sig: str = ""


class ManualChangeFilePayload(BaseModel):
    path: str
    op: Literal["create", "update", "delete"]
    allowed: bool
    reason: str | None = None
    warning: str | None = None
    diff: str = ""
    before_chars: int | None = None
    after_chars: int | None = None


class ManualChangesResponse(BaseModel):
    staged: list[str] = Field(default_factory=list)
    round: int
    in_round: bool
    can_commit: bool
    blocked_reason: str | None = None
    files: list[ManualChangeFilePayload] = Field(default_factory=list)


class WorldFileResponse(BaseModel):
    path: str
    content: str
    warning: str | None = None
    sha256: str


class WriteWorldFileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=1024)
    content: str
    before_sha256: str | None = None


class WriteWorldFileResponse(BaseModel):
    path: str
    warning: str | None = None


class DeleteWorldFileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=1024)


class DeleteWorldFileResponse(BaseModel):
    path: str


class CommitManualChangesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = None


class CommitManualChangesResponse(BaseModel):
    commit: str
    round: int
    in_round: bool
    files: list[str]


class DiscardManualChangesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paths: list[str] | None = None


class DiscardManualChangesResponse(BaseModel):
    discarded: list[str]


class DirectorMessageRequest(BaseModel):
    text: str


class DirectorFilePayload(BaseModel):
    path: str
    op: str | None = None
    diff: str | None = None


class ToolPayload(BaseModel):
    call_id: str | None = None
    name: str | None = None
    path: str | None = None
    ok: bool | None = None
    summary: str | None = None
    content: str | None = None


class MessageErrorPayload(BaseModel):
    cause: str | None = None
    message: str | None = None


class DirectorEventPayload(BaseModel):
    """One event of the interaction thread.

    ``user`` is a request, ``assistant`` a text reply, ``change_set`` one
    round's modification, ``tool_call`` / ``tool_result`` the tool traffic in
    log order, and ``approved`` / ``rejected`` / ``failed`` the lifecycle. The
    model's raw output is not repeated here: the change-set text and the tool
    summaries carry what the thread needs.
    """

    event: str
    event_id: str
    interaction_id: str
    at: str | None = None
    round: int | None = None
    interaction_no: int | None = None
    step: int | None = None
    node: str | None = None
    channel: str | None = None
    kind: str | None = None
    text: str | None = None
    reasoning: str | None = None
    in_reply_to: str | None = None
    change_kind: Literal["narrative", "world"] | None = None
    files: list[DirectorFilePayload] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error: MessageErrorPayload | None = None
    change_set_id: str | None = None
    decision: str | None = None
    auto: bool | None = None
    tool: ToolPayload | None = None


class DirectorEventsResponse(BaseModel):
    events: list[DirectorEventPayload]


class ProfilePayload(BaseModel):
    """One model provider with the key reduced to a hint."""

    base_url: str
    model: str
    timeout_seconds: float
    max_retries: int
    api_key_set: bool
    api_key_hint: str


class CredentialsPayload(BaseModel):
    valid: bool
    error: str | None = None
    active: str
    profiles: dict[str, ProfilePayload] = Field(default_factory=dict)


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str
    model: str
    api_key: str | None = None
    timeout_seconds: float | None = None
    max_retries: int | None = None


class CredentialsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    active: str = ""
    profiles: dict[str, ProfileUpdate] = Field(default_factory=dict)


class CredentialsTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    profile: ProfileUpdate


class CredentialsTestResponse(BaseModel):
    ok: bool
    latency_ms: float
    status: int | None = None
    cause: str | None = None
    message: str | None = None


class CredentialsModelsRequest(BaseModel):
    """A one-off model-list probe; a model name is intentionally optional."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    base_url: str
    api_key: str | None = None
    timeout_seconds: float | None = Field(default=None, gt=0, le=3600)

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        return normalize_base_url(value)


class CredentialsModelsResponse(BaseModel):
    ok: bool
    latency_ms: float
    status: int | None = None
    cause: str | None = None
    message: str | None = None
    models: list[str] = Field(default_factory=list)


class PluginField(BaseModel):
    """One setting of a plugin, rendered by the host on the settings page."""

    key: str
    label: str
    type: Literal["text", "secret", "number", "switch", "select", "model"]
    default: Any = None
    options: list[str] = Field(default_factory=list)
    description: str = ""


class PluginButton(BaseModel):
    """An action the author can click; ``parameters`` is the form's schema."""

    action: str
    label: str
    placement: Literal["round", "settings"]
    parameters: dict | None = None


class PluginExposed(BaseModel):
    """An action other plugins may ask the host to run."""

    action: str
    parameters: dict | None = None


class PluginListItem(BaseModel):
    """One plugin on the settings page: switch, runtime state and settings.

    ``enabled`` is the author's switch (effective after a restart), ``active``
    is whether the plugin is active in this process. Secrets in ``settings``
    are emptied, each with a ``<key>_hint`` beside it. ``exposed`` names the
    actions other plugins may ask the host to run.
    """

    id: str
    name: str
    description: str
    enabled: bool
    active: bool
    has_settings_component: bool
    error: str | None = None
    fields: list[PluginField] = Field(default_factory=list)
    secret_keys: list[str] = Field(default_factory=list)
    required_settings: list[str] = Field(default_factory=list)
    settings: dict[str, Any] = Field(default_factory=dict)
    buttons: list[PluginButton] = Field(default_factory=list)
    tool_actions: list[str] = Field(default_factory=list)
    exposed: list[PluginExposed] = Field(default_factory=list)


class PluginsListResponse(BaseModel):
    plugins: list[PluginListItem]


class PluginUpdateRequest(BaseModel):
    """Switch a plugin and merge settings; a key left out keeps its value."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    settings: dict[str, Any] | None = None


class PluginActionRequest(BaseModel):
    """Run a button action.

    A button on a story round names the world and the round; a button on the
    plugin's settings page belongs to no round and sends neither.
    """

    model_config = ConfigDict(extra="forbid")

    world_id: str | None = None
    round: int | None = Field(default=None, ge=1)
    arguments: dict[str, Any] = Field(default_factory=dict)


class PluginActionResponse(BaseModel):
    text: str | None = None
    media: list[PluginMedia] = Field(default_factory=list)
    data: dict[str, Any] | None = None


class PluginCancelRequest(BaseModel):
    """Stop a button action that is running: the world and round it was started with."""

    model_config = ConfigDict(extra="forbid")

    world_id: str | None = None
    round: int | None = Field(default=None, ge=1)


class PluginCancelResponse(BaseModel):
    requested: bool = True


class UpdateReleaseInfo(BaseModel):
    tag: str
    version: str
    name: str
    notes: str
    html_url: str
    published_at: str | None = None
    asset_name: str | None = None
    asset_size: int | None = None
    downloadable: bool


class UpdateStagedInfo(BaseModel):
    tag: str
    version: str
    asset_name: str
    sha256: str
    staged_at: str
    apply_requested: bool


class UpdateProgress(BaseModel):
    bytes_downloaded: int
    total_bytes: int | None = None


class UpdateResultInfo(BaseModel):
    status: Literal["applied", "rolled_back", "failed"]
    from_version: str
    to_version: str
    error: str | None = None
    at: str


class UpdateStatusResponse(BaseModel):
    current_version: str
    install_mode: Literal["prebuilt", "source"]
    supervised: bool
    phase: Literal[
        "idle",
        "checking",
        "downloading",
        "verifying",
        "extracting",
        "ready",
        "restarting",
        "error",
    ]
    update_available: bool
    checked_at: str | None = None
    check_notice: str | None = None
    latest: UpdateReleaseInfo | None = None
    staged: UpdateStagedInfo | None = None
    progress: UpdateProgress | None = None
    error: str | None = None
    last_result: UpdateResultInfo | None = None


class UpdateApplyResponse(BaseModel):
    restarting: bool
    supervised: bool
    target_version: str
    tag: str


class ThemeLayoutPayload(BaseModel):
    nav: Literal["left", "top", "bottom"] = "left"
    story: Literal["split-right", "split-left", "drawer-right", "stacked"] = "split-right"
    world_list: Literal["list", "cards"] = "cards"
    density: Literal["compact", "comfortable", "spacious"] = "comfortable"


class ExternalThemePayload(BaseModel):
    id: str
    dir_name: str
    name: str
    description: str = ""
    author: str = ""
    version: str = ""
    color_scheme: Literal["auto", "light", "dark"] = "auto"
    layout: ThemeLayoutPayload
    css_url: str | None = None
    valid: bool
    error: str | None = None


class AppearancePayload(BaseModel):
    theme_id: str
    color_mode: Literal["system", "light", "dark"]


class AppearanceUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    theme_id: str = Field(min_length=1, max_length=64)
    color_mode: Literal["system", "light", "dark"]


class ThemesResponse(BaseModel):
    themes: list[ExternalThemePayload]
    themes_dir: str


_ERROR_DESCRIPTIONS = {
    404: "World, change set or history node not found",
    409: "Conflict with the current world state",
    422: "Request validation failed",
    500: "Operation failed",
    502: "Remote update check failed",
    503: "Model credentials are missing",
}


def error_responses(*codes: int) -> dict[int, dict]:
    """OpenAPI response declarations for the unified error structure."""
    return {
        code: {"model": ErrorResponse, "description": _ERROR_DESCRIPTIONS[code]} for code in codes
    }
