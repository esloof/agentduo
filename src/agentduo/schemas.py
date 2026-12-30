import json

from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator, AwareDatetime

Text = Annotated[str, Field(min_length=1, max_length=4096, pattern=r"\S")]
Oid = Annotated[str, Field(pattern="^[0-9a-f]{40}$")]
Role = Literal["builder", "reviewer", "validator"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)


class Task(Strict):
    title: Text
    instruction: Text
    acceptance_criteria: list[Text] = Field(min_length=1, max_length=32)
    profile: Literal["python"]


class Command(Strict):
    argv: list[Text] = Field(min_length=1)
    timeout_seconds: int = Field(gt=0)


class Settings(Strict):
    root: str = "/var/lib/agentduo"
    socket: str = "/run/agentduo/admin"
    port: int = 6387
    roles: dict[Literal["builder", "reviewer"], Literal["codex", "claude"]] = {
        "builder": "codex", "reviewer": "claude"}
    paths: dict[str, str] = {"codex": "/opt/agentduo/bin/codex", "claude": "/opt/agentduo/bin/claude"}
    models: dict[str, str | None] = {"codex": None, "claude": None}
    max_active_tasks: Literal[1] = 1
    max_correction_rounds: int = Field(3, ge=0, le=3)
    max_transport_retries: int = Field(2, ge=0, le=5)
    step_timeout_seconds: int = Field(900, gt=0)
    task_timeout_seconds: int = Field(3600, gt=0)
    heartbeat_interval_seconds: int = Field(10, gt=0)
    lease_timeout_seconds: int = 60
    task_soft_limit_usd: float = Field(5., gt=0)
    require_known_cost_for_usd_limit: bool = False
    claude_turns: int = Field(12, gt=0)
    retention_days: int = Field(14, ge=1)
    min_free_mb: int = Field(512, ge=32)
    memory_mb: int = Field(768, ge=128, le=1024)
    processes: int = Field(40, ge=8, le=48)
    commands: list[Command] = Field(default=[Command(argv=["/usr/bin/python3","-P","-m","unittest","discover"],timeout_seconds=120)], min_length=1, max_length=8)

    protected_tests: list[Text] = Field(default=["test*.py","*_test.py","conftest.py",
        "tests/*","*/tests/*"],max_length=32)

    @model_validator(mode="after")
    def check(self):
        if (set(self.roles.values()) != {"codex","claude"} or
                self.lease_timeout_seconds < 3*self.heartbeat_interval_seconds or
                any(not Path(self.paths[k]).is_absolute() for k in self.roles.values()) or
                any(not c.argv[0].startswith("/usr/bin/") for c in self.commands)):
            raise ValueError("configuration")
        return self


class Build(Strict):
    summary: Text


class Finding(Strict):
    id: Text
    severity: Literal["critical", "high", "medium", "low"]
    file: Text
    line: int = Field(ge=1)
    problem: Text
    evidence: Text
    suggested_fix: Text


class Criterion(Strict):
    id: Text
    status: Literal["passed", "failed", "not_verified"]
    evidence: Text


class Review(Build):
    verdict: Literal["approved", "changes_requested", "blocked"]
    findings: list[Finding] = Field(max_length=32)
    acceptance_criteria: list[Criterion] = Field(min_length=1,max_length=32)

    @model_validator(mode="after")
    def consistent(self):
        if self.verdict == "approved" and (
            any(f.severity in ("critical","high") for f in self.findings)
            or any(c.status != "passed" for c in self.acceptance_criteria)):
            raise ValueError("inconsistent approval")
        if self.verdict == "changes_requested" and not self.findings:
            raise ValueError("missing findings")
        return self


class Artifact(Strict):
    id: UUID
    size: int = Field(ge=1,le=1048576)
    sha256: str = Field(pattern="^[a-f0-9]{64}$")


class Request(Strict):
    context: Artifact


class Result(Strict):
    report: Artifact


class Failure(Strict):
    reason: Literal["temporary","login","uncertain","invalid","infrastructure","timeout","cancelled"]


class Heartbeat(Strict):
    progress: int = Field(ge=0)


class Cancel(Strict):
    reason: Literal["operator","deadline","lease"]


class Event(Strict):
    schema_version: Literal[1] = 1
    event_id: UUID = Field(default_factory=uuid4)
    task_id: UUID
    step_id: UUID
    attempt_id: UUID
    kind: Literal["build.requested","review.requested","validation.requested",
                  "build.result","review.result","validation.result","failure","heartbeat","cancellation"]
    sender: Literal["coordinator","builder","reviewer","validator"]
    recipient: Literal["coordinator","builder","reviewer","validator"]
    round: int = Field(ge=0,le=3)
    delivery_attempt: int = Field(ge=1)
    fencing_token: int = Field(gt=0)
    created_at: AwareDatetime
    deadline_at: AwareDatetime
    correlation_id: UUID
    causation_id: UUID | None
    base_commit: Oid
    candidate_commit: Oid | None
    payload: Request | Result | Failure | Heartbeat | Cancel

    @model_validator(mode="after")
    def route(self):
        outbound = self.kind.endswith(".requested") or self.kind=="cancellation"
        role, peer = (self.recipient,self.sender) if outbound else (self.sender,self.recipient)
        prefix = {"builder":"build","reviewer":"review","validator":"validation"}.get(role)
        expected = {"failure":Failure,"heartbeat":Heartbeat,"cancellation":Cancel,
                    f"{prefix}.requested":Request,f"{prefix}.result":Result}
        if (not prefix or peer!="coordinator" or not isinstance(self.payload,expected.get(self.kind,()))
            or any(t.utcoffset().total_seconds() for t in (self.created_at,self.deadline_at))):
            raise ValueError("invalid route")
        return self

    @classmethod
    def parse(cls, raw: bytes):
        if len(raw)>8192:
            raise ValueError("size")
        obj=json.loads(raw)
        if (not isinstance(obj,dict) or set(obj)!=set(cls.model_fields) or
                not all(isinstance(obj[k],str) and "T" in obj[k] for k in ("created_at","deadline_at"))):
            raise ValueError("invalid envelope")
        return cls.model_validate_json(raw)


class Check(Strict):
    argv: list[str]
    exitcode: int
    duration: float
    stdout: str
    stderr: str
    candidate_commit: Oid


class Report(Strict):
    content: Build | Review | list[Check]
    session: str | None = None
    usage: dict[str,int] = {}
    usd: float | None = Field(None,ge=0)


if __name__=="__main__":
    import yaml
    for model in (Task,Event,Build,Review,Report,Settings):
        schema=model.model_json_schema()
        if model is Event:
            schema["required"]=list(model.model_fields)
        Path(f"schemas/{model.__name__}.json").write_text(json.dumps(schema,indent=2)+"\n")
    Path("config/config.example.yaml").write_text(yaml.safe_dump(Settings().model_dump(),sort_keys=False))
