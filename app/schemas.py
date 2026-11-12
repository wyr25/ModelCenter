from fastapi.responses import JSONResponse


class OpenAIError(Exception):
    def __init__(
        self,
        message: str,
        code: str,
        status_code: int = 400,
        type_: str = "invalid_request_error",
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.type = type_
        self.headers = headers or {}


def openai_error_response(exc: OpenAIError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        headers=exc.headers,
        content={
            "error": {
                "message": exc.message,
                "type": exc.type,
                "code": exc.code,
            }
        },
    )
