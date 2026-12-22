import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)


@dataclass(frozen=True)
class Prompt:
    version: str
    template: str

    def render(self, *, first_name: str, now_ist: datetime | None = None) -> str:
        # Plain replace (not str.format) so braces elsewhere in the prompt are safe.
        now = f"{now_ist:%A} {now_ist:%d %B %Y}, {now_ist:%H:%M} IST" if now_ist else "unknown"
        return self.template.replace("{first_name}", first_name or "the caller").replace("{now_ist}", now)


def load_prompt(path: Path) -> Prompt:
    raw = path.read_text(encoding="utf-8")
    m = _FRONTMATTER.match(raw)
    version = "unversioned"
    if m:
        for line in m.group(1).splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "version":
                version = value.strip()
        raw = raw[m.end() :]
    return Prompt(version=version, template=raw.strip())


GREETING_INSTRUCTIONS = (
    "Greet {first_name} by first name. In two short sentences: say you are Aria, an AI assistant from "
    "Nivara Bank who can help them find the right credit card, and that the call is transcribed as text "
    "for quality, with no audio recorded. Then ask what they are looking for in a credit card."
)
WRAP_UP_WARNING = (
    "Politely tell the caller there is about one minute left on this call, and offer to arrange a callback "
    "from a human advisor if they need more time. Keep it to one sentence, then continue helping."
)
TIME_UP = "Say, in one short sentence, that the call time is up, thank the caller, and say goodbye."
