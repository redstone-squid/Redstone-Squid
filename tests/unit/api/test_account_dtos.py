"""Native DTOs preserve public JSON while withholding ownership metadata."""

from uuid import UUID

from litestar import Litestar, get
from litestar.testing import TestClient

from squid.api.v1.accounts import AccountMergeDTO, MergePreviewDTO
from squid.core.accounts.domain import AccountMerge, MergePreview

CREATOR_ID = UUID("22222222-2222-4222-8222-222222222222")
REDIRECT_ID = UUID("33333333-3333-4333-8333-333333333333")


def test_merge_dtos_rename_public_ids_without_exposing_internal_account_ids() -> None:
    @get("/preview", return_dto=MergePreviewDTO)
    async def preview() -> MergePreview:
        return MergePreview(REDIRECT_ID, ("Builder",), 2, 4)

    @get("/complete", return_dto=AccountMergeDTO)
    async def complete() -> AccountMerge:
        return AccountMerge(42, 51, CREATOR_ID, REDIRECT_ID)

    app = Litestar([preview, complete], openapi_config=None)
    with TestClient(app) as client:
        assert client.get("/preview").json() == {
            "absorbed_account_id": str(REDIRECT_ID),
            "alias_names": ["Builder"],
            "identity_count": 2,
            "build_count": 4,
        }
        assert client.get("/complete").json() == {
            "surviving_account_id": str(CREATOR_ID),
            "redirected_account_id": str(REDIRECT_ID),
        }
