from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class ReviewStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    CHANGES_REQUESTED = "changes_requested"
    ERROR = "error"


class IssueSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class GitHubUser(BaseModel):
    login: str
    id: int
    avatar_url: str = ""


class GitHubRepository(BaseModel):
    id: int
    name: str
    full_name: str
    private: bool
    default_branch: str = "main"


class GitHubPullRequest(BaseModel):
    number: int = Field(description="PR number, like #42")
    title: str = Field(description="PR title")
    body: str | None = Field(default=None, description="PR description")
    state: str = Field(description="'open', 'closed', or 'merged'")
    user: GitHubUser = Field(description="The person who opened the PR")
    html_url: str = Field(default="", description="Web URL for the PR")
    diff_url: str = Field(default="", description="URL to fetch the raw diff")
    comments_url: str = Field(default="", description="URL to post review comments")
    head: dict = Field(default_factory=dict, description="Branch being merged FROM")
    base: dict = Field(default_factory=dict, description="Branch being merged INTO")
    created_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = ConfigDict(extra="ignore")


class WebhookPayload(BaseModel):
    action: str = Field(description="What happened: 'opened', 'synchronize', 'closed', etc.")
    pull_request: GitHubPullRequest | None = None
    repository: GitHubRepository
    sender: GitHubUser

    model_config = ConfigDict(extra="ignore")


class CodeIssue(BaseModel):
    file_path: str = Field(description="Which file has the issue")
    line_number: int = Field(description="Which line")
    severity: IssueSeverity = Field(description="How serious")
    category: str = Field(description="Type: 'style', 'bug', 'security', 'performance'")
    message: str = Field(description="Human-readable description")
    suggestion: str | None = Field(default=None, description="Suggested fix")
    analyzer: str = Field(description="Which analyzer: 'static', 'ml', 'llm'")
    confidence: float = Field(
        default=1.0,
        ge=0.0,
        le=1.0,
        description="Confidence score 0.0 to 1.0"
    )


class ReviewResult(BaseModel):
    pr_number: int
    repo_full_name: str
    status: ReviewStatus
    issues: list[CodeIssue] = Field(default_factory=list)
    summary: str = Field(default="")
    processing_time_ms: float = Field(default=0.0)
    analyzers_used: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=datetime.utcnow)


class HealthResponse(BaseModel):
    status: str = "healthy"
    version: str
    uptime_seconds: float


class WebhookResponse(BaseModel):
    status: str
    message: str
    pr_number: int | None = None