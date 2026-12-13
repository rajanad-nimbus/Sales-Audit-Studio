"""Every prompt the agents use, as an editable template with named placeholders.

The default wording lives in YAML files beside this module, one prompt per file, not in code.
Nothing a prompt says about the business is written into the prompt text: the organization, the audit domain, the
audience, every length limit and every case value arrive as placeholders. The defaults below are only the starting
wording. An IT Admin can propose prompt changes for second-person approval (validated, audited), and the style values are
settings of their own. `agent_settings.load` hands the current values to `configure`, so code that renders a prompt
needs no extra parameters.
"""

import string
from dataclasses import dataclass
from pathlib import Path

import yaml

# Style values every prompt may use. Defaults live in agent_settings; this is the list of names and their kinds.
STYLE_FIELDS = (
    "organization_name",
    "audit_domain",
    "reviewer_audience",
    "rationale_word_limit",
    "summary_max_sentences",
    "answer_word_limit",
    "narration_sentences",
)
PROMPT_DIR = Path(__file__).parent  # the YAML files that hold the default wording
MAX_PROMPT_CHARS = 8000
CHARS_PER_WORD = 350 / 45  # the schema bound that goes with a word limit
SPECIALIST_PREFIX = "specialist."


@dataclass(frozen=True)
class Prompt:
    label: str
    description: str
    default: str
    fields: tuple[str, ...] = ()  # placeholders supplied by the caller, besides the style values
    required: tuple[str, ...] = ()  # placeholders that must stay, or the prompt loses its input


def _load_all() -> dict[str, Prompt]:
    """One prompt per file: the file name (without .yaml) is the prompt's name."""
    out = {}
    for path in sorted(PROMPT_DIR.glob("*.yaml")):
        item = yaml.safe_load(path.read_text(encoding="utf-8"))
        out[path.stem] = Prompt(
            label=item["label"],
            description=item["description"],
            default=item["template"].rstrip("\n"),
            fields=tuple(item.get("fields") or ()),
            required=tuple(item.get("required") or ()),
        )
    return out


PROMPTS: dict[str, Prompt] = _load_all()


def specialist_default(key: str) -> str:
    """The built-in instructions for a specialist, from its own YAML file."""
    return PROMPTS[f"{SPECIALIST_PREFIX}{key}"].default


_state: dict = {"style": {}, "active": {}, "versions": {}, "history_turns": None}


def known(name: str) -> bool:
    return name in PROMPTS


def _fields(text: str) -> list[str]:
    try:
        return [f for _, f, _, _ in string.Formatter().parse(text) if f]
    except ValueError as exc:  # unbalanced braces
        raise ValueError(f"unbalanced braces ({exc})") from exc


def validate_text(name: str, text: object) -> str:
    """Check one prompt's text. Raises ValueError with a reason a person can act on."""
    if not known(name):
        raise ValueError(f"{name} is not an editable prompt")
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"{name} cannot be empty")
    if len(text) > MAX_PROMPT_CHARS:
        raise ValueError(f"{name} is longer than {MAX_PROMPT_CHARS} characters")
    spec = PROMPTS[name]
    allowed = set(STYLE_FIELDS) | set(spec.fields)
    used = _fields(text)
    unknown = sorted({f for f in used if f not in allowed})
    if unknown:
        raise ValueError(f"{name} uses unknown placeholders: {', '.join(unknown)}")
    missing = [f for f in spec.required if f not in used]
    if missing:
        raise ValueError(f"{name} must keep: {', '.join('{' + f + '}' for f in missing)}")
    return text


def group_of(name: str) -> str:
    """The agent a prompt belongs to, for the prompts screen."""
    if name.startswith(SPECIALIST_PREFIX) or name == "specialist_assignment":
        return "Specialists"
    if name.startswith("assistant") or name.startswith("narration"):
        return "Assistant and narration"
    return "Investigation"


def set_active(texts: dict[str, str], versions: dict[str, int] | None = None) -> None:
    """The text (and version number) of each prompt that is active in the database. Called by prompt_store.refresh."""
    _state["active"] = dict(texts)
    _state["versions"] = dict(versions or {})


def active_versions() -> dict[str, int]:
    """Which saved version of each prompt is in force. Recorded with every agent run so a finding can be traced to its wording."""
    return dict(_state["versions"])


def configure(settings: dict) -> None:
    """Take the current settings. Called whenever settings are loaded, so every prompt follows them."""
    _state["style"] = {k: settings[k] for k in STYLE_FIELDS if k in settings}
    _state["history_turns"] = settings.get("chat_history_turns")


def style() -> dict:
    """Current style values; before any settings are loaded, the settings defaults."""
    if not _state["style"]:
        from apps.agents import agent_settings

        d = agent_settings.defaults()
        return {k: d[k] for k in STYLE_FIELDS}
    return dict(_state["style"])


def conclude_spec() -> dict:
    """The submit_findings tool, with its length guidance taken from the settings."""
    st = style()
    words = st["rationale_word_limit"]
    return {
        "name": "submit_findings",
        "description": "Submit the final investigation. Call exactly once when done.",
        "input_schema": {
            "type": "object",
            "required": ["hypotheses", "summary"],
            "properties": {
                "summary": {
                    "type": "string",
                    "description": f"At most {st['summary_max_sentences']} sentences for a {st['reviewer_audience']}",
                },
                "hypotheses": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["cause", "verdict", "cited_ids", "reasoning"],
                        "properties": {
                            "cause": {
                                "type": "string",
                                "description": "One of the ontology candidate causes, or 'Other'",
                            },
                            "verdict": {"enum": ["supported", "contradicted", "inconclusive"]},
                            "cited_ids": {"type": "array", "items": {"type": "string"}},
                            "reasoning": {
                                "type": "string",
                                "maxLength": round(words * CHARS_PER_WORD),
                                "description": f"Decisive evidence and material limitation ({words} words max)",
                            },
                        },
                    },
                },
                "contradictions": {"type": "array", "items": {"type": "string"}},
                "missing_evidence": {"type": "array", "items": {"type": "string"}},
            },
        },
    }


def history_turns(default: int) -> int:
    return int(_state["history_turns"] or default)


def render(name: str, **values) -> str:
    """The prompt as currently configured, with style values and the caller's values filled in."""
    spec = PROMPTS[name]
    template = _state["active"].get(name) or spec.default
    return template.format(**{**style(), **values})


class _KeepUnknown(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def preview(text: str) -> str:
    """Text as the agent would read it with the current settings. Values filled per run stay as {name}."""
    return string.Formatter().vformat(text, (), _KeepUnknown(style()))


def render_specialist(key: str, default: str = "") -> str:
    """A specialist's instructions: the active version, else the file's text."""
    return render(f"{SPECIALIST_PREFIX}{key}")


def render_persona(persona: str) -> str:
    """The assistant's emphasis for a user role; empty when the role has no lens."""
    name = f"assistant_persona.{persona}"
    return f"\n{render(name)}\n" if name in PROMPTS else ""


def catalog() -> list[dict]:
    """What the settings screen shows: each prompt, its default, and which placeholders it may use."""
    return [
        {
            "name": name,
            "label": spec.label,
            "description": spec.description,
            "default": spec.default,
            "placeholders": sorted(set(STYLE_FIELDS) | set(spec.fields)),
            "required": list(spec.required),
        }
        for name, spec in PROMPTS.items()
    ]
