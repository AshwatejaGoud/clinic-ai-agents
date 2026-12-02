"""Base class for conversational agents (Front Desk, Clinic Ops).

The agent loop (ReAct style):
    1. Send the conversation + tool schemas to the LLM.
    2. LLM asks for tool calls -> our code runs them -> results go back -> repeat.
    3. LLM answers with text -> done.
    4. Hard stop after MAX_AGENT_STEPS (no infinite loops).
If the LLM fails (no key, quota, outage) the agent falls back to its rule-based mock_run.
"""
import json
import logging
import time

from app import config
from app.brain import trace
from app.tools import TOOLS, ToolContext, call_tool

log = logging.getLogger("uvicorn.error")


class ChatAgent:
    name = "agent"
    label = "Agent"
    tool_names: list[str] = []

    def system_prompt(self, ctx: ToolContext, clinic: dict) -> str:
        raise NotImplementedError

    def mock_run(self, message: str, ctx: ToolContext, clinic: dict, history: list[dict]) -> str:
        raise NotImplementedError

    # ---- public ----
    def run(self, message: str, ctx: ToolContext, clinic: dict, history: list[dict]) -> str:
        trace("agent", agent=self.name, input=message, conversation_id=ctx.conversation_id)
        if not config.MOCK_MODE:
            try:
                return self.llm_run(message, ctx, clinic, history)
            except Exception as exc:
                log.warning("%s: LLM failed, using fallback: %s", self.name, str(exc)[:150])
                trace("fallback", agent=self.name, reason=str(exc)[:120])
        return self.mock_run(message, ctx, clinic, history)

    def use_tool(self, name: str, args: dict, ctx: ToolContext):
        start = time.perf_counter()
        result = call_tool(name, ctx, args)
        trace("tool", agent=self.name, tool=name, args=args, result=_preview(result),
              ms=round((time.perf_counter() - start) * 1000, 1), conversation_id=ctx.conversation_id)
        return result

    # ---- Gemini function calling ----
    def llm_run(self, message: str, ctx: ToolContext, clinic: dict, history: list[dict]) -> str:
        from google.genai import types
        from app.llm import get_client

        declarations = [types.FunctionDeclaration(name=TOOLS[n].name, description=TOOLS[n].description,
                                                  parameters_json_schema=TOOLS[n].parameters)
                        for n in self.tool_names]
        cfg = types.GenerateContentConfig(
            system_instruction=self.system_prompt(ctx, clinic),
            tools=[types.Tool(function_declarations=declarations)],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            temperature=0.2,
        )
        # Short-term memory: previous turns of this conversation become the LLM's context.
        contents = []
        for m in history:
            role = "user" if m["role"] in ("patient", "staff") else "model"
            text = m["text"] + (f"\n[offered slots: {m['meta']['offered']}]" if m.get("meta", {}).get("offered") else "")
            contents.append(types.Content(role=role, parts=[types.Part.from_text(text=text)]))
        if contents and contents[0].role == "model":       # conversation was started by the clinic
            contents.insert(0, types.Content(role="user", parts=[types.Part.from_text(text="(clinic started this chat)")]))
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=message)]))

        for _ in range(config.MAX_AGENT_STEPS):
            resp = get_client().models.generate_content(model=config.GEMINI_MODEL, contents=contents, config=cfg)
            calls = resp.function_calls or []
            if not calls:
                return (resp.text or "").strip()
            contents.append(resp.candidates[0].content)               # the model's tool request
            parts = [types.Part.from_function_response(
                        name=c.name, response={"result": self.use_tool(c.name, dict(c.args or {}), ctx)})
                     for c in calls]
            contents.append(types.Content(role="user", parts=parts))   # tool results back to the model
        return "Sorry, I couldn't finish that. A team member will help you shortly."


def _preview(result, limit: int = 1500):
    text = json.dumps(result, default=str)
    return result if len(text) <= limit else text[:limit] + "..."
