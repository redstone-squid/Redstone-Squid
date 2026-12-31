"""Index open evidence without loading complete builds or their galleries."""

import re
from collections import defaultdict
from enum import StrEnum

from pydantic import BaseModel


class ReviewTopic(StrEnum):
    ATTACHMENTS = "attachments"
    SIZE = "size"
    TIMINGS = "timings"
    VARIANTS = "variants"
    TYPE = "type"
    RESTRICTIONS = "restrictions"
    CREDITS = "credits"
    OTHER = "other"

    @classmethod
    def for_note(cls, note: str) -> ReviewTopic:
        """Suggest a queue only. A keyword never decides what a source means."""
        for topic, pattern in _TOPICS:
            if pattern.search(note):
                return topic
        return cls.OTHER


_TOPICS = [
    (topic, re.compile(pattern, re.I))
    for topic, pattern in (
        (ReviewTopic.CREDITS, r"credit|attribut|creator|contribut|helped|builder|mention"),
        (ReviewTopic.TIMINGS, r"timing|duration|ticks?|closing|delay|seconds?|speed|\d(?:\.\d+)?\s*(?:s|gt)\b"),
        (
            ReviewTopic.VARIANTS,
            r"separate|variants?|versions? of|multiple|which build|three builds|two builds|pictured design",
        ),
        (ReviewTopic.RESTRICTIONS, r"directional|locational|restriction|entit|sticky|observer|mobless|sync|expandab"),
        (ReviewTopic.SIZE, r"dimension|width|wide|height|depth|volume|blocks?|\d[bB]\b|size|layer|contained|enclosing"),
        (ReviewTopic.TYPE, r"orientation|type|trapdoor|skydoor|funnel|zombi|gilded|flush|pattern"),
    )
]


class CleanupQuestion(BaseModel):
    """What the description cleanup asked staff to decide, and the text of the description it is about."""

    question: str
    excerpt: str | None = None

    @classmethod
    def from_note(cls, note: str) -> CleanupQuestion:
        """Read a note `scripts/queue_build_description_reviews.py` filed, without the facts it repeats."""
        _, asked, rest = note.partition("\nDecision needed: ")
        if not asked:
            return cls(question=note)
        question, _, excerpt = rest.partition("\n\n")
        return cls(question=question, excerpt=excerpt or None)


class QueueBuild(BaseModel):
    id: int
    revision: int
    date: str
    creators: list[str]
    sources: list[str]
    attachments: list[str]
    notes: list[str]
    questions: list[CleanupQuestion]
    conflict: bool


class ReviewGroup(BaseModel):
    topic: ReviewTopic
    builds: list[int]
    count: int
    notes: list[int] = []


class ReviewIndex(BaseModel):
    builds: list[QueueBuild]
    groups: list[ReviewGroup]

    @classmethod
    def from_builds(cls, builds: list[QueueBuild]) -> ReviewIndex:
        """Connect candidates through shared archive IDs, including partial overlaps."""
        groups: list[ReviewGroup] = []
        by_file: dict[str, set[int]] = defaultdict(set)
        pending = {}
        for build in builds:
            if build.attachments:
                pending[build.id] = build.attachments
                for file in build.attachments:
                    by_file[file].add(build.id)
            topics: dict[ReviewTopic, list[int]] = defaultdict(list)
            if build.conflict:
                topics[ReviewTopic.SIZE] = []
            for index, note in enumerate(build.notes):
                topics[ReviewTopic.for_note(note)].append(index)
            for topic, indices in topics.items():
                groups.append(
                    ReviewGroup(
                        topic=topic,
                        builds=[build.id],
                        count=len(indices) + int(build.conflict and topic == ReviewTopic.SIZE),
                        notes=indices,
                    )
                )
        while pending:
            todo = {next(iter(pending))}
            files: set[str] = set()
            members = []
            while todo:
                key = todo.pop()
                if key not in pending:
                    continue
                members.append(key)
                for file in pending.pop(key):
                    if file not in files:
                        files.add(file)
                        todo.update(by_file[file])
            groups.append(ReviewGroup(topic=ReviewTopic.ATTACHMENTS, builds=sorted(members), count=len(files)))
        return cls(builds=builds, groups=groups)
