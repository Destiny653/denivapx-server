class DenivapxError(Exception):
    """Base application error."""


class QuotaExceeded(DenivapxError):
    pass
