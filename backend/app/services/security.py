import hashlib
import bcrypt

MIN_ACCOUNT_PASSWORD_LENGTH = 8


def validate_account_password(password: str) -> str:
    """Validate a web account password (minimum 8 characters, non-blank)."""
    if len(password) < MIN_ACCOUNT_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_ACCOUNT_PASSWORD_LENGTH} characters long")
    if not password.strip():
        raise ValueError("Password cannot be whitespace only")
    return password


def _password_digest(secret: str) -> bytes:
    """Pre-hash with SHA-256 so arbitrary secret lengths work safely with bcrypt."""
    return hashlib.sha256(secret.encode("utf-8")).hexdigest().encode("ascii")


def hash_account_password(password: str) -> str:
    validated = validate_account_password(password)
    return bcrypt.hashpw(_password_digest(validated), bcrypt.gensalt()).decode("utf-8")


def verify_account_password(password: str, password_hash: str) -> bool:
    if not password:
        return False
    return bcrypt.checkpw(_password_digest(password), password_hash.encode("utf-8"))

