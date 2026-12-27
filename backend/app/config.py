"""Environment-driven settings. Every value has a safe local default."""
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_dotenv() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()


class Settings:
    def __init__(self) -> None:
        self.data_dir = Path(os.getenv("DATA_DIR", ROOT / "data"))
        self.db_path = Path(os.getenv("DB_PATH", ROOT / "var" / "twiggy.db"))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.jwt_secret = os.getenv("JWT_SECRET") or self._persisted_secret()
        self.jwt_ttl_hours = int(os.getenv("JWT_TTL_HOURS", "72"))
        self.confirmation_ttl = int(os.getenv("CONFIRMATION_TTL_SECONDS", "300"))
        self.step_seconds = float(os.getenv("ORDER_STEP_SECONDS", "30"))
        self.enforce_open_hours = os.getenv("ENFORCE_OPEN_HOURS", "false").lower() == "true"
        self.groq_api_key = os.getenv("GROQ_API_KEY", "")
        self.groq_model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
        self.groq_base_url = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
        # USD per million tokens, used only for the cost estimate.
        self.groq_price_in = float(os.getenv("GROQ_PRICE_IN_PER_M", "0.33"))
        self.groq_price_out = float(os.getenv("GROQ_PRICE_OUT_PER_M", "0.71"))
        self.cors_origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]

    def _persisted_secret(self) -> str:
        """Without JWT_SECRET, keep a random one next to the database so tokens survive restarts."""
        path = self.db_path.parent / "jwt_secret"
        if not path.exists():
            path.write_text(secrets.token_hex(32))
            path.chmod(0o600)
        return path.read_text().strip()


settings = Settings()
