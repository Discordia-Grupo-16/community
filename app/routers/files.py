import asyncio
import logging
import re
import uuid
from urllib.parse import unquote

import cloudinary.uploader
from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel

from app.dependencies import get_current_user
from app.schemas import DataResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/files", tags=["files"])

ALLOWED_ATTACHMENT_TYPES = {
    "image/jpeg",
    "image/png",
    "image/gif",
    "image/webp",
    "application/pdf",
    "text/plain",
}
MAX_ATTACHMENT_SIZE_BYTES = 25 * 1024 * 1024  # 25 MB


class AttachmentOut(BaseModel):
    url: str
    filename: str
    contentType: str


@router.post("/upload", response_model=DataResponse[AttachmentOut])
async def upload_attachment(
    file: UploadFile,
    current_user: uuid.UUID = Depends(get_current_user),
):
    if file.content_type not in ALLOWED_ATTACHMENT_TYPES:
        raise HTTPException(
            status_code=422,
            detail="Formato no soportado. Formatos válidos: jpeg, png, gif, webp, pdf, txt.",
        )

    contents = await file.read(MAX_ATTACHMENT_SIZE_BYTES + 1)
    if len(contents) > MAX_ATTACHMENT_SIZE_BYTES:
        raise HTTPException(
            status_code=422,
            detail="El archivo no puede superar los 25 MB.",
        )

    filename = unquote(file.filename or "attachment")
    resource_type = "image" if file.content_type.startswith("image/") else "raw"
    safe_filename = re.sub(r"[^\w.\-]", "_", filename)
    public_id = f"discordia/attachments/{uuid.uuid4()}/{safe_filename}"
    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(
                cloudinary.uploader.upload,
                contents,
                public_id=public_id,
                overwrite=False,
                resource_type=resource_type,
            ),
            timeout=30.0,
        )
    except TimeoutError:
        raise HTTPException(status_code=504, detail="La subida del archivo tardó demasiado.")
    except Exception:
        logger.exception("Error uploading attachment to Cloudinary (public_id=%s)", public_id)
        raise HTTPException(status_code=503, detail="Error al subir el archivo a la nube.")

    url = result["secure_url"]

    return DataResponse(
        data=AttachmentOut(
            url=url,
            filename=filename,
            contentType=file.content_type,
        )
    )
