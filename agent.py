"""
agent.py -- assembles a LangGraph agent whose system prompt carries ONLY
Tier-1 skill metadata. The skill bodies (Tier 2) and bundled resources
(Tier 3) are pulled in incrementally, via tools, at run time.
"""
from __future__ import annotations

import inspect
from pathlib import Path

from langchain_anthropic import ChatAnthropic
from langgraph.prebuilt import create_react_agent

from skill_runtime import SkillRegistry, make_skill_tools
from flight_tool import Caller, build_flight_tools


SYSTEM_TEMPLATE = """You are an enterprise assistant with access to a library of SKILLS.

Only each skill's name and description is shown below -- the full instructions
are NOT loaded yet. Work incrementally:

1. When a request matches a skill's description, FIRST call load_skill(<name>)
   to load its full instructions, then follow them exactly.
2. A loaded skill may tell you to read a bundled file with
   read_skill_resource(<name>, <path>), run a bundled script with
   run_skill_script(...), or call a domain tool. Load those only when the
   instructions call for them.
3. Do not attempt a task a skill covers without loading that skill first.
4. If no skill matches, answer directly.

## Available Skills
{skills}
"""


def _agent_with_prompt(llm, tools, system_prompt):
    """create_react_agent's system-prompt kwarg has been renamed across
    versions (`prompt` today, `state_modifier`/`messages_modifier` before).
    Pick whichever the installed version accepts."""
    params = inspect.signature(create_react_agent).parameters
    for kw in ("prompt", "state_modifier", "messages_modifier"):
        if kw in params:
            return create_react_agent(llm, tools, **{kw: system_prompt})
    # Last resort: no prompt kwarg -- prepend the system message manually.
    return create_react_agent(llm, tools)


def build_agent(caller: Caller,
                skills_dir: str | Path = "skills",
                model: str = "claude-sonnet-5",
                on_event=None,
                temperature: float | None = None):
    """Returns (agent, registry). `on_event` receives TierEvents as loading
    happens, so callers can observe progressive disclosure live.

    `temperature` is omitted by default: newer Anthropic models reject the
    parameter ("`temperature` is deprecated for this model"). Pass a float
    only if you're targeting an older model that still accepts it."""
    registry = SkillRegistry(skills_dir, on_event=on_event)
    registry.discover()                                    # Tier 1

    system_prompt = SYSTEM_TEMPLATE.format(skills=registry.metadata_block())
    tools = make_skill_tools(registry) + build_flight_tools(caller)

    kwargs = {} if temperature is None else {"temperature": temperature}
    llm = ChatAnthropic(model=model, **kwargs)
    agent = _agent_with_prompt(llm, tools, system_prompt)  # tool specs bind here
    return agent, registry
