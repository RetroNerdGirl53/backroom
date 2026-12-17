"""Programmable counter flows.

A flow file looks like this:

    flow cycle_count "Cycle count"
      say "The shop file will not be changed."
      ask sku "Scan or type a stock number"
      find sku
      show
      ask counted "Quantity you counted" numeric
      save count
      say "Count saved in the Backroom log."
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field


class FlowError(Exception):
    """The flow file is not usable."""


@dataclass(frozen=True)
class Step:
    op: str
    slot: str = ""
    prompt: str = ""
    numeric: bool = False
    kind: str = ""
    line: int = 0


@dataclass(frozen=True)
class Flow:
    name: str
    title: str
    steps: tuple[Step, ...]
    source: str = ""


@dataclass
class Runner:
    flow: Flow
    search_fn: object
    journal: object
    index: int = 0
    slots: dict[str, str] = field(default_factory=dict)
    item: object | None = None
    picks: list[object] = field(default_factory=list)
    waiting: str | None = None
    prompt: str = ""
    message: str = ""
    done: bool = False

    def start(self) -> None:
        self._pump(None)

    def push(self, text: str) -> None:
        self._pump(text)

    def view(self) -> dict[str, object]:
        step_slot = ""
        if self.waiting and self.index < len(self.flow.steps):
            step_slot = self.flow.steps[self.index].slot
        return {
            "name": self.flow.name,
            "title": self.flow.title,
            "step": self.index + 1,
            "steps": len(self.flow.steps),
            "prompt": self.prompt,
            "message": self.message,
            "waiting": self.waiting,
            "slot": step_slot,
            "done": self.done,
            "picks": self.picks,
            "item": self.item,
        }

    def _pump(self, text: str | None) -> None:
        if self.done:
            return
        if self.waiting == "ask":
            if text is None:
                return
            answer = text.strip()
            step = self.flow.steps[self.index]
            if not answer:
                self.message = "Enter a value."
                return
            if step.op == "find":
                self.slots[step.slot] = answer
                self.waiting = None
            else:
                if step.numeric and not _finite_number(answer):
                    self.message = "Enter a number."
                    return
                self.slots[step.slot] = answer
                self.waiting = None
                self.index += 1
        elif self.waiting == "pick":
            if text is None:
                return
            self._take_pick(text.strip())
            if self.waiting == "pick":
                return

        while self.index < len(self.flow.steps):
            step = self.flow.steps[self.index]
            if step.op == "say":
                self.message = step.prompt
                self.index += 1
                continue
            if step.op == "ask":
                self.waiting = "ask"
                self.prompt = step.prompt
                return
            if step.op == "find":
                self._find(step)
                if self.waiting or self.item is None:
                    return
                self.index += 1
                continue
            if step.op == "show":
                self.message = _summary(self.item) if self.item is not None else "Nothing is selected."
                self.index += 1
                continue
            if step.op == "save":
                slots = dict(self.slots)
                if self.item is not None:
                    slots.setdefault("sku", getattr(self.item, "sku", ""))
                self.journal.add(step.kind, str(slots.get("sku", "")), slots)
                self.message = "Saved in the Backroom log. The shop file was not changed."
                self.index += 1
                continue
            raise FlowError(f"Unknown step {step.op}")
        self.done = True
        self.waiting = None
        self.prompt = ""

    def _find(self, step: Step) -> None:
        query = self.slots.get(step.slot, "").strip()
        hits = list(self.search_fn(query))
        chosen, picks = choose(query, hits)
        self.picks = picks
        if chosen is not None:
            self.item = getattr(chosen, "item", chosen)
            self.picks = []
            self.message = _summary(self.item)
            self.waiting = None
            return
        if not picks:
            self.item = None
            self.message = f"Nothing matched {query}."
            self._rewind(step.slot)
            return
        self.item = None
        self.waiting = "pick"
        self.prompt = "Type the number next to the right item, or type a better search."
        self.message = f"{len(picks)} matches."

    def _take_pick(self, text: str) -> None:
        if not text:
            self.message = "Type a number from the list."
            return
        by_sku = {
            str(getattr(getattr(hit, "item", hit), "sku", "")).lower(): hit
            for hit in self.picks
        }
        if text.lower() in by_sku:
            self._choose_pick(by_sku[text.lower()])
            return
        if text.isdigit():
            number = int(text)
            if 1 <= number <= len(self.picks):
                self._choose_pick(self.picks[number - 1])
                return
        step = self.flow.steps[self.index]
        self.slots[step.slot] = text
        self.waiting = None
        self.picks = []

    def _choose_pick(self, chosen: object) -> None:
        self.item = getattr(chosen, "item", chosen)
        self.picks = []
        self.waiting = None
        self.message = _summary(self.item)
        self.index += 1

    def _rewind(self, slot: str) -> None:
        for cursor in range(self.index, -1, -1):
            step = self.flow.steps[cursor]
            if step.op == "ask" and step.slot == slot:
                self.index = cursor
                self.waiting = "ask"
                self.prompt = step.prompt
                return
        self.waiting = "ask"
        self.prompt = "Try a stock number or a description."


def _finite_number(text: str) -> bool:
    try:
        number = float(text)
    except ValueError:
        return False
    return math.isfinite(number)


def choose(query: str, hits: list[object]) -> tuple[object | None, list[object]]:
    if not hits:
        return None, []
    needle = query.strip().lower()
    exact = [
        hit
        for hit in hits
        if needle and str(getattr(getattr(hit, "item", hit), "sku", "")).lower() == needle
    ]
    if len(exact) == 1:
        return exact[0], []
    if len(exact) > 1:
        return None, exact[:8]
    top = hits[0]
    score = float(getattr(top, "score", 0))
    if score < 40:
        return None, []
    gap = score - float(getattr(hits[1], "score", 0)) if len(hits) > 1 else 100
    if len(hits) == 1 or (score >= 92 and gap >= 8):
        return top, []
    return None, hits[:8]


def parse_flow(text: str, source: str = "") -> Flow:
    name = ""
    title = ""
    steps: list[Step] = []
    for line_no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        head, _, rest = line.partition(" ")
        head = head.lower()
        if head == "flow":
            if name:
                raise FlowError(f"{source} line {line_no}: a file can only hold one flow")
            parts = rest.split(None, 1)
            if len(parts) < 2:
                raise FlowError(f"{source} line {line_no}: use flow id \"Title\"")
            name = parts[0].strip().lower()
            if not name.replace("_", "").isalnum() or name[0].isdigit():
                raise FlowError(f"{source} line {line_no}: flow id {name!r} is not usable")
            title, leftover = _quoted(parts[1], source, line_no)
            if leftover:
                raise FlowError(f"{source} line {line_no}: unexpected {leftover!r}")
            continue
        if not name:
            raise FlowError(f"{source} line {line_no}: the first line must be the flow header")
        steps.append(_step(head, rest, source, line_no))
    if not name or not title:
        raise FlowError(f"{source or 'flow'} is missing its header")
    if not steps:
        raise FlowError(f"{source or name} has no steps")
    return Flow(name=name, title=title, steps=tuple(steps), source=source)


def load_flow_text(path_text: str, source: str) -> Flow:
    return parse_flow(path_text, source)


def _step(head: str, rest: str, source: str, line_no: int) -> Step:
    if head == "say":
        prompt, leftover = _quoted(rest, source, line_no)
        if leftover:
            raise FlowError(f"{source} line {line_no}: unexpected {leftover!r}")
        return Step("say", prompt=prompt, line=line_no)
    if head == "show":
        if rest.strip():
            raise FlowError(f"{source} line {line_no}: show takes no arguments")
        return Step("show", line=line_no)
    if head == "find":
        slot = rest.strip()
        if not slot.isidentifier():
            raise FlowError(f"{source} line {line_no}: find needs a slot name")
        return Step("find", slot=slot, line=line_no)
    if head == "save":
        kind = rest.strip()
        if not kind.isidentifier():
            raise FlowError(f"{source} line {line_no}: save needs a name, such as save count")
        return Step("save", kind=kind, line=line_no)
    if head == "ask":
        parts = rest.split(None, 1)
        if len(parts) < 2 or not parts[0].isidentifier():
            raise FlowError(f"{source} line {line_no}: use ask slot \"Prompt\"")
        prompt, leftover = _quoted(parts[1], source, line_no)
        flags = leftover.split()
        if any(flag != "numeric" for flag in flags):
            raise FlowError(f"{source} line {line_no}: the only flag is numeric")
        return Step("ask", slot=parts[0], prompt=prompt, numeric="numeric" in flags, line=line_no)
    raise FlowError(f"{source} line {line_no}: unknown step {head!r}")


def _quoted(text: str, source: str, line_no: int) -> tuple[str, str]:
    body = text.strip()
    if not body.startswith('"'):
        raise FlowError(f"{source} line {line_no}: missing a quoted string")
    end = body.find('"', 1)
    if end < 0:
        raise FlowError(f"{source} line {line_no}: the quote is not closed")
    return body[1:end], body[end + 1 :].strip()


def _summary(item: object) -> str:
    sku = getattr(item, "sku", "")
    desc = getattr(item, "description", "")
    qty = getattr(item, "qty", None)
    price = getattr(item, "price", None)
    qty_text = "" if qty is None else f"{qty:g}"
    price_text = "" if price is None else f"{float(price):.2f}"
    return f"{sku}  {desc}  on hand {qty_text}  price {price_text}".rstrip()
