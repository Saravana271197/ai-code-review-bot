"""
Main FastAPI application.

THIS IS THE ENTRY POINT OF OUR SERVICE
---------------------------------------
When a request comes in (from GitHub, from a browser, from curl), it hits
this file. FastAPI routes the request to the correct function based on
the URL path and HTTP method.

FastAPI is built on top of Starlette (async web framework) and Pydantic
(data validation). It's the fastest-growing Python web framework because:
1. It's async by default (handles many concurrent requests efficiently)
2. It auto-generates OpenAPI docs (visit /docs when running)
3. It validates request/response data automatically via Pydantic
4. Type hints are first-class citizens, not afterthoughts

ENDPOINTS WE DEFINE:
- GET  /health  → Is the service running? (Used by Docker, K8s, load balancers)
- GET  /ready   → Is the service ready to handle requests? (Different from health!)
- POST /webhook → Receives GitHub webhook events
- GET  /docs    → Auto-generated interactive API documentation (built into FastAPI)
"""

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Request

from src.api.models import HealthResponse, ReviewStatus, WebhookPayload, WebhookResponse
from src.api.webhook_security import verify_webhook_signature
from src.config import settings
from src.logging_config import get_logger, setup_logging

logger = get_logger(__name__)

# Track when the app started (for uptime calculation)
start_time: float = 0.0


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Lifespan context manager - runs code on startup and shutdown.

    WHY THIS EXISTS:
    Some things need to happen once when the app starts (initialize connections,
    load ML models, warm up caches) and once when it shuts down (close connections,
    flush logs). The lifespan context manager is FastAPI's way to handle this.

    The 'yield' in the middle separates startup code (before yield) from
    shutdown code (after yield). The app runs between these two phases.
    """
    # --- STARTUP ---
    global start_time
    start_time = time.time()

    # Initialize structured logging
    setup_logging(settings.log_level)

    logger.info(
        "application_starting",
        app_name=settings.app_name,
        version=settings.app_version,
        debug=settings.debug,
    )

    # In later phases, we'll load ML models here:
    # model = load_model("models/defect_classifier.pkl")

    yield  # App is running and handling requests between startup and shutdown

    # --- SHUTDOWN ---
    logger.info("application_shutting_down")
    # In later phases, we'll clean up resources here:
    # Close database connections, flush metrics, etc.


# Create the FastAPI application instance
app = FastAPI(
    title="AI Code Review Bot",
    description=(
        "An AI-powered GitHub bot that automatically reviews pull requests "
        "using static analysis, ML-based defect classification, and LLM reasoning."
    ),
    version=settings.app_version,
    lifespan=lifespan,
)


# ============================================================================
# HEALTH & READINESS ENDPOINTS
# ============================================================================
# These two endpoints look similar but serve different purposes:
#
# /health (liveness probe):
#   "Is the process alive and not deadlocked?"
#   If this fails, the container should be RESTARTED.
#   It should be very simple — just return 200 OK.
#
# /ready (readiness probe):
#   "Can this instance handle requests right now?"
#   If this fails, stop sending traffic to this instance (but don't restart it).
#   It might fail because: ML model isn't loaded yet, database is temporarily
#   unreachable, or the instance is shutting down gracefully.
#
# Kubernetes uses both: liveness to restart crashed containers, readiness
# to route traffic only to healthy instances. Understanding this distinction
# is important for the CKA exam and for any production service.
# ============================================================================

@app.get("/health", response_model=HealthResponse, tags=["System"])
async def health_check():
    """
    Liveness probe. Returns 200 if the service is alive.

    Docker HEALTHCHECK and Kubernetes livenessProbe both call this endpoint
    periodically. If it stops responding, the container gets restarted.
    """
    return HealthResponse(
        status="healthy",
        version=settings.app_version,
        uptime_seconds=round(time.time() - start_time, 2),
    )


@app.get("/ready", tags=["System"])
async def readiness_check():
    """
    Readiness probe. Returns 200 if the service can handle requests.

    Currently simple, but in later phases this will check:
    - Is the ML model loaded?
    - Can we reach the database?
    - Can we reach the GitHub API?

    If any of these fail, we return 503 (Service Unavailable) so the
    load balancer stops sending us traffic until we recover.
    """
    # TODO: Add dependency checks in later phases
    checks = {
        "api": True,
        # "ml_model_loaded": model is not None,
        # "database_reachable": await check_db_connection(),
        # "github_api_reachable": await check_github_api(),
    }

    all_ready = all(checks.values())

    if not all_ready:
        # 503 tells load balancers to try another instance
        raise HTTPException(
            status_code=503,
            detail={"status": "not_ready", "checks": checks},
        )

    return {"status": "ready", "checks": checks}


# ============================================================================
# WEBHOOK ENDPOINT
# ============================================================================

@app.post("/webhook", response_model=WebhookResponse, tags=["Webhook"])
async def handle_webhook(
    request: Request,
    x_hub_signature_256: str | None = Header(default=None),
    x_github_event: str | None = Header(default=None),
    x_github_delivery: str | None = Header(default=None),
):
    """
    Receive and process GitHub webhook events.

    WHAT HAPPENS WHEN GITHUB SENDS A WEBHOOK:
    1. GitHub makes a POST request to this endpoint
    2. The request includes:
       - Body: JSON payload with event data
       - X-Hub-Signature-256: HMAC signature for verification
       - X-GitHub-Event: Event type ("pull_request", "push", "issues", etc.)
       - X-GitHub-Delivery: Unique ID for this delivery (for deduplication)

    3. We verify the signature (is this really from GitHub?)
    4. We check the event type (we only care about pull_request events)
    5. We check the action (we only care about "opened" and "synchronize")
    6. We process the PR (in later phases: analyze code, post comments)

    The Header() parameters above tell FastAPI to extract these from the
    request headers automatically. FastAPI converts header names to lowercase
    and replaces hyphens with underscores (X-Hub-Signature-256 → x_hub_signature_256).
    """

    # Step 1: Read the raw request body
    # We need the raw bytes for signature verification (not parsed JSON)
    body = await request.body()

    # Step 2: Verify webhook signature
    # Skip verification if no webhook secret is configured (development only)
    if settings.github_webhook_secret:
        if not verify_webhook_signature(body, x_hub_signature_256, settings.github_webhook_secret):
            logger.warning(
                "webhook_signature_invalid",
                delivery_id=x_github_delivery,
                github_event=x_github_event,
            )
            raise HTTPException(status_code=401, detail="Invalid webhook signature")
    else:
        logger.warning("webhook_signature_verification_skipped", reason="no secret configured")

    # Step 3: Check event type
    # We only process pull_request events. GitHub sends many event types
    # (push, issues, comments, stars, etc.) — we ignore everything else.
    if x_github_event != "pull_request":
        logger.info(
            "webhook_event_ignored",
            github_event=x_github_event,
            delivery_id=x_github_delivery,
        )
        return WebhookResponse(
            status="ignored",
            message=f"Event type '{x_github_event}' is not handled",
        )

    # Step 4: Parse the payload
    # FastAPI would normally parse this automatically, but we already read
    # the raw body for signature verification, so we parse manually.
    import json
    try:
        payload_dict = json.loads(body)
        payload = WebhookPayload(**payload_dict)
    except (json.JSONDecodeError, Exception) as e:
        logger.error("webhook_payload_parse_error", error=str(e))
        raise HTTPException(status_code=400, detail="Invalid payload")

    # Step 5: Check action
    # "opened" = new PR created
    # "synchronize" = new commits pushed to an existing PR
    # "reopened" = previously closed PR was reopened
    # We want to review code when a PR is opened or updated.
    handled_actions = {"opened", "synchronize", "reopened"}

    if payload.action not in handled_actions:
        logger.info(
            "webhook_action_ignored",
            action=payload.action,
            pr_number=payload.pull_request.number if payload.pull_request else None,
        )
        return WebhookResponse(
            status="ignored",
            message=f"Action '{payload.action}' is not handled",
        )

    # Step 6: We have a PR event we care about!
    pr = payload.pull_request
    if pr is None:
        raise HTTPException(status_code=400, detail="Missing pull_request data")

    logger.info(
        "pr_review_started",
        action=payload.action,
        pr_number=pr.number,
        pr_title=pr.title,
        repo=payload.repository.full_name,
        author=pr.user.login,
        delivery_id=x_github_delivery,
    )

    # Step 7: Process the PR
    # For now, we just acknowledge it. In later phases, this will:
    # 1. Fetch the code diff from GitHub
    # 2. Run static analysis
    # 3. Run ML classifier
    # 4. Run LLM review
    # 5. Post comments back to the PR

    # TODO: Implement actual review pipeline (Phase 1, weeks 3-4)
    review_result = {
        "status": ReviewStatus.PENDING,
        "message": f"Review initiated for PR #{pr.number}",
        "issues_found": 0,
    }

    logger.info(
        "pr_review_completed",
        pr_number=pr.number,
        status=review_result["status"],
        issues_found=review_result["issues_found"],
    )

    return WebhookResponse(
        status="accepted",
        message=f"Review initiated for PR #{pr.number} in {payload.repository.full_name}",
        pr_number=pr.number,
    )


# ============================================================================
# MANUAL REVIEW ENDPOINT (for testing without GitHub)
# ============================================================================

@app.post("/review", tags=["Review"])
async def manual_review(repo: str, pr_number: int):
    """
    Trigger a review manually (without a webhook).

    This is useful for:
    - Testing during development
    - Re-running a review on an existing PR
    - Triggering reviews from CI/CD pipelines

    Usage: POST /review?repo=owner/repo-name&pr_number=42
    """
    logger.info("manual_review_requested", repo=repo, pr_number=pr_number)

    # TODO: Implement manual review trigger
    return {
        "status": "accepted",
        "message": f"Manual review requested for {repo}#{pr_number}",
        "pr_number": pr_number,
    }