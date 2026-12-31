"""Keep the confirmed scene graph and permit only one unverified transition."""

from dataclasses import dataclass, replace

from .matcher import expand
from .model import Line, normalize
from .story_graph import Kind, StoryNode

POSITION_CONFIDENCE = 0.90


@dataclass(frozen=True)
class Context:
    scene: tuple[str, str] | None
    branches: tuple[Line, ...] = ()
    options: tuple[str, ...] = ()
    trusted: bool = True
    player: str = ""


@dataclass(frozen=True)
class StoryStatus:
    confirmed: StoryNode | None = None
    predicted: StoryNode | None = None
    next_kind: Kind | None = None
    scene: tuple[str, str] | None = None


def reliable(match, reading):
    return (
        match is not None
        and match.line is not None
        and match.score == 100
        and POSITION_CONFIDENCE <= reading.confidence <= 1
    )


class DialogueTracker:
    def __init__(self, player="", gender=""):
        self.player = player
        self.gender = gender
        self.scene = {}
        self.confirmed_node = None
        self.predicted_node = None
        self.context = None

    def invalidate(self):
        self.confirmed_node = self.predicted_node = self.context = None
        self.scene = {}

    def suspend(self):
        """Keep the scene available while requiring fresh OCR to resume prediction."""
        self.confirmed_node = self.predicted_node = None
        if self.context:
            self.context = Context(self.context.scene, trusted=False)

    def confirm(self, position, scene, scene_key=None):
        self.invalidate()
        self.scene = scene
        if position:
            self.confirmed_node = scene.get(position.path)
            if self.confirmed_node and self.confirmed_node.position != position:
                self.confirmed_node = None
        if self.confirmed_node:
            self.context = self.build_context()
        elif scene_key:
            self.context = Context(scene_key)

    def successors(self, node):
        return (self.scene[path] for path in node.successors if path in self.scene)

    def build_context(self):
        first = list(self.successors(self.confirmed_node))
        if len(first) == 1 and first[0].kind == Kind.LINEAR:
            return Context(self.confirmed_node.position.scene_key)
        seen = {self.confirmed_node.position.path}
        branches = []
        options = []
        stack = first[::-1]
        while stack:
            node = stack.pop()
            if node.position.path in seen:
                continue
            seen.add(node.position.path)
            if node.kind == Kind.LINEAR and node.line:
                branches.append(node.line)
            elif node.kind not in (Kind.END, Kind.UNKNOWN):
                for key in ("text_id_labels", "unlock_text_id_labels"):
                    zh, _ = node.details.get(key, ("", ""))
                    if zh:
                        options.append(zh)
                stack.extend(reversed(tuple(self.successors(node))))
        return Context(self.confirmed_node.position.scene_key, tuple(branches), tuple(options))

    def next_node(self):
        if self.confirmed_node and len(self.confirmed_node.successors) == 1:
            return self.scene.get(self.confirmed_node.successors[0])
        return None

    def eligible(self):
        current = self.confirmed_node
        following = self.next_node()
        if (
            self.predicted_node
            or not current
            or current.kind != Kind.LINEAR
            or not following
            or following.kind != Kind.LINEAR
            or not following.line
        ):
            return None
        current_zh = normalize(expand(current.line.zh, self.player, self.gender))
        zh = expand(following.line.zh, self.player, self.gender)
        en = expand(following.line.en, self.player, self.gender)
        if (
            not normalize(zh)
            or normalize(zh) == current_zh
            or not en.strip()
            or any(marker in zh or marker in en for marker in ("{", "<Gender"))
        ):
            return None
        return replace(following, line=replace(following.line, zh=zh, en=en))

    def status(self):
        following = self.next_node()
        return StoryStatus(
            self.confirmed_node,
            self.predicted_node,
            following.kind if following else None,
            self.context.scene if self.context else None,
        )
