from squid.core.builds.models import Door
from squid.core.catalogue_exports import build_row


def test_export_keeps_a_creator_name_that_screens_hide_as_a_repeat() -> None:
    build = Door(id=7, door_width=3, door_height=3, display_name="3x3 door")

    assert build.catalogue_name.distinct(build.display_name) is None
    assert build_row(build)["given_name"] == "3x3 door"
