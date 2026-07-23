"""
demo.py -- shows the progressive disclosure actually happening.

  python demo.py --selftest     # NO API key needed: exercises the engine directly
  python demo.py                # live agent run (needs ANTHROPIC_API_KEY)

The self-test walks the three tiers by hand and prints a timeline showing that
context grows ONLY as each tier loads. The live run does the same thing, but the
tier events are driven by the model's own tool calls.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from skill_runtime import SkillRegistry, TierEvent, _approx_tokens
from flight_tool import Caller

SKILLS_DIR = Path(__file__).parent / "skills"


class Timeline:
    """Collects tier events and prints context growth over time."""
    def __init__(self):
        self.events: list[TierEvent] = []
        self.cum = 0

    def __call__(self, e: TierEvent):
        self.cum += e.approx_chars
        self.events.append(e)
        print(f"  [TIER {e.tier}] {e.action:<15} {e.detail}")
        print(f"            +{e.approx_chars:>5} chars "
              f"(~{_approx_tokens(e.approx_chars)} tok)  |  "
              f"cumulative context ~{_approx_tokens(self.cum)} tok")


def selftest():
    print("=" * 74)
    print("SELF-TEST -- SKILL.md progressive disclosure, without the LLM")
    print("=" * 74)
    tl = Timeline()
    reg = SkillRegistry(SKILLS_DIR, on_event=tl)

    print("\n1) DISCOVERY (Tier 1) -- only name+description enter context:\n")
    reg.discover()
    print("\n   System-prompt 'Available Skills' block:")
    for line in reg.metadata_block().splitlines():
        print("     " + line)
    print(f"\n   Bodies loaded so far: {list(reg._body_cache) or 'NONE'}"
          "  <- full instructions are NOT in context yet")

    print("\n2) ACTIVATION (Tier 2) -- model triggers only 'flight-search':\n")
    body = reg.load_body("flight-search")
    print(f"   -> loaded {len(body)} chars of instructions "
          f"(first line: {body.splitlines()[0]!r})")
    print("   Note: 'expense-report' was discovered but its body was NEVER loaded.")

    print("\n3) RESOURCE (Tier 3) -- instructions point to the travel policy:\n")
    policy = reg.read_resource("flight-search", "references/travel-policy.md")
    print(f"   -> loaded {len(policy)} chars from references/travel-policy.md")

    print("\n4) SECURITY -- a path-traversal attempt is refused:\n")
    try:
        reg.read_resource("flight-search", "../../etc/passwd")
    except Exception as exc:
        print(f"   -> blocked: {exc}")

    print("\nTIMELINE (context grows only as tiers load):")
    for i, e in enumerate(tl.events, 1):
        print(f"   {i}. tier {e.tier}: {e.action}  ({e.detail})")
    print(f"\n   Skills contributed ~{_approx_tokens(tl.cum)} tokens total, "
          "loaded on demand --")
    print("   an eager loader would have paid for every body + resource up front.")


def live():
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("Set ANTHROPIC_API_KEY to run the live agent.")
        print("Meanwhile, run:  python demo.py --selftest")
        return
    from agent import build_agent
    tl = Timeline()
    caller = Caller(user_id="u_1029", scopes=["travel:search"])
    agent, _ = build_agent(caller, SKILLS_DIR, on_event=tl)

    query = ("I need a business-class flight from JFK to London on "
             "2026-09-14 for one traveler.")
    print(f"\nUSER: {query}\n")
    print("TIER EVENTS (driven by the model's own tool calls):")
    result = agent.invoke({"messages": [("user", query)]})
    print("\nASSISTANT:\n" + result["messages"][-1].content)


if __name__ == "__main__":
    selftest() if "--selftest" in sys.argv else live()
