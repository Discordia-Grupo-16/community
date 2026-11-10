from fastapi import APIRouter, HTTPException, status

from app.schemas import DataResponse, OwnershipTransferCreate, OwnershipTransferOut

router = APIRouter(prefix="/servers/{server_id}/ownership-transfer", tags=["ownership"])
me_router = APIRouter(prefix="/users/me/ownership-transfers", tags=["ownership"])

_NOT_IMPLEMENTED = HTTPException(
    status_code=status.HTTP_501_NOT_IMPLEMENTED, detail="Sin implementar"
)


@router.get("")
def get_ownership_transfer() -> DataResponse[OwnershipTransferOut]:
    raise _NOT_IMPLEMENTED


@router.post("", status_code=status.HTTP_201_CREATED)
def propose_ownership_transfer(
    payload: OwnershipTransferCreate,
) -> DataResponse[OwnershipTransferOut]:
    raise _NOT_IMPLEMENTED


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def cancel_ownership_transfer() -> None:
    raise _NOT_IMPLEMENTED


@router.post("/acceptance", status_code=status.HTTP_204_NO_CONTENT)
def accept_ownership_transfer() -> None:
    raise _NOT_IMPLEMENTED


@router.post("/rejection", status_code=status.HTTP_204_NO_CONTENT)
def reject_ownership_transfer() -> None:
    raise _NOT_IMPLEMENTED


@me_router.get("")
def list_my_ownership_transfers() -> DataResponse[list[OwnershipTransferOut]]:
    raise _NOT_IMPLEMENTED
