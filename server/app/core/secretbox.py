"""可逆加密：用来保存 Dify 账号密码。

**为什么要可逆**：免密跳转要求后端能拿着密码去 Dify 换登录 Cookie，
所以不能用 scrypt 那种单向哈希——哈希不可逆，换不出 Cookie。

**为什么不用 cryptography/Fernet**：这个项目刻意只依赖标准库（理由见
models/user.py 里关于 scrypt 的说明）。为了一个字段引入 cryptography
（要编译、要 wheel、换机器容易装不上）不划算。

**这里用的是什么构造**，说清楚免得被当成自造密码学：

  1. 密钥派生：HKDF-SHA256（RFC 5869），从 SECRET_KEY + 随机盐派生出
     「加密流密钥」和「认证密钥」两把独立的 key。
  2. 加密：CTR 式流加密——用 HMAC-SHA256 以 `(计数器)` 为输入生成
     密钥流，与明文逐字节异或。这就是 CTR 模式，不是自己发明的算法。
  3. 完整性：Encrypt-then-MAC。对 `盐 || 密文` 做 HMAC-SHA256，
     解密前先验签，密文被改一个字节就直接失败（不会解出乱码明文）。

**边界**：这挡的是「数据库文件被单独拷走」这一种泄露场景。
它挡不住「攻击者能同时读到 .env 里的 SECRET_KEY」——那种情况下
任何应用层加密都挡不住。生产环境该用 KMS/Secrets Manager。
"""

import base64
import hashlib
import hmac
import secrets

_PREFIX = "v1"
_SALT_LEN = 16
_TAG_LEN = 32
_INFO_ENC = b"dify-account/enc"
_INFO_MAC = b"dify-account/mac"


def _hkdf(secret: bytes, salt: bytes, info: bytes, length: int) -> bytes:
    """HKDF-SHA256（RFC 5869）：extract 出一把伪随机钥匙，再 expand 成所需长度。"""
    prk = hmac.new(salt, secret, hashlib.sha256).digest()
    out = b""
    block = b""
    counter = 1
    while len(out) < length:
        block = hmac.new(prk, block + info + bytes([counter]), hashlib.sha256).digest()
        out += block
        counter += 1
    return out[:length]


def _keystream(key: bytes, length: int) -> bytes:
    """CTR 式密钥流：每块用 HMAC(key, 计数器) 生成，块间互不相关。"""
    out = b""
    counter = 0
    while len(out) < length:
        out += hmac.new(key, counter.to_bytes(8, "big"), hashlib.sha256).digest()
        counter += 1
    return out[:length]


def _xor(a: bytes, b: bytes) -> bytes:
    return bytes(x ^ y for x, y in zip(a, b))


def encrypt(plaintext: str, secret: str) -> str:
    """加密并返回 `v1:<base64>`。空串原样返回，避免把"没设密码"当成密文。"""
    if not plaintext:
        return ""
    salt = secrets.token_bytes(_SALT_LEN)
    secret_bytes = secret.encode("utf-8")

    enc_key = _hkdf(secret_bytes, salt, _INFO_ENC, 32)
    mac_key = _hkdf(secret_bytes, salt, _INFO_MAC, 32)

    raw = plaintext.encode("utf-8")
    cipher = _xor(raw, _keystream(enc_key, len(raw)))
    tag = hmac.new(mac_key, salt + cipher, hashlib.sha256).digest()

    return f"{_PREFIX}:{base64.b64encode(salt + tag + cipher).decode()}"


def decrypt(token: str, secret: str) -> str:
    """解密 encrypt() 的产物。任何篡改都会抛 ValueError，不返回半截明文。"""
    if not token:
        return ""
    prefix, _, payload = token.partition(":")
    if prefix != _PREFIX or not payload:
        raise ValueError("密文格式不正确")

    blob = base64.b64decode(payload)
    salt, tag, cipher = blob[:_SALT_LEN], blob[_SALT_LEN : _SALT_LEN + _TAG_LEN], blob[_SALT_LEN + _TAG_LEN :]

    secret_bytes = secret.encode("utf-8")
    mac_key = _hkdf(secret_bytes, salt, _INFO_MAC, 32)

    # Encrypt-then-MAC：先验签再用
    expected = hmac.new(mac_key, salt + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("密文校验失败（SECRET_KEY 变了，或数据被改动）")

    enc_key = _hkdf(secret_bytes, salt, _INFO_ENC, 32)
    return _xor(cipher, _keystream(enc_key, len(cipher))).decode("utf-8")
