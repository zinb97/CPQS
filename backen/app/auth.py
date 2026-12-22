"""轻量会话认证（仅依赖标准库）。

使用 HMAC-SHA256 签名的 HttpOnly Cookie 保存登录状态：
  token = base64url(json_payload).hex(hmac_sha256(secret, payload_part))

- Cookie 带 `HttpOnly`（前端 JS 读不到，防 XSS 窃取）和 `SameSite=Lax`。
- 密码比较用 sha256 摘要 + `hmac.compare_digest` 常量时间比较。
- 密钥默认启动时随机生成（重启即失效旧会话）；环境变量 `AUTH_SECRET` 可固定。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any, Optional

from app.config import Settings

SESSION_COOKIE = "cpqs_session"


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + pad).encode("ascii"))


def _sign(payload_b64: str, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).hexdigest()


def make_token(username: str, settings: Settings) -> str:
    exp = int(time.time()) + int(settings.auth_session_ttl_s)
    payload = json.dumps({"u": username, "exp": exp}, separators=(",", ":")).encode("utf-8")
    p_b64 = _b64encode(payload)
    return f"{p_b64}.{_sign(p_b64, settings.auth_secret)}"


def verify_token(token: str, settings: Settings) -> Optional[str]:
    """校验 token 签名与有效期；合法返回用户名，否则返回 None。"""
    if not token or "." not in token:
        return None
    p_b64, sig = token.rsplit(".", 1)
    expected = _sign(p_b64, settings.auth_secret)
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload: Any = json.loads(_b64decode(p_b64).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    user = payload.get("u")
    exp = payload.get("exp")
    if not user or not isinstance(exp, (int, float)):
        return None
    if time.time() >= float(exp):
        return None
    return str(user)


def _sha256_hex(text: str) -> bytes:
    return hashlib.sha256(text.encode("utf-8")).digest()


def check_credentials(username: str, password: str, settings: Settings) -> bool:
    """常量时间校验用户名与密码。"""
    user_ok = hmac.compare_digest(_sha256_hex(username or ""), _sha256_hex(settings.auth_username))
    pass_ok = hmac.compare_digest(_sha256_hex(password or ""), _sha256_hex(settings.auth_password))
    return user_ok and pass_ok


def safe_next_url(raw: Any, default: str = "/") -> str:
    """校验跳转目标只允许站内相对路径，防 open-redirect。"""
    if not isinstance(raw, str) or not raw:
        return default
    if not raw.startswith("/") or raw.startswith("//") or "://" in raw or "\\" in raw:
        return default
    return raw
