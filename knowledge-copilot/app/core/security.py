"""认证安全原语：密码哈希 + JWT（第 4 周）。

密码：只存 argon2id 慢哈希 + 自动加盐，单向不可逆；登录时用同算法比对哈希。
JWT：header.payload.signature，payload 仅 base64 编码（谁都能看，不是加密），
所以只放非敏感标识（user id、过期时间）；签名保证没被篡改，不保证保密。
"""

import datetime

import jwt
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

from app.core.config import settings
from app.core.errors import AppError

pwd_hash = PasswordHash((Argon2Hasher(),))

ALGORITHM = "HS256"


def hash_password(plain: str) -> str:
    """注册时调用：明文 -> argon2 哈希（内含随机盐）。"""
    return pwd_hash.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    """登录时调用：用同样算法算一遍再比对，而不是解密。"""
    return pwd_hash.verify(plain, hashed)


def create_access_token(user_id: int) -> str:
    """登录成功后签发 access token，payload 里 sub=用户id、exp=过期时刻。"""
    expire = datetime.datetime.now(datetime.UTC) + datetime.timedelta(
        minutes=settings.access_token_expire_minutes
    )
    payload = {"sub": str(user_id), "exp": expire}
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def decode_token(token: str) -> int:
    """校验签名与过期时间，返回 user_id；任何失败一律 401。"""
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise AppError("token_expired", "登录已过期", 401) from None
    except jwt.PyJWTError:
        raise AppError("invalid_token", "无效凭证", 401) from None

    sub = payload.get("sub")
    try:
        return int(sub)
    except (TypeError, ValueError):
        raise AppError("invalid_token", "无效凭证", 401) from None
