from __future__ import annotations
from typing import Any, Callable, Dict, List, Optional, Type
from pydantic import BaseModel
from app.tools.http_request import HttpRequestArgs, execute_http_request, ToolResult
from app.tools.web_search import WebSearchArgs, execute_web_search
from app.tools.run_python import RunPythonArgs, execute_run_python
from app.tools.query_results_db import QueryResultsDbArgs, execute_query_results_db
from app.tools.rag_search import RagSearchArgs, execute_rag_search
from app.tools.sys_inspect import SysInspectArgs, execute_sys_inspect
from app.tools.read_file import ReadFileArgs, execute_read_file
from app.tools.schema_validate import SchemaValidateArgs, execute_schema_validate


class ToolSpec(BaseModel):
    name: str
    category: str
    description: str
    argument_model: Type[BaseModel]
    timeout_s: float = 10.0

    @property
    def args_model(self) -> Type[BaseModel]:
        return self.argument_model


FALLBACKS: Dict[str, List[str]] = {
    "rag_search": ["web_search"],
    "web_search": ["rag_search"],
    "run_python": ["deterministic_generators"],
    "sys_inspect": ["read_file"],
    "query_results_db": ["run_python"],
    "http_request": [],
}


TOOL_REGISTRY: Dict[str, ToolSpec] = {
    "http_request": ToolSpec(

        name="http_request",
        category="function_calling",
        description="Performs HTTP requests with safety allowlist and mutating checks.",
        argument_model=HttpRequestArgs,
        timeout_s=10.0,
    ),
    "web_search": ToolSpec(
        name="web_search",
        category="search",
        description="Searches external technical documentation via Tavily API.",
        argument_model=WebSearchArgs,
        timeout_s=10.0,
    ),
    "run_python": ToolSpec(
        name="run_python",
        category="code_and_compute",
        description="Executes sandboxed Python scripts with resource limits.",
        argument_model=RunPythonArgs,
        timeout_s=5.0,
    ),
    "query_results_db": ToolSpec(
        name="query_results_db",
        category="code_and_compute",
        description="Runs read-only SQL queries over evidence and run state database.",
        argument_model=QueryResultsDbArgs,
        timeout_s=5.0,
    ),
    "rag_search": ToolSpec(
        name="rag_search",
        category="rag",
        description="Queries per-run isolated Chroma collection for spec and document chunks.",
        argument_model=RagSearchArgs,
        timeout_s=10.0,
    ),
    "sys_inspect": ToolSpec(
        name="sys_inspect",
        category="system",
        description="Executes allowlisted system inspection commands inside workspace.",
        argument_model=SysInspectArgs,
        timeout_s=5.0,
    ),
    "read_file": ToolSpec(
        name="read_file",
        category="system",
        description="Reads files safely within the designated workspace directory.",
        argument_model=ReadFileArgs,
        timeout_s=5.0,
    ),
    "schema_validate": ToolSpec(
        name="schema_validate",
        category="validation",
        description="Performs deterministic JSON schema validation with JSON path reporting.",
        argument_model=SchemaValidateArgs,
        timeout_s=5.0,
    ),
}
REGISTRY = TOOL_REGISTRY



def get_tool(name: str) -> Optional[ToolSpec]:
    return TOOL_REGISTRY.get(name)


def get_categories() -> List[str]:
    return sorted(list(set(t.category for t in TOOL_REGISTRY.values())))
