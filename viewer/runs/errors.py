"""The error of requests about runs."""


class RunError(Exception):
    """A request about a run can't be done. The message is meant for the user."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
