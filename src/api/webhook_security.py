import hashlib
import hmac

from src.logging_config import get_logger

logger = get_logger(__name__)


def verify_webhook_signature(
    payload_body: bytes,
    signature_header: str | None,
    webhook_secret: str,
) -> bool:
    if not signature_header:
        logger.warning("webhook_signature_missing", detail="No signature header present")
        return False

    if not signature_header.startswith("sha256="):
        logger.warning("webhook_signature_invalid_format", header=signature_header)
        return False

    expected_signature = hmac.new(
        key=webhook_secret.encode("utf-8"),
        msg=payload_body,
        digestmod=hashlib.sha256,
    ).hexdigest()

    is_valid = hmac.compare_digest(
        f"sha256={expected_signature}",
        signature_header,
    )

    if not is_valid:
        logger.warning("webhook_signature_mismatch")
    else:
        logger.debug("webhook_signature_verified")

    return is_valid