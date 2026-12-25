"""
A thank-you for a review: bonus days, once per customer.

Given when the admin PUBLISHES the review (not when it is written: a
two-word review written for the days gets nothing until a person read it),
only to someone who has paid at least once (a fresh account with a trial
cannot farm days), and taken with one conditional UPDATE so that two
clicks on "publish" cannot give it twice.
"""

from __future__ import annotations

import base64
import binascii
import io

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import case, func, update
from sqlalchemy.orm import Session

from . import core
from .config import settings as env
from .models import Review, Transaction, User, now


def reward_days(db: Session) -> int:
    return max(0, min(365, core.get_int(db, "review_reward_days", 0)))


def paid_before(db: Session, user: User) -> bool:
    return db.query(Transaction.id).filter(
        Transaction.user_id == user.id, Transaction.status == "success",
        Transaction.amount > 0, Transaction.method != "admin",
        Transaction.gateway != "test").first() is not None


def bonus_for(db: Session, user: User) -> int:
    """What this person would get for a review now (0 = nothing)."""
    days = reward_days(db)
    if not days or user.review_rewarded_at or not paid_before(db, user):
        return 0
    return days


def publish(db: Session, review: Review, *, with_photo: bool = False) -> int:
    """Commit moderation and any once-per-customer reward as one transaction."""
    from . import access, notify

    # Acquire the same lock as payments and panel sync before making writes.
    with access.user_lock(review.user_id):
        user = db.get(User, review.user_id)
        days = bonus_for(db, user) if user is not None else 0
        review.status = "published"
        review.photo_published = with_photo
        if days:
            at = now()
            expiry = case(
                (func.coalesce(User.expires_at, 0) > at, User.expires_at),
                else_=at,
            )
            # Both writes belong to the same conditional UPDATE. Even another
            # process approving a different review cannot award the days twice.
            took = db.execute(update(User).where(User.id == user.id, User.review_rewarded_at == 0)
                              .values(review_rewarded_at=at, expires_at=expiry + days * 86400)).rowcount
            if not took:
                days = 0
        # Nothing can be marked awarded/published separately from expiration.
        db.commit()
        if not days:
            return 0
        db.refresh(user)
        try:
            access.push(db, user)
        except Exception:  # noqa: BLE001 — the days are saved; the sync job pushes them
            pass
    core.audit(db, "Review reward", f"tg:{user.tg_id}", f"+{days} d for review #{review.id}")
    notify.send_safe(db, user, core.t(user.lang or env.default_lang, "review_reward", days=days))
    return days

# One small, metadata-free still image per review. Retaining a bounded JPEG
# rather than the original also bounds portable backup growth.
MAX_PHOTO_UPLOAD = 2 * 1024 * 1024
MAX_PHOTO_B64 = ((MAX_PHOTO_UPLOAD + 2) // 3) * 4
MAX_PHOTO_PIXELS = 12_000_000
MAX_PHOTO_STORED = 256 * 1024


def normalize_photo(encoded: str) -> str:
    """Return canonical JPEG base64; never persist original user bytes or EXIF."""
    if not encoded:
        return ""
    try:
        if len(encoded) > MAX_PHOTO_B64:
            raise ValueError("too large")
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > MAX_PHOTO_UPLOAD:
            raise ValueError("too large")
        with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as image:
            if (image.width * image.height > MAX_PHOTO_PIXELS or
                    getattr(image, "n_frames", 1) != 1):
                raise ValueError("unsupported image")
            im = ImageOps.exif_transpose(image).convert("RGBA")
            im.thumbnail((1200, 1200))
            clean = Image.new("RGB", im.size, "white")
            clean.paste(im, mask=im.getchannel("A"))
            # The output must fit even for unusually complex images.
            for quality in (82, 70, 55, 40):
                dest = io.BytesIO()
                clean.save(dest, format="JPEG", quality=quality, optimize=True)
                payload = dest.getvalue()
                if len(payload) <= MAX_PHOTO_STORED:
                    return base64.b64encode(payload).decode("ascii")
        raise ValueError("too large")
    except (ValueError, binascii.Error, OSError, Image.DecompressionBombError,
            UnidentifiedImageError, SyntaxError, EOFError) as exc:
        raise ValueError("invalid review photo") from exc
