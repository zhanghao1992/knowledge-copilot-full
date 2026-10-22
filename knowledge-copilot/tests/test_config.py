"""配置 fail-fast 校验：生产环境忘配安全项时必须启动失败，而不是静默用弱默认值。"""

import pytest

from app.core.config import Settings


def test_prod_rejects_default_secret_key() -> None:
    with pytest.raises(ValueError, match="APP_SECRET_KEY"):
        Settings(
            environment="prod",
            secret_key="dev-only-change-me",
            database_url="sqlite+aiosqlite:///./x.db",
            cors_origins=["https://example.com"],
        )


def test_prod_rejects_localhost_cors() -> None:
    with pytest.raises(ValueError, match="CORS"):
        Settings(
            environment="prod",
            secret_key="a-real-strong-secret-key-xyz",
            database_url="sqlite+aiosqlite:///./x.db",
            cors_origins=["http://localhost:5173"],
        )


def test_prod_starts_with_safe_values() -> None:
    s = Settings(
        environment="prod",
        secret_key="a-real-strong-secret-key-xyz",
        database_url="sqlite+aiosqlite:///./x.db",
        cors_origins=["https://app.example.com"],
    )
    assert s.environment == "prod"


def test_dev_does_not_require_secure_values() -> None:
    # 开发环境：弱默认密钥 + localhost CORS 也允许启动，不影响本地体验
    s = Settings(
        environment="dev",
        secret_key="dev-only-change-me",
        cors_origins=["http://localhost:5173"],
    )
    assert s.secret_key == "dev-only-change-me"
