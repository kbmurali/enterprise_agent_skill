# A faithful SKILL.md agent in LangChain

A minimal LangChain/LangGraph agent that handles Anthropic **Agent Skills**
(`SKILL.md`) the way the real runtime does — most importantly, **progressive
(incremental) disclosure**: skills are loaded tier by tier instead of all at
once.

## The three tiers (and where each lives here)

| Tier | What loads | Real Agent Skills behavior | In this repo |
|------|-----------|----------------------------|--------------|
| 1 | **Metadata** — `name` + `description` of every skill | Always in context (~100 words/skill) | `SkillRegistry.discover()` parses **only** frontmatter and injects the listing into the system prompt |
| 2 | **SKILL.md body** — full instructions | Loaded only when a skill triggers | The model calls the `load_skill(name)` tool; the body enters context as the tool result |
| 3 | **Bundled resources** — `references/`, `assets/`, `scripts/` | Read on demand; scripts execute *without loading their source* | `read_skill_resource(name, path)` and `run_skill_script(name, script, args)` |

The key property: at startup the model sees a few hundred tokens of metadata,
**not** every skill's full instructions. Bodies and files arrive only as tasks
require them.

## Files

```
skill_agent/
├── skill_runtime.py     # the progressive-disclosure engine + the 3 skill tools
├── flight_tool.py       # the governed domain tool (typed schema; auth by closure)
├── agent.py             # assembles the LangGraph agent (Tier-1 metadata -> prompt)
├── demo.py              # --selftest (no key) and live run
├── requirements.txt
└── skills/
    ├── flight-search/
    │   ├── SKILL.md              # frontmatter + body; body references the policy
    │   └── references/
    │       └── travel-policy.md  # Tier-3 resource, loaded on demand
    └── expense-report/
        └── SKILL.md              # a 2nd skill; its body never loads for a flight query
```

## Run it

```bash
pip install -r requirements.txt

# 1) Prove the loading engine, no API key needed:
python demo.py --selftest

# 2) Live agent (drives the same tiers via the model's own tool calls):
export ANTHROPIC_API_KEY=sk-ant-...
python demo.py
```

`--selftest` walks Tier 1 → 2 → 3 by hand and prints a timeline showing
cumulative context growing **only** as each tier loads (and that
`expense-report`'s body is never touched when the task is about flights). It
also shows a path-traversal attempt being refused.

## How skills and tools compose

Two distinct layers, exactly as in the real runtime:

- **Skills** are *progressively loaded instructions*. The `flight-search`
  `SKILL.md` body is loaded on trigger and tells the model *when/how* to act —
  including reading `references/travel-policy.md` for premium cabins and calling
  the domain tool.
- **Tools** are *always-bound capabilities*. `search_flights` is a typed
  LangChain tool; its Pydantic schema is what binds to the model (via
  `create_react_agent` → `bind_tools`). The skill only *references* it by name —
  the skill defines no tool spec.

So a `SKILL.md` never contains a tool schema. The schema lives in the tool
(here, the Pydantic signature); `SKILL.md` orchestrates.

## Enterprise properties carried through

- **Typed input validation** — `search_flights` uses Pydantic `Field`
  constraints (IATA `pattern`, cabin enum, passenger bounds); bad args are
  rejected at the boundary.
- **Auth invisible to the model** — the caller/scope context is captured by a
  closure in `build_flight_tools`, so it is not a tool parameter and never
  enters the schema. (Verified: the bound schema is exactly
  `origin, destination, depart_date, passengers, cabin, return_date`.)
- **Secrets server-side** — the vendor API key is read inside the tool, never
  in the schema.
- **Least privilege** — the tool isn't returned at all if the caller lacks the
  `travel:search` scope; and it is read-only (search, not book).
- **Path jailing** — `read_skill_resource` / `run_skill_script` refuse any path
  that escapes the skill folder.
- **Scripts execute without loading** — `run_skill_script` returns only stdout;
  the source never enters context.

## Notes / where to extend

- `create_react_agent`'s system-prompt kwarg has changed names across versions
  (`prompt` today). `agent.py` detects and adapts.
- In production, run `run_skill_script` inside a real sandbox, cache Tier-2
  bodies per session, and consider gating which skills' metadata a given caller
  even sees (dynamic Tier-1 filtering by role).
- The `_vendor_* / _apply_* / _redact / _audit` functions in `flight_tool.py`
  are stubs — swap in your GDS/booking API, policy engine, and audit sink.
