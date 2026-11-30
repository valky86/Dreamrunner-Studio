"""隔离产物、缓存键与任务状态。

缓存键必须包含实体、资产内容、音频实测数据、候选池、目标、能力、成本、
编译器与适配器版本；只按 brief 文本或文件名缓存是不允许的。

JobRecord 是真实任务状态机；ExecutionManifest.state 只是编译产物汇总。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .types import canonical_hash

ARTIFACT_NAMES = ("request.json", "capabilities.json", "constraints.json", "story.json",
                  "targets.json", "candidates.json", "costs.json", "solver_result.json",
                  "plan.json", "validation.json", "compiled_manifest.json",
                  "recommendations.json", "report.md", "observations.json")

JOB_STATES = ("READY", "SUBMITTING", "SUBMITTED", "SUBMISSION_UNKNOWN", "RUNNING",
              "SUCCEEDED", "FAILED", "CANCELLED")

ALLOWED_TRANSITIONS = {
    "READY": {"SUBMITTING", "CANCELLED"},
    "SUBMITTING": {"SUBMITTED", "SUBMISSION_UNKNOWN", "FAILED", "CANCELLED"},
    "SUBMITTED": {"RUNNING", "SUCCEEDED", "FAILED", "CANCELLED"},
    "SUBMISSION_UNKNOWN": {"SUBMITTED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED"},
    "RUNNING": {"SUCCEEDED", "FAILED", "CANCELLED"},
    "SUCCEEDED": set(),
    "FAILED": set(),
    "CANCELLED": set(),
}


class JobTransitionError(RuntimeError):
    pass


@dataclass
class JobRecord:
    job_id: str
    state: str = "READY"
    provider_job_id: str | None = None
    plan_id: str | None = None
    revision: int = 1
    payload_hash: str | None = None
    idempotency_key: str | None = None
    attempts: int = 0
    history: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.state not in JOB_STATES:
            raise ValueError(f"非法任务状态 {self.state!r}")

    def transition(self, state: str, *, reason: str = "", actor: str = "energy") -> "JobRecord":
        if state not in JOB_STATES:
            raise ValueError(f"非法任务状态 {state!r}")
        if state not in ALLOWED_TRANSITIONS[self.state]:
            raise JobTransitionError(f"{self.job_id}: {self.state} → {state} 不允许")
        self.history.append({"from": self.state, "to": state, "reason": reason, "by": actor})
        self.state = state
        return self

    @property
    def blocks_resubmission(self) -> bool:
        return self.state in ("SUBMITTING", "SUBMISSION_UNKNOWN")

    def to_dict(self) -> dict[str, Any]:
        return {"job_id": self.job_id, "state": self.state,
                "provider_job_id": self.provider_job_id, "plan_id": self.plan_id,
                "revision": self.revision, "payload_hash": self.payload_hash,
                "idempotency_key": self.idempotency_key, "attempts": self.attempts,
                "history": list(self.history)}


@dataclass
class AdapterCapabilities:
    """重试前必须知道服务是否幂等、是否可按请求键查询、是否可取消。"""
    idempotency_key_supported: bool = False
    lookup_supported: bool = False
    cancellation_supported: bool = False
    evidence: str = "未核验"

    def resubmission_policy(self) -> str:
        if self.idempotency_key_supported:
            return "retry_same_key"
        if self.lookup_supported:
            return "query_before_resubmit"
        return "manual_resolution_required"

    def to_dict(self) -> dict[str, Any]:
        return {"idempotency_key_supported": self.idempotency_key_supported,
                "lookup_supported": self.lookup_supported,
                "cancellation_supported": self.cancellation_supported,
                "evidence": self.evidence,
                "resubmission_policy": self.resubmission_policy()}


def job_path(root: str | Path, job_id: str) -> Path:
    safe = "".join(ch for ch in job_id if ch.isalnum() or ch in "-_") or "job"
    return Path(root) / "jobs" / f"{safe}.json"


def save_job(root: str | Path, job: JobRecord) -> Path:
    path = job_path(root, job.job_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(job.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)          # 原子替换只防本地并发写坏文件
    return path


def load_job(root: str | Path, job_id: str) -> JobRecord | None:
    path = job_path(root, job_id)
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    job = JobRecord(data["job_id"], data.get("state", "READY"))
    job.provider_job_id = data.get("provider_job_id")
    job.plan_id = data.get("plan_id")
    job.revision = int(data.get("revision") or 1)
    job.payload_hash = data.get("payload_hash")
    job.idempotency_key = data.get("idempotency_key")
    job.attempts = int(data.get("attempts") or 0)
    job.history = list(data.get("history") or [])
    return job


# --------------------------------------------------------------------------- cache
def cache_key(*, request: Mapping[str, Any], constraints: Any, targets: Any,
              candidates: Any, capabilities: Any, entities: Any, assets: Any,
              audio: Any, costs: Any, compiler_version: str, adapter_version: str,
              model: str | None = None, prompt_version: str | None = None,
              solver: Any = None) -> str:
    """显式列出全部输入；缺一项都会让缓存失去可解释性。"""
    return canonical_hash({
        "request": request, "constraints": constraints, "targets": targets,
        "candidates": candidates, "capabilities": capabilities, "entities": entities,
        "assets": assets, "audio": audio, "costs": costs,
        "compiler_version": compiler_version, "adapter_version": adapter_version,
        "model": model, "prompt_version": prompt_version, "solver": solver,
    })


def asset_content_key(assets: Any) -> str:
    """资产内容身份：临时下载地址变化不改变内容身份；同名不同内容必须失效。"""
    return canonical_hash(assets)


# --------------------------------------------------------------------------- artifacts
class ArtifactWriter:
    """每次运行一个独立命名空间；shadow 用独立子目录，不覆盖生产文件。"""

    def __init__(self, root: str | Path, *, request_id: str, mode: str) -> None:
        self.dir = Path(root) / mode / request_id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.mode = mode

    def write(self, name: str, data: Any) -> Path:
        if name not in ARTIFACT_NAMES and name not in ("energy_report.json", "gate_migration.json"):
            raise ValueError(f"未知产物名 {name}")
        path = self.dir / name
        if name.endswith(".md"):
            path.write_text(str(data), encoding="utf-8")
        else:
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def write_all(self, payload: Mapping[str, Any]) -> list[Path]:
        return [self.write(name, value) for name, value in payload.items()]


def summarize_report(report: Mapping[str, Any]) -> str:
    lines = [f"# Energy 运行报告 · {report.get('mode')}", "",
             f"- 状态：{report.get('business_status')}（raw {report.get('raw_status')}，"
             f"backend {report.get('backend')}）",
             f"- 目标值：{report.get('objective')}",
             f"- 范围：{report.get('scope')}", ""]
    diff = report.get("diff") or {}
    if diff:
        lines += ["## 结构差异", "",
                  f"- 生成段 {diff.get('segments_before')} → {diff.get('segments_after')}",
                  f"- 可见镜 {diff.get('visible_shots_before')} → {diff.get('visible_shots_after')}",
                  f"- 总时长 {diff.get('duration_before')}s → {diff.get('duration_after')}s", ""]
    compiled = report.get("compiled") or {}
    if compiled:
        lines += ["## 编译与准入", "",
                  f"- 准入：{compiled.get('render_admission')}",
                  f"- 阻断：{', '.join(compiled.get('blockers') or []) or '无'}", ""]
    if report.get("notes"):
        lines += ["## 说明", ""] + [f"- {n}" for n in report["notes"]]
    return "\n".join(lines) + "\n"
