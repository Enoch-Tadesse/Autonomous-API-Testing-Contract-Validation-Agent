from __future__ import annotations
from typing import Any, Dict, List, Optional, Union
from pydantic import BaseModel, Field


class CreateRunRequest(BaseModel):
    spec: Union[str, Dict[str, Any]]
    base_url: str
    postman: Optional[Union[str, Dict[str, Any]]] = None
    source_path: Optional[str] = Field(default=None, description="Source code to compare with the spec, relative to the workspace")
    docs: Optional[str] = Field(default=None, description="Prose requirements to compare with the spec")
    config: Optional[Dict[str, Any]] = None


class CreateRunResponse(BaseModel):
    run_id: str
    status: str


class RunStatusResponse(BaseModel):
    run_id: str
    status: str
    budget_used: Dict[str, Any] = Field(default_factory=dict)
    current_task: Optional[str] = None
    stop_reason: Optional[str] = None


class ResumeRequest(BaseModel):
    answer: str


class ResumeResponse(BaseModel):
    run_id: str
    status: str


class CancelRunResponse(BaseModel):
    run_id: str
    status: str
    stop_reason: str


class DocumentUploadResponse(BaseModel):
    run_id: str
    filename: str
    chunks_ingested: int
