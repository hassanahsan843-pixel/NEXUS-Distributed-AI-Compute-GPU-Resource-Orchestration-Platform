"""One-time command: python -m nexus.main_admin <email> [--reset]

Gives an account without a password a temporary one and prints it once. Creates a Super Admin if nobody has
this address. With --reset also for an account that has a password, for example a forgotten one.
"""

import asyncio
import sys

from nexus.identity.service import temporary_password
from nexus.platform.config import load_settings
from nexus.platform.database import create_engine
from nexus.platform.uow import UnitOfWork


async def run(email: str, *, reset: bool) -> str:
    engine = create_engine(load_settings("api"), system=True)
    try:
        password = await temporary_password(UnitOfWork(engine), email, reset=reset)
    finally:
        await engine.dispose()
    if password is None:
        return f"{email} has a password already"
    hint = "It is shown only once and must be changed at the first login."
    return f"Login: {email}\nTemporary password: {password}\n{hint}"


if __name__ == "__main__":
    match sys.argv[1:]:
        case [email] if "@" in email:
            print(asyncio.run(run(email.lower(), reset=False)))
        case [email, "--reset"] if "@" in email:
            print(asyncio.run(run(email.lower(), reset=True)))
        case _:
            raise SystemExit(__doc__)
