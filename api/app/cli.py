"""Admin commands, until self-serve signup (Phase 5).

    python -m app.cli create-org --name "Acme Logistics" --slug acme \\
        --admin-name "Asha" --admin-email asha@acme.in
    python -m app.cli create-user --org acme --role dispatcher --name "Dev" --email dev@acme.in
    python -m app.cli create-user --org acme --role driver --name "Ravi" --phone 9876543210

    python -m app.cli db-bootstrap --admin-url postgresql://postgres:...@localhost:5432/postgres

Passwords are prompted for (or read from stdin with --password-stdin). Drivers log in by OTP
and get no password; creating a driver user also creates their driver profile.

create-org / create-user act across orgs, so they connect as the owner role
(MIGRATION_DATABASE_URL), which bypasses row-level security. db-bootstrap needs an admin
(superuser) URL; see app/db/bootstrap.py.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import selectors
import sys
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import MIN_PASSWORD_LENGTH, hash_password
from app.config import load_settings
from app.db.bootstrap import BootstrapError, bootstrap, target_from
from app.db.models import Driver, Org, User
from app.deps import create_resources
from app.phone import normalize_phone


class CliError(Exception):
    pass


def _password(args: argparse.Namespace) -> str:
    if args.password_stdin:
        pw = sys.stdin.readline().rstrip("\r\n")
    else:
        pw = getpass.getpass("Password: ")
        if getpass.getpass("Repeat password: ") != pw:
            raise CliError("passwords don't match")
    if len(pw) < MIN_PASSWORD_LENGTH:
        raise CliError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    return pw


def _contact(args: argparse.Namespace) -> tuple[str | None, str | None]:
    email = args.email.strip().lower() if getattr(args, "email", None) else None
    try:
        phone = normalize_phone(args.phone) if getattr(args, "phone", None) else None
    except ValueError as exc:
        raise CliError(str(exc)) from None
    return email, phone


async def _create_user(
    session: AsyncSession, org: Org, args: argparse.Namespace, role: str, name: str
) -> User:
    email, phone = _contact(args)
    if role == "driver":
        if not phone:
            raise CliError("a driver needs --phone (drivers log in by OTP)")
        password_hash = None
    else:
        if not email:
            raise CliError(f"a {role} needs --email")
        password_hash = hash_password(_password(args))
    user = User(
        org_id=org.id, name=name, role=role, email=email, phone=phone, password_hash=password_hash
    )
    session.add(user)
    await session.flush()
    if role == "driver":
        session.add(Driver(org_id=org.id, user_id=user.id, name=name, phone=phone))
    return user


async def _run(args: argparse.Namespace) -> str:
    settings = load_settings()
    if args.command == "db-bootstrap":
        try:
            lines = bootstrap(args.admin_url, target_from(settings))
        except BootstrapError as exc:
            raise CliError(str(exc)) from None
        return "\n".join(f"ok: {line}" for line in lines)

    # Admin commands work across orgs: connect as the owner role (bypasses RLS).
    resources = create_resources(
        settings.model_copy(update={"database_url": settings.migration_database_url})
    )
    try:
        async with resources.sessions() as session, session.begin():
            if args.command == "create-org":
                org = Org(name=args.name, slug=args.slug)
                session.add(org)
                await session.flush()
                args.email = args.admin_email
                user = await _create_user(session, org, args, "org_admin", args.admin_name)
                return f"org {org.slug} ({org.id}); admin {user.email} ({user.id})"

            org = await session.scalar(select(Org).where(Org.slug == args.org))
            if org is None:
                raise CliError(f"no org with slug {args.org!r}")
            user = await _create_user(session, org, args, args.role, args.name)
            return f"{user.role} {user.email or user.phone} ({user.id}) in {org.slug}"
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        raise CliError(
            f"already exists or invalid ({constraint or 'constraint violation'})"
        ) from None
    finally:
        await resources.aclose()


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="command", required=True)

    org = sub.add_parser("create-org", help="create an org and its first admin")
    org.add_argument("--name", required=True)
    org.add_argument("--slug", required=True, help="lowercase, e.g. acme-logistics")
    org.add_argument("--admin-name", required=True)
    org.add_argument("--admin-email", required=True)
    org.add_argument("--password-stdin", action="store_true")

    user = sub.add_parser("create-user", help="add a user to an org")
    user.add_argument("--org", required=True, help="org slug")
    user.add_argument("--role", required=True, choices=("org_admin", "dispatcher", "driver"))
    user.add_argument("--name", required=True)
    user.add_argument("--email")
    user.add_argument("--phone")
    user.add_argument("--password-stdin", action="store_true")

    boot = sub.add_parser(
        "db-bootstrap", help="create roles, the database, extensions and grants (idempotent)"
    )
    boot.add_argument(
        "--admin-url",
        required=True,
        help="superuser URL, e.g. postgresql://routewise:routewise@localhost:5432/postgres",
    )
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    # Psycopg's async mode needs a selector loop; Windows defaults to Proactor.
    factory = (
        (lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()))
        if sys.platform == "win32"
        else None
    )
    try:
        print(asyncio.run(_run(args), loop_factory=factory))
    except CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
