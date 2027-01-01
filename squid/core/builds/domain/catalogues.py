"""Other sites' catalogues that list some of the same builds."""

from enum import StrEnum
from typing import assert_never


class ExternalCatalogue(StrEnum):
    """A catalogue that gives each of its builds a permanent ID."""

    FMDB = "fmdb"

    @property
    def label(self) -> str:
        match self:
            case ExternalCatalogue.FMDB:
                return "Flying Machine DB"
            case _:
                assert_never(self)

    def reference(self, entry_id: str) -> str:
        """The ID as the catalogue writes it."""
        match self:
            case ExternalCatalogue.FMDB:
                return f"FM-{entry_id}"
            case _:
                assert_never(self)

    def url(self, entry_id: str) -> str:
        match self:
            case ExternalCatalogue.FMDB:
                return f"https://flying-machine-db.vercel.app/?id={entry_id}"
            case _:
                assert_never(self)
