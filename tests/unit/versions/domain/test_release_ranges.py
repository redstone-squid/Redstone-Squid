from squid.core.versions.domain import MinecraftVersion, ReleaseCatalogue

JAVA = [MinecraftVersion("Java", 1, minor, patch) for minor, patch in ((19, 0), (19, 1), (20, 0), (20, 1), (21, 0))]
BEDROCK = [MinecraftVersion("Bedrock", 1, 21, 0), MinecraftVersion("Bedrock", 1, 21, 50)]
CATALOGUE = ReleaseCatalogue([*BEDROCK, *JAVA])


def test_ranges_split_at_gaps_editions_and_unknown_releases() -> None:
    ranges = CATALOGUE.ranges(
        ["Bedrock 1.21.0", "Java 1.20.0", "Java 1.19.0", "Java 1.21.0", "Java 1.20.1", "Java 9.9.9", "Java 1.19.0"]
    )

    assert [str(item) for item in ranges] == ["Java 1.19.0", "Java 1.20.0+", "Bedrock 1.21.0"]


def test_a_span_short_of_the_newest_release_is_closed() -> None:
    (closed,) = CATALOGUE.ranges(["Java 1.19.1", "Java 1.20.0", "Java 1.20.1"])

    assert not closed.through_newest
    assert str(closed) == "Java 1.19.1 \u2013 1.20.1"


def test_last_release_of_one_edition_does_not_join_the_first_of_the_next() -> None:
    # Positions run on across editions, so adjacency alone would merge these.
    assert len(CATALOGUE.ranges(["Java 1.21.0", "Bedrock 1.21.0"])) == 2


def test_an_empty_catalogue_has_no_ranges() -> None:
    assert ReleaseCatalogue().ranges(["Java 1.21.0"]) == ()
