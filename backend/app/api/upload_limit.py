from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from app.config import settings


class UploadLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (
            scope["type"] != "http"
            or scope["method"] != "POST"
            or scope["path"] != "/api/upload"
        ):
            await self.app(scope, receive, send)
            return

        # Allow extra space for multipart headers and form fields.
        limit = settings.max_upload_size + 1024 * 1024
        headers = dict(scope.get("headers", []))
        content_length = headers.get(b"content-length")

        if content_length is not None:
            try:
                length = int(content_length)
            except ValueError:
                response = JSONResponse(
                    {"detail": "Invalid Content-Length"},
                    status_code=400,
                )
                await response(scope, receive, send)
                return

            if length > limit:
                response = JSONResponse(
                    {"detail": "Request exceeds upload size limit"},
                    status_code=413,
                )
                await response(scope, receive, send)
                return

        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()

            if message["type"] == "http.request":
                received += len(message.get("body", b""))

                if received > limit:
                    raise HTTPException(
                        status_code=413,
                        detail="Request exceeds upload size limit",
                    )

            return message

        await self.app(scope, limited_receive, send)
