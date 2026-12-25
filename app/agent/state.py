from __future__ import annotations
from operator import add
from typing import Annotated, Any, Literal, Optional, TypedDict, Union
from pydantic import BaseModel, Field

TaskStatus = Literal["pending", "in_progress", "completed", "failed"]
TaskOutcome = Literal["unknown", "pass", "fail", "defect", "inconclusive"]
Category = Literal["normal", "negative", "boundary", "auth", "schema", "pagination", "infra"]
NodeName = Literal["planner", "executor", "validator", "meta_tool_handler", "synthesizer"]

class Expectation(BaseModel):
    status_codes: list[int]
    basis: Literal["documented", "inferred_source", "inferred_prose"] = "documented"
    source_ref: str = ""                      # e.g. "openapi#/paths/~1v1~1restaurants~1nearby/get/responses/400"
    response_schema: Optional[dict] = None


class TestCase(BaseModel):
    __test__ = False
    method: str
    path: str = ""
    endpoint: Optional[str] = None
    query: dict[str, Any] = {}
    headers: dict[str, str] = {}
    body: Optional[Any] = None
    mutated_field: Optional[str] = None  # which input was made invalid or boundary
    expectation: Expectation
    assert_status: bool = True
    mutated_value: Optional[Any] = None
    minimum: Optional[float] = None      # documented bounds of the mutated field
    maximum: Optional[float] = None
    guessed: list[str] = []              # inputs whose values the contract doesn't give, so they are made up

    def model_post_init(self, __context: Any) -> None:
        if not self.path and self.endpoint:
            self.path = self.endpoint
        elif not self.endpoint and self.path:
            self.endpoint = self.path


class SubTask(BaseModel):
    id: str
    endpoint: str                        # "GET /v1/restaurants/nearby"
    category: Category
    objective: str = ""
    description: Optional[str] = None
    priority: int = 0
    status: TaskStatus = "pending"
    outcome: TaskOutcome = "unknown"
    test_case: Optional[TestCase] = None
    primary_tool: str = "http_request"
    tool_args: dict[str, Any] = Field(default_factory=dict)  # fixed arguments for non-HTTP tasks
    note: Optional[str] = None           # why a task was skipped or left inconclusive
    parent_id: Optional[str] = None      # set on follow-up tasks from a hypothesis
    hypothesis_id: Optional[str] = None
    attempts: int = 0

    def model_post_init(self, __context: Any) -> None:
        if not self.objective and self.description:
            self.objective = self.description
        elif not self.description and self.objective:
            self.description = self.objective


class ToolCallRecord(BaseModel):
    call_id: str                         # "c_0007"
    subtask_id: str = ""
    tool: str = "http_request"
    args: dict[str, Any] = Field(default_factory=dict)  # redacted
    started_at: float = 0.0
    duration_ms: Union[int, float] = 0.0
    status: Literal["ok", "arg_error", "timeout", "tool_error", "empty", "nonzero_exit"] = "ok"
    error: Optional[str] = None

    output_ref: Optional[str] = None     # evidence id holding the output

class CheckResult(BaseModel):
    name: str                            # "status_code", "json_parse", "schema", "range", "content_type", "latency", "non_empty", "exit_code"
    passed: bool
    detail: str

class Evidence(BaseModel):
    evidence_id: str = ""                # "e_0007"
    id: Optional[str] = None
    call_id: Optional[str] = None
    subtask_id: Optional[str] = None
    request: dict[str, Any] = Field(default_factory=dict)
    response: dict[str, Any] = Field(default_factory=dict)
    checks: list[CheckResult] = Field(default_factory=list)
    source_doc: Optional[str] = None     # for RAG results: document id and chunk
    tool: Optional[str] = None
    status: Optional[str] = None

    def model_post_init(self, __context: Any) -> None:
        if not self.evidence_id and self.id:
            self.evidence_id = self.id
        elif not self.id and self.evidence_id:
            self.id = self.evidence_id


class Claim(BaseModel):
    claim_id: str
    text: str
    evidence_ids: list[str]              # must be non-empty
    kind: Literal["observation", "violation", "limitation"]

class Critique(BaseModel):
    subtask_id: str
    issue_type: Literal["ok", "api_defect", "test_construction_error", "infra_failure", "ambiguous_contract", "semantic_mismatch"]
    feedback: str                        # error context handed to the next attempt
    suggested_action: Literal["accept", "retry_same", "adjust_args", "switch_tool", "replan", "clarify", "give_up"]

class Hypothesis(BaseModel):
    id: str
    statement: str                       # "Backend does not enforce radius minimum"
    status: Literal["open", "confirmed", "refuted"]
    evidence_ids: list[str] = []
    follow_up_task_ids: list[str] = []

class Finding(BaseModel):
    id: str
    classification: Literal["contract_violation", "schema_mismatch", "auth_defect", "server_error", "pagination_defect", "other"]
    status: Literal["confirmed", "suspected", "inconclusive"]
    severity: Literal["low", "medium", "high"]
    endpoint: str
    parameter: Optional[str] = None
    expected: str
    actual: str
    expectation_basis: Literal["documented", "inferred_source", "inferred_prose"]
    evidence_ids: list[str]
    repro: list[str]                     # curl lines

class RouteDecision(BaseModel):
    decision: str                        # short verb phrase: "retry_with_adjusted_args"
    reason: str = Field(max_length=300)
    next_node: NodeName

class DecisionLogEntry(BaseModel):
    step: int
    node: NodeName
    subtask_id: Optional[str]
    decision: str
    reason: str
    next_node: NodeName
    ts: float

class MetaAction(BaseModel):
    name: Literal["update_plan", "critique_result", "request_clarification", "select_tool", "delegate_test"]
    args: dict[str, Any]

class ExecResult(BaseModel):
    call_id: str
    tool: str
    status: Literal["ok", "arg_error", "timeout", "tool_error", "empty", "nonzero_exit", "blocked"]
    evidence_id: Optional[str] = None
    error: Optional[str] = None

class ValidationResult(BaseModel):
    subtask_id: str
    deterministic: list[CheckResult]
    semantic_answers_subtask: Optional[bool] = None
    critique: Critique

class Budget(BaseModel):
    max_steps: int = 50
    max_tool_calls: int = 50
    max_replans: int = 5
    max_wall_clock_s: Union[int, float] = 60
    max_retries_per_tool: int = 2
    max_attempts_per_task: int = 4
    steps_used: int = 0
    tool_calls_used: int = 0
    replans_used: int = 0
    started_at: float = 0.0
    paused_at: Optional[float] = None    # set while waiting for a person; excluded from wall clock

def merge_by_key(left: dict, right: dict) -> dict:
    return {**(left or {}), **(right or {})}

class AgentState(TypedDict, total=False):
    run_id: str
    base_url: str
    config: dict                                         # RunConfig as dict
    spec: dict                                           # parsed endpoints and expectations
    source_path: Optional[str]                           # source code to compare with the spec
    doc_text: Optional[str]                              # prose requirements to compare with the spec
    postman: Optional[dict]                              # Postman collection used for extra cases
    seed_tasks: list[SubTask]                            # extra tasks from the harness; never from the API
    conflicts: dict[str, Any]                            # conflict id to ContractConflict fields
    plan: Annotated[dict[str, SubTask], merge_by_key]    # sub-task plan with statuses
    plan_dirty: bool                                     # validator or meta set this to force a replan
    current_task_id: Optional[str]
    selected_tool: Optional[str]
    tool_args: dict[str, Any]
    last_exec: Optional[ExecResult]
    tool_calls: Annotated[list[ToolCallRecord], add]
    tool_evidence: Annotated[dict[str, Evidence], merge_by_key]   # evidence id to record
    claims: Annotated[list[Claim], add]                  # claim to evidence links
    validation: Optional[ValidationResult]
    critique_feedback: Annotated[list[Critique], add]    # newest per subtask is injected into retries
    hypotheses: Annotated[dict[str, Hypothesis], merge_by_key]
    findings: Annotated[dict[str, Finding], merge_by_key]
    retry_count: dict[str, int]                          # key "task_id:tool" to retries used
    tool_health: dict[str, dict]                         # tool to {"consecutive_failures": int, "disabled": bool}
    budget: Budget
    pending_meta: Optional[MetaAction]
    meta_result: Optional[dict]
    clarifications: Annotated[list[dict], add]           # {"question", "answer"}
    decision_log: Annotated[list[DecisionLogEntry], add]
    status: Literal["running", "awaiting_input", "complete", "partial", "failed"]
    stop_reason: Optional[str]
