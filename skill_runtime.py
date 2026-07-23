"""
skill_runtime.py -- a faithful implementation of Anthropic "Agent Skills"
(SKILL.md) progressive disclosure, exposed as LangChain tools.

Three-tier loading (matches the Agent Skills spec):

  Tier 1  Metadata      name + description of every skill; ALWAYS in context.
  Tier 2  SKILL.md body full instructions; loaded ONLY when a skill triggers.
  Tier 3  Resources     references/assets read on demand; scripts EXECUTE
                        without their source ever entering context.

The registry is the mechanism; the three tools (`load_skill`,
`read_skill_resource`, `run_skill_script`) are what the model calls to walk
down the tiers at run time.
"""
from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import yaml
from langchain_core.tools import tool, ToolException


# ------------------------------------------------------------------ events
@dataclass
class TierEvent:
    """One observable step of progressive disclosure."""
    tier: int
    action: str
    detail: str
    approx_chars: int          # size of what entered model context (0 = none)


EventSink = Callable[["TierEvent"], None]


def _approx_tokens(chars: int) -> int:
    return max(1, chars // 4)


# ------------------------------------------------------------------- model
@dataclass
class SkillMeta:
    name: str
    description: str
    path: Path                 # the skill folder
    frontmatter: dict = field(default_factory=dict)

    def listing(self) -> str:
        return f"- {self.name}: {self.description}"


# ------------------------------------------------------------ frontmatter
def _split_frontmatter(text: str) -> tuple[dict, str]:
    """Split a SKILL.md into (frontmatter dict, markdown body)."""
    if not text.startswith("---"):
        raise ValueError("SKILL.md must begin with a YAML frontmatter block")
    lines = text.splitlines()
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise ValueError("SKILL.md frontmatter is not terminated by '---'")
    fm = yaml.safe_load("\n".join(lines[1:end])) or {}
    body = "\n".join(lines[end + 1:]).lstrip("\n")
    return fm, body


# --------------------------------------------------------------- registry
class SkillRegistry:
    """Discovers skills and serves their content tier by tier."""

    def __init__(self, root: str | Path, on_event: Optional[EventSink] = None):
        self.root = Path(root)
        self._on_event: EventSink = on_event or (lambda e: None)
        self._meta: dict[str, SkillMeta] = {}
        self._body_cache: dict[str, str] = {}

    # -- Tier 1 : discovery (only frontmatter is parsed) ------------------
    def discover(self) -> dict[str, SkillMeta]:
        self._meta.clear()
        for skill_md in sorted(self.root.glob("*/SKILL.md")):
            fm, _ = _split_frontmatter(skill_md.read_text(encoding="utf-8"))
            name = fm.get("name") or skill_md.parent.name
            desc = (fm.get("description") or "").strip()
            if not desc:
                continue  # a skill with no description can never trigger
            self._meta[name] = SkillMeta(name, desc, skill_md.parent, fm)
        block = self.metadata_block()
        self._emit(1, "discover",
                   f"{len(self._meta)} skills: {', '.join(self._meta) or 'none'}",
                   len(block))
        return self._meta

    def metadata_block(self) -> str:
        """The name+description listing that goes into the system prompt."""
        return "\n".join(m.listing() for m in self._meta.values())

    # -- Tier 2 : load the full instructions on trigger ------------------
    def load_body(self, name: str) -> str:
        meta = self._require(name)
        if name not in self._body_cache:
            _, body = _split_frontmatter(
                (meta.path / "SKILL.md").read_text(encoding="utf-8")
            )
            self._body_cache[name] = body
        body = self._body_cache[name]
        self._emit(2, "load_skill", f"{name}/SKILL.md body", len(body))
        return body

    # -- Tier 3 : resources on demand ------------------------------------
    def read_resource(self, name: str, rel_path: str) -> str:
        meta = self._require(name)
        target = self._safe(meta.path, rel_path)
        if not target.is_file():
            raise ToolException(f"'{rel_path}' not found in skill '{name}'")
        content = target.read_text(encoding="utf-8")
        self._emit(3, "read_resource", f"{name}/{rel_path}", len(content))
        return content

    def run_script(self, name: str, rel_path: str, args: list[str]) -> str:
        meta = self._require(name)
        target = self._safe(meta.path, rel_path)
        if not target.is_file():
            raise ToolException(f"script '{rel_path}' not found in skill '{name}'")
        interp = {".py": [sys.executable], ".sh": ["bash"]}.get(target.suffix)
        if interp is None:
            raise ToolException(f"unsupported script type: {target.suffix}")
        proc = subprocess.run(
            [*interp, str(target), *args],
            cwd=meta.path, capture_output=True, text=True, timeout=60,
        )
        out = (proc.stdout + proc.stderr).strip()
        # Only the OUTPUT enters context -- the script source never does.
        self._emit(3, "run_script", f"{name}/{rel_path} args={args}", len(out))
        return out

    # -- helpers ---------------------------------------------------------
    def _require(self, name: str) -> SkillMeta:
        if name not in self._meta:
            raise ToolException(
                f"unknown skill '{name}'. Available: {', '.join(self._meta) or 'none'}"
            )
        return self._meta[name]

    @staticmethod
    def _safe(base: Path, rel: str) -> Path:
        """Resolve `rel` inside `base`, refusing any path that escapes it."""
        base_r = base.resolve()
        target = (base_r / rel).resolve()
        if target != base_r and base_r not in target.parents:
            raise ToolException(f"path '{rel}' escapes the skill directory")
        return target

    def _emit(self, tier: int, action: str, detail: str, chars: int) -> None:
        self._on_event(TierEvent(tier, action, detail, chars))


# --------------------------------------------------- LangChain tool wiring
def make_skill_tools(registry: SkillRegistry):
    """The always-bound tools that let the model walk Tiers 2 & 3."""

    @tool
    def load_skill(name: str) -> str:
        """Load the full step-by-step instructions for a skill by name.
        Call this the moment a request matches a skill in the Available
        Skills list -- BEFORE attempting the task. Returns the instructions."""
        return registry.load_body(name)

    @tool
    def read_skill_resource(name: str, path: str) -> str:
        """Read a bundled reference or asset from a skill's folder, e.g.
        'references/travel-policy.md'. Only call this when the skill's loaded
        instructions direct you to that file."""
        return registry.read_resource(name, path)

    @tool
    def run_skill_script(name: str, script: str, args: Optional[list[str]] = None) -> str:
        """Execute a bundled script from a skill's folder and return its
        stdout. The script's SOURCE is not loaded into context -- only output."""
        return registry.run_script(name, script, args or [])

    return [load_skill, read_skill_resource, run_skill_script]
