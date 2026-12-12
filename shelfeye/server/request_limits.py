"""Enforce upload limits while reading the request."""
from fastapi import HTTPException, Request


async def read_limited_body(request: Request, maximum: int) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > maximum:
            raise HTTPException(status_code=413, detail="Upload too large")
        body.extend(chunk)
    return bytes(body)
