from enum import StrEnum


class Platform(StrEnum):
    """A place that identifies people. The first three are also `IdentityProvider` and `CreditKind` values."""

    DISCORD = "discord"
    JAVA = "java"
    BEDROCK = "bedrock"
    YOUTUBE = "youtube"
    GITHUB = "github"
    WEBSITE = "website"
