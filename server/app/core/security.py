"""密码哈希与会话令牌。

两条独立的安全边界，别混在一起：
  1. 密码 —— 单向哈希（scrypt），验证时用 compare_digest 防时序侧信道。
  2. 会话令牌 —— 高熵随机串交给浏览器，库里只留 sha256。泄露库 ≠ 泄露登录态。

scrypt 参数取 (n=16384, r=8, p=1)：约 16MB 内存 / 每次约 30-60ms。
比 OWASP 下限(推荐 n=2^17)低，是因为这台服务器只有 1.9G 内存且跑着别的业务，
提太高会让登录变成 CPU/内存炸弹；对"个人自用、无公网批量撞库"的场景已足够。
若将来对外开放注册，把 N 提到 2^15 并把登录放进 asyncio.to_thread。
"""

import base64
import hashlib
import hmac
import secrets

# ---------------------------------------------------------------- 密码


SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCHEME = "scrypt"
SALT_BYTES = 16
KEY_LEN = 32


def hash_password(password: str) -> str:
    """返回自描述字符串：scrypt$n=..,r=..,p=..$salt_b64$hash_b64。"""
    salt = secrets.token_bytes(SALT_BYTES)
    key = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=KEY_LEN,
        maxmem=64 * 1024 * 1024,  # 显式给上限，否则大参数会抛 ValueError
    )
    return (
        f"{SCHEME}$n={SCRYPT_N},r={SCRYPT_R},p={SCRYPT_P}"
        f"${base64.b64encode(salt).decode()}${base64.b64encode(key).decode()}"
    )


def verify_password(password: str, stored: str) -> bool:
    """任何格式异常都返回 False，不抛异常——登录流程不该因脏数据 500。"""
    try:
        scheme, params, salt_b64, hash_b64 = stored.split("$")
        if scheme != SCHEME:
            return False
        kv = dict(item.split("=") for item in params.split(","))
        n, r, p = int(kv["n"]), int(kv["r"]), int(kv["p"])
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
            maxmem=64 * 1024 * 1024,
        )
    except (ValueError, KeyError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def needs_rehash(stored: str) -> bool:
    """参数升级后用于"登录成功时顺手升级"，用户无感。"""
    try:
        scheme, params, _, _ = stored.split("$")
    except ValueError:
        return True
    if scheme != SCHEME:
        return True
    current = f"n={SCRYPT_N},r={SCRYPT_R},p={SCRYPT_P}"
    return params != current


# ---------------------------------------------------------------- 会话令牌

# 32 字节 → 256 bit 熵，暴力猜测不可行
TOKEN_BYTES = 32


def new_session_token() -> str:
    """给浏览器的明文令牌。urlsafe 避免 Cookie 里出现需要转义的字符。"""
    return secrets.token_urlsafe(TOKEN_BYTES)


def hash_session_token(token: str) -> str:
    """库里只存这个。sha256 足够——令牌本身已是高熵随机值，不需要加盐慢哈希。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def constant_time_eq(a: str, b: str) -> bool:
    return hmac.compare_digest(a, b)