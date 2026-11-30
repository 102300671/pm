"""
安全工具 —— 口令散列与随机令牌（仅使用 Python 标准库）

设计要点：
- 口令不以明文落库，使用 PBKDF2-HMAC-SHA256 + 每人独立随机盐；
- 校验使用 hmac.compare_digest，避免计时侧信道；
- 会话令牌用 secrets 生成，不可预测。
"""
import hashlib
import hmac
import os
import secrets

# PBKDF2 迭代次数：兼顾课程机性能与离线爆破成本
_ITERATIONS = 120_000
_SALT_BYTES = 16


def make_salt(nbytes=_SALT_BYTES):
    """生成随机盐（十六进制）"""
    return os.urandom(nbytes).hex()


def hash_password(password, salt_hex=None):
    """
    :return: (password_hash_hex, salt_hex)
    """
    salt_hex = salt_hex or make_salt()
    digest = hashlib.pbkdf2_hmac(
        'sha256', (password or '').encode('utf-8'),
        bytes.fromhex(salt_hex), _ITERATIONS)
    return digest.hex(), salt_hex


def verify_password(password, password_hash, salt_hex):
    """恒定时间比较口令散列"""
    try:
        digest, _ = hash_password(password, salt_hex)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, password_hash or '')


def new_token(nbytes=32):
    """生成会话令牌"""
    return secrets.token_urlsafe(nbytes)