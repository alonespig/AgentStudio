"""CLI-only superuser management. Credentials never appear in process arguments."""

import argparse

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .auth import Identity, make_user, reset_password
from .db import User, engine


def manage(db: Session, command: str, email: str):
    identity = Identity(email=email)
    db.execute(text("SELECT pg_advisory_xact_lock(791348616)"))
    admin = db.scalar(select(User).where(User.is_admin).with_for_update())
    if command == "init-admin":
        if admin:
            raise ValueError("已存在超级管理员。忘记密码请使用 reset-admin。")
        result = make_user(identity, db, admin=True)
        db.commit()
        return result
    if command != "reset-admin" or not admin or admin.email != identity.email.lower():
        raise ValueError("超级管理员邮箱不匹配")
    return reset_password(db, admin)


def main():
    parser = argparse.ArgumentParser(description="AgentStudio 超级管理员")
    parser.add_argument("command", choices=["init-admin", "reset-admin"])
    parser.add_argument("--email", help="不传时交互输入邮箱")
    args = parser.parse_args()
    try:
        email = args.email or input("超级管理员邮箱：").strip()
        with Session(engine, expire_on_commit=False) as db:
            result = manage(db, args.command, email)
    except ValidationError:
        parser.error("邮箱格式无效")
    except HTTPException as exc:
        parser.error(exc.detail)
    except ValueError as exc:
        parser.error(str(exc))
    print(f"超级管理员  {result.account.email}")
    print(f"临时密码    {result.temporary_password}")
    print("密码只显示一次。首次登录后请设置新密码。")


if __name__ == "__main__":
    main()
