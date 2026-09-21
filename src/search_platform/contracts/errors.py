from search_platform.contracts.acceptance import ErrorDetail


class AcceptanceError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        receipt_id: str | None = None,
        details: dict[str, str | int] | None = None,
    ) -> None:
        super().__init__(code)
        self.status = status
        self.error = ErrorDetail(
            code=code,
            message=message,
            retryable=retryable,
            receipt_id=receipt_id,
            retry_after_ms=1000 if retryable else None,
            details={} if details is None else details,
        )
