"""Administrative CLI for local development.

    python -m app.cli create-tenant acme
    python -m app.cli create-user --tenant acme --email alice@acme.example --role tenant_admin
    python -m app.cli seed-demo          # needs DEMO_USER_PASSWORD
    python -m app.cli init-storage       # create the private bucket (S3) if missing

Passwords are read from a prompt or an environment variable, never from arguments
(which would leak into shell history and process listings).
"""

import argparse
import getpass
import os
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Environment, get_settings
from app.core.security import MIN_PASSWORD_LENGTH, hash_password
from app.db.session import get_session_factory
from app.models import Tenant, User
from app.models.enums import UserRole
from app.services.auth.service import normalize_email
from app.services.storage import S3Storage, build_storage

DEMO_USERS = [
    # (tenant, email, role)
    ("acme", "admin@acme.example", UserRole.TENANT_ADMIN),
    ("acme", "user@acme.example", UserRole.TENANT_USER),
    ("globex", "admin@globex.example", UserRole.TENANT_ADMIN),
    ("globex", "user@globex.example", UserRole.TENANT_USER),
    ("platform", "ops@platform.example", UserRole.PLATFORM_ADMIN),
]


def get_or_create_tenant(session: Session, name: str) -> Tenant:
    tenant = session.scalar(select(Tenant).where(Tenant.name == name))
    if tenant is None:
        tenant = Tenant(name=name)
        session.add(tenant)
        session.flush()
    return tenant


def create_user(
    session: Session, tenant: Tenant, email: str, role: UserRole, password: str
) -> tuple[User, bool]:
    email = normalize_email(email)
    existing = session.scalar(select(User).where(User.email == email))
    if existing is not None:
        if existing.tenant_id != tenant.id:
            raise SystemExit(f"{email} already exists in another tenant")
        return existing, False
    user = User(
        tenant_id=tenant.id, email=email, role=role.value, password_hash=hash_password(password)
    )
    session.add(user)
    session.flush()
    return user, True


def _read_password(env_var: str) -> str:
    password = os.environ.get(env_var) or getpass.getpass("Password: ")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise SystemExit(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    return password


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    t = sub.add_parser("create-tenant")
    t.add_argument("name")
    u = sub.add_parser("create-user", help="password from USER_PASSWORD or prompt")
    u.add_argument("--tenant", required=True)
    u.add_argument("--email", required=True)
    u.add_argument("--role", choices=[r.value for r in UserRole], default=UserRole.TENANT_USER)
    sub.add_parser("seed-demo", help="demo tenants/users; password from DEMO_USER_PASSWORD")
    sub.add_parser("init-storage", help="create the private bucket / storage directory")
    args = parser.parse_args(argv)

    if args.command == "init-storage":
        storage = build_storage(get_settings())
        if isinstance(storage, S3Storage):
            created = storage.ensure_bucket()
            print(f"bucket {storage.bucket}: {'created' if created else 'exists'}")
        else:
            storage.check()
            print("local storage directory ready")
        return 0

    with get_session_factory()() as session:
        if args.command == "create-tenant":
            tenant = get_or_create_tenant(session, args.name)
            print(f"tenant {tenant.name}: {tenant.id}")
        elif args.command == "create-user":
            tenant = get_or_create_tenant(session, args.tenant)
            user, created = create_user(
                session, tenant, args.email, UserRole(args.role), _read_password("USER_PASSWORD")
            )
            print(f"user {user.email} ({user.role}) {'created' if created else 'exists'}")
        elif args.command == "seed-demo":
            if get_settings().environment == Environment.PRODUCTION:
                raise SystemExit("seed-demo is disabled in production")
            password = _read_password("DEMO_USER_PASSWORD")
            for tenant_name, email, role in DEMO_USERS:
                tenant = get_or_create_tenant(session, tenant_name)
                user, created = create_user(session, tenant, email, role, password)
                print(
                    f"{tenant_name:<8} {user.email:<24} {role.value:<14} "
                    f"{'created' if created else 'exists'}"
                )
        session.commit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
