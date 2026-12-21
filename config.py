"""Configuration for Earbook.

Everything has a sensible default, so a fresh install only needs the library
folders mounted. Values come from environment variables (or a .env file).
"""

import os
import logging
from typing import Optional
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Config:
    """Runtime configuration."""

    # Login password (stage 2 replaces this with accounts set up in the browser)
    password: str = ""

    # Paths inside the container
    audiobook_path: str = "/media/audiobooks"
    ebook_path: str = "/media/ebooks"
    data_path: str = "/app/data"
    static_path: str = "/app/static"

    # Public address used for feed links, e.g. https://books.example.com
    # Leave empty to use whatever address the request came in on.
    public_url: str = ""

    # Feed
    feed_title: str = "Earbook"
    feed_description: str = "My audiobook library"

    # Server
    host: str = "0.0.0.0"
    port: int = 5566
    log_level: str = "INFO"

    # Email for Send to Kindle (optional)
    smtp_server: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    from_email: str = ""
    from_name: str = "Earbook"
    smtp_use_tls: bool = True
    smtp_timeout: int = 30

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            password=os.getenv("EARBOOK_PASSWORD") or os.getenv("RSS_PASSWORD", ""),
            audiobook_path=os.getenv("AUDIOBOOK_PATH", "/media/audiobooks"),
            ebook_path=os.getenv("EBOOK_PATH", "/media/ebooks"),
            data_path=os.getenv("DATA_PATH", "/app/data"),
            static_path=os.getenv("STATIC_PATH", "/app/static"),
            public_url=os.getenv("PUBLIC_URL", "").strip().rstrip("/"),
            feed_title=os.getenv("FEED_TITLE", "Earbook"),
            feed_description=os.getenv("FEED_DESCRIPTION", "My audiobook library"),
            host=os.getenv("HOST", "0.0.0.0"),
            port=int(os.getenv("PORT", "5566")),
            log_level=os.getenv("LOG_LEVEL", "INFO"),
            smtp_server=os.getenv("SMTP_SERVER", ""),
            smtp_port=int(os.getenv("SMTP_PORT", "587")),
            smtp_username=os.getenv("SMTP_USERNAME", ""),
            smtp_password=os.getenv("SMTP_PASSWORD", ""),
            from_email=os.getenv("FROM_EMAIL", "") or os.getenv("SMTP_USERNAME", ""),
            from_name=os.getenv("FROM_NAME", "Earbook"),
            smtp_use_tls=_bool("SMTP_USE_TLS", True),
            smtp_timeout=int(os.getenv("SMTP_TIMEOUT", "30")),
        )

    @property
    def email_configured(self) -> bool:
        return bool(self.smtp_server and self.smtp_username and self.smtp_password and self.from_email)

    def validate(self) -> None:
        errors = []
        if not self.password:
            errors.append("EARBOOK_PASSWORD is required")
        if self.public_url and not self.public_url.startswith(("http://", "https://")):
            errors.append("PUBLIC_URL must start with http:// or https://")
        if not (1 <= self.port <= 65535):
            errors.append(f"PORT must be between 1 and 65535, got {self.port}")
        if self.log_level.upper() not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            errors.append(f"LOG_LEVEL is not valid: {self.log_level}")
        for name, path in (("data", self.data_path), ("static", self.static_path)):
            try:
                os.makedirs(path, exist_ok=True)
            except OSError as e:
                errors.append(f"Cannot create {name} folder '{path}': {e}")
        if errors:
            raise ValueError("Configuration problem:\n" + "\n".join(f"  - {e}" for e in errors))

    def setup_logging(self) -> None:
        logging.basicConfig(
            level=getattr(logging, self.log_level.upper()),
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )
        log = logging.getLogger(__name__)
        log.info("Audiobooks: %s | Ebooks: %s | Port: %s", self.audiobook_path, self.ebook_path, self.port)
        log.info("Public address: %s", self.public_url or "(automatic)")
        log.info("Send to Kindle: %s", "on" if self.email_configured else "off (no email set up)")


config: Optional[Config] = None


def get_config() -> Config:
    global config
    if config is None:
        config = Config.from_env()
        config.validate()
        config.setup_logging()
    return config
