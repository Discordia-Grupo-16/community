import uuid

from fastapi import Header, HTTPException


def get_current_user(x_user_id: str = Header(...)) -> uuid.UUID:
    """
    El API Gateway valida el JWT y propaga el user_id como header.
    Este servicio confía en ese header — la autenticación ocurre en el gateway.
    """
    try:
        return uuid.UUID(x_user_id)
    except ValueError:
        raise HTTPException(status_code=401, detail="Header X-User-Id inválido")
