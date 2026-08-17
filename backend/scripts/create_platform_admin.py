"""Operator CLI for bootstrapping platform_admins (build-spec-updates.md §3,
"Populated by CLI"). Creates the user if they don't already exist — solves
the chicken/egg problem for the very first operator, since platform_admins
starts empty.

Usage (from backend/, with .venv active):
    python -m scripts.create_platform_admin --email ops@anvoq.com --name "Ops"
"""

import argparse
import asyncio

from sqlalchemy import select

from app.auth.security import generate_otp, hash_password
from app.db.base import async_session_factory
from app.db.models import PlatformAdmin, User


async def create_platform_admin(email: str, name: str | None) -> None:
    async with async_session_factory() as db:
        result = await db.execute(select(User).where(User.email == email))
        user = result.scalar_one_or_none()

        otp = None
        if user is None:
            otp = generate_otp()
            user = User(email=email, name=name, password_hash=hash_password(otp), must_reset_password=True)
            db.add(user)
            await db.flush()

        existing = await db.execute(select(PlatformAdmin).where(PlatformAdmin.user_id == user.id))
        if existing.scalar_one_or_none() is not None:
            print(f"{email} is already a platform admin.")
            return

        db.add(PlatformAdmin(user_id=user.id))
        await db.commit()

        print(f"Platform admin created: {email}")
        if otp is not None:
            print(f"One-time password (shown once — relay out-of-band, do not email): {otp}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Grant platform_admin authority to a user, creating them if needed.")
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", default=None)
    args = parser.parse_args()

    asyncio.run(create_platform_admin(args.email, args.name))


if __name__ == "__main__":
    main()
