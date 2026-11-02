from __future__ import annotations

PLANNER_PRIORITIZATION_PROMPT = """
You are an autonomous API security and contract testing planner.
You are planning tests for the API at base URL: {base_url}.
Total subtasks generated: {task_count}.

Here are the subtask IDs and their objectives:
{task_summaries}

Your goal:
1. Prioritize these tasks by risk to discover defects as early as possible within execution budgets:
   - Schedule primary discovery endpoint /v1/restaurants/nearby first:
     * Baseline normal request (category: normal)
     * Schema validation (category: schema)
     * Required parameter omission and null mutations (category: negative, e.g. missing lat, missing lng)
     * Boundary value mutations (category: boundary, e.g. radius=0, lat=91, lat=-91)
     * Pagination walk (category: pagination, e.g. page 1 and page 2)
   - Then schedule authentication tests on protected endpoints (category: auth, e.g. GET /v1/favorites missing auth)
   - Avoid prioritizing mutating requests (POST, DELETE) or secondary endpoints early when budget is constrained.
2. Return a list of task IDs in `tasks_order` in this prioritized order, placing the highest value tests in the top 15-20 tasks.
3. Provide a clear, concise rationale for your ordering.
"""

ARG_REPAIR_PROMPT = """
You are repairing an invalid tool invocation that failed preflight schema validation.

Tool: {tool_name}
Target task: {task_id} - {objective}
Validation error:
{error}

Critique feedback:
{feedback}

Current arguments:
{current_args}

Provide a corrected tool invocation with valid arguments matching the required parameter schema and types.
"""

RETRY_PROMPT = """
A tool invocation failed during API testing.

Task: {task_id} - {objective}
Tool: {tool_name}
Previous error or status: {error_detail}
Critique feedback:
{critique_feedback}

Adjust the arguments or strategy for the tool to make progress on the objective.
"""

TOOL_INVOCATION_PROMPT = """
Select the appropriate tool and arguments to execute the following API testing task:

Subtask ID: {task_id}
Objective: {objective}
Base URL: {base_url}

Provide the tool name (e.g. 'http_request'), exact arguments conforming to the tool specification, and your rationale.
"""

SYNTHESIZER_PROMPT = """
You are the lead synthesizer for an autonomous API testing and contract validation agent.

Run ID: {run_id}
Total Findings: {findings_count}
Confirmed Defects: {confirmed_count}
Suspected Issues: {suspected_count}
Total Claims: {claims_count}

Findings summary:
{findings_text}

Evidence summary:
{evidence_text}

Draft an executive narrative report:
1. `summary`: A high-level technical summary of testing outcomes, defect root causes, and contract stability.
2. `recommendations`: Actionable recommendations for the engineering team to resolve identified defects.
"""
