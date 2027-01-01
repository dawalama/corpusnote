"""Measure the final rendering, including headers and separators."""

from dataclasses import dataclass, field
from typing import Callable

from .models import PackSection


@dataclass
class Budget:
    tokens: int
    counter: Callable[[str], int] | None = None
    sections: list[PackSection] = field(default_factory=list)

    def count(self, text):
        return self.counter(text) if self.counter else len(text) // 4

    def render(self, sections=None):
        return "\n\n".join(
            s.text.strip() for s in (self.sections if sections is None else sections)
        )

    def cost(self, text):
        return self.counter(text) if self.counter else (len(text) + 3) // 4

    def offer(self, name, text, pages, *, reserve=0):
        """Replace or append a complete section only when the resulting pack fits."""
        proposed = [s for s in self.sections if s.name != name]
        proposed.append(PackSection(name, text, self.count(text), list(pages)))
        if self.cost(self.render(proposed)) > self.tokens - reserve:
            return False
        self.sections = proposed
        return True
