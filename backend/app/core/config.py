from typing import List, Optional, Union

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings — all values overridable via environment variables or .env."""

    APP_NAME: str = "Lumen"
    ENV: str = "development"

    DATABASE_URL: str = "sqlite:////data/lumen.db"

    REDIS_URL: str = "redis://redis:6379/0"
    QUEUE_NAME: str = "lumen_jobs"
    REDIS_RESULT_TTL_SECONDS: int = 86400

    STORAGE_TYPE: str = "s3"                # s3 | local
    STORAGE_PATH: Optional[str] = None       # local mode root (default ./storage)
    S3_BUCKET: Optional[str] = None
    S3_REGION: str = "ap-south-1"

    MAX_FILE_SIZE_MB: int = 10
    ALLOWED_EXTENSIONS: List[str] = [".pdf", ".jpg", ".jpeg", ".png"]

    # Union with str lets a plain "http://a.com,http://b.com" env value through
    # (pydantic-settings otherwise insists on JSON for list fields and crashes).
    CORS_ORIGINS: Union[List[str], str] = ["*"]
    RATE_LIMIT_PER_MINUTE: int = 10          # uploads per IP per minute
    RATE_LIMIT_POLL_PER_MINUTE: int = 120    # status/result reads per IP per minute

    # ------------------------------------------------------------------
    #  LLM configuration
    # ------------------------------------------------------------------
    LLM_PROVIDER: str = "groq"          # groq | openai | llama | ollama

    GROQ_API_KEY: Optional[str] = None
    GROQ_BASE_URL: str = "https://api.groq.com/openai/v1"

    OPENAI_API_KEY: Optional[str] = None

    LLAMA_ENDPOINT: str = "http://localhost:11434"
    LLAMA_MODEL: str = "llama3.1:8b"
    LLAMA_MAX_TOKENS: int = 4096

    # Model routing: heavy model for full analysis, light model for
    # simpler tasks (medicine lookups, summary generation, etc.)
    LLM_MODEL_HEAVY: str = "llama-3.3-70b-versatile"
    LLM_MODEL_LIGHT: str = "openai/gpt-oss-20b"

    # Token limits — Llama 3.3 70B max output = 32 768
    LLM_MAX_TOKENS_HEAVY: int = 4096
    LLM_MAX_TOKENS_LIGHT: int = 2048

    LLM_TEMPERATURE: float = 0.0
    LLM_TIMEOUT_SEC: int = 90
    LLM_RETRY_COUNT: int = 3
    LLM_RETRY_BACKOFF_SEC: int = 2

    # ------------------------------------------------------------------
    #  RAG / Embeddings (pgvector + Jina AI)
    # ------------------------------------------------------------------
    RAG_ENABLED: bool = True
    JINA_API_KEY: Optional[str] = None
    JINA_EMBEDDING_MODEL: str = "jina-embeddings-v3"
    JINA_DIMENSIONS: int = 512
    RAG_TOP_K: int = 5

    # ------------------------------------------------------------------
    #  Vision LLM tier — complex/degraded/multi-modal pages
    # ------------------------------------------------------------------
    VISION_ENABLED: bool = True
    # "openai" uses GPT-4o; "local" uses Ollama (PHI-compliant, on-premise)
    VISION_PROVIDER: str = "openai"
    VISION_MODEL: str = "gpt-4o"
    VISION_TIMEOUT_SEC: int = 60
    # Resize the long side of the image to this before sending to the API
    # (reduces token cost; 1024 gives adequate resolution for text)
    VISION_MAX_SIDE_PX: int = 1024
    LOCAL_VISION_ENDPOINT: str = "http://localhost:11434"
    LOCAL_VISION_MODEL: str = "llava:13b"

    LOG_LEVEL: str = "INFO"

    REQUIRE_API_KEY: bool = True
    API_KEY: str = ""
    # Separate admin token — must differ from API_KEY in production
    ADMIN_TOKEN: str = ""

    JOB_EXPIRY_DAYS: int = 7
    JOB_HARD_DELETE_DAYS: int = 30
    CLEANUP_INTERVAL_HOURS: int = 24

    # Watchdog: maximum minutes a job can stay in "processing" before
    # it is considered stuck (worker crash recovery).
    STUCK_JOB_TIMEOUT_MINUTES: int = 10
    # How often (in seconds) the worker polls the DB for queued jobs Redis
    # never delivered, and for stuck jobs to recover.
    QUEUED_POLL_INTERVAL_SEC: int = 30
    # Jobs one worker process runs concurrently.
    WORKER_CONCURRENCY: int = 4
    # Hard ceiling on one job's wall-clock time; the job fails with a clear
    # message instead of spinning forever.  Must stay below the stuck-job timeout.
    JOB_TIMEOUT_SEC: int = 300
    # A job that crashes the worker this many times is failed, not re-queued.
    MAX_JOB_ATTEMPTS: int = 2
    # PDFs longer than this are rejected with a friendly message (OCR cost).
    MAX_PDF_PAGES: int = 30

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors(cls, v):
        if isinstance(v, str):
            return [i.strip() for i in v.split(",")]
        return v

    @field_validator("GROQ_API_KEY", "OPENAI_API_KEY", "JINA_API_KEY", "S3_BUCKET")
    @classmethod
    def empty_as_none(cls, v):
        return v or None

    @model_validator(mode="after")
    def check_consistency(self) -> "Settings":
        if self.ENV == "production" and self.LLM_PROVIDER == "groq" and not self.GROQ_API_KEY:
            raise ValueError("GROQ_API_KEY must be set in production when LLM_PROVIDER=groq")
        if self.STORAGE_TYPE == "s3" and not self.S3_BUCKET:
            raise ValueError("S3_BUCKET must be set when STORAGE_TYPE=s3")
        if self.JOB_TIMEOUT_SEC >= self.STUCK_JOB_TIMEOUT_MINUTES * 60:
            raise ValueError("JOB_TIMEOUT_SEC must be shorter than STUCK_JOB_TIMEOUT_MINUTES")
        return self

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


settings = Settings()
