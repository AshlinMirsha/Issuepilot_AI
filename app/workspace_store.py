"""Persistent GitHub connections, repository selection, tasks, and activity."""
import os
import time
from functools import lru_cache
from pathlib import Path
from threading import Lock
from uuid import uuid4

from cryptography.fernet import Fernet
from sqlalchemy import (
    DDL, JSON, BigInteger, Column, Index, Integer, MetaData, String, Table, Text,
    case, create_engine, delete, event, insert, select, text, update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from app.config import settings

SUPABASE_POSTGRES_CA = Path(__file__).with_name("supabase-postgres-ca.pem")


class WorkspaceUnavailable(RuntimeError):
    pass


def github_token_cipher() -> Fernet | None:
    key = settings.GITHUB_TOKEN_ENCRYPTION_KEY
    try:
        return Fernet(key.get_secret_value()) if key else None
    except (ValueError, TypeError):
        return None


schema = MetaData()
revoked_sessions = Table(
    "workspace_revoked_sessions", schema,
    Column("digest", String(64), primary_key=True),
    Column("expires_at", BigInteger, nullable=False, index=True),
)
event.listen(revoked_sessions, "after_create", DDL(
    "ALTER TABLE workspace_revoked_sessions ENABLE ROW LEVEL SECURITY"
).execute_if(dialect="postgresql"))
connections = Table(
    "workspace_github_connections", schema,
    Column("subject", String(512), primary_key=True),
    Column("github_id", BigInteger, nullable=False),
    Column("login", String(100), nullable=False),
    Column("token", Text, nullable=False),
    Column("repository", JSON(none_as_null=True)),
)
tasks = Table(
    "workspace_tasks", schema,
    Column("id", String(32), primary_key=True),
    Column("subject", String(512), nullable=False),
    Column("github_id", BigInteger),
    Column("repository", String(150), nullable=False),
    Column("issue_number", BigInteger, nullable=False),
    Column("kind", String(16), nullable=False),
    Column("status", String(16), nullable=False),
    Column("provider_job", String(200)),
    Column("result", JSON(none_as_null=True)),
    Column("message", Text),
    Column("created_at", BigInteger, nullable=False),
    Column("updated_at", BigInteger, nullable=False),
    Column("revision", Integer, nullable=False),
)
activity = Table(
    "workspace_activity", schema,
    Column("id", String(32), primary_key=True),
    Column("subject", String(512), nullable=False),
    Column("repository", String(150), nullable=False),
    Column("issue_number", BigInteger),
    Column("task_id", String(32)),
    Column("event", String(32), nullable=False),
    Column("status", String(16)),
    Column("created_at", BigInteger, nullable=False),
)
Index("workspace_tasks_subject_created", tasks.c.subject, tasks.c.created_at, tasks.c.id)
Index("workspace_activity_subject_created", activity.c.subject, activity.c.created_at, activity.c.id)

_initialization = Lock()


def database_url() -> str:
    configured = settings.WORKSPACE_DATABASE_URL
    hosted = os.getenv("VERCEL") == "1" or os.getenv("RENDER") == "true"
    if configured:
        url = configured.get_secret_value()
        if url.startswith(("postgres://", "postgresql://")):
            return "postgresql+psycopg://" + url.split("://", 1)[1]
        if url.startswith("postgresql+psycopg://"):
            return url
        if not hosted and url.startswith("sqlite:///") and ":memory:" not in url:
            return url
        raise WorkspaceUnavailable("Configure a valid workspace database URL")
    if hosted:
        raise WorkspaceUnavailable("Workspace storage is not configured")
    return "sqlite:///issuepilot-workspace.db"


def _postgres_connect_args(url: str) -> dict:
    options = {"connect_timeout": 5}
    target = make_url(url)
    if (target.host and target.host.lower().endswith(".pooler.supabase.com")
            and target.query.get("sslmode") == "verify-full"
            and target.query.get("sslrootcert") == "system"):
        # Supavisor uses the Supabase CA, which isn't in the system trust store.
        options["sslrootcert"] = str(SUPABASE_POSTGRES_CA)
    return options


@lru_cache(maxsize=2)
def _engine(url: str):
    if url.startswith("sqlite:///"):
        Path(url.removeprefix("sqlite:///")).touch(mode=0o600, exist_ok=True)
        engine = create_engine(url, hide_parameters=True)
    else:
        engine = create_engine(url, poolclass=NullPool, hide_parameters=True,
                               connect_args=_postgres_connect_args(url))
    with engine.begin() as connection:
        if engine.dialect.name == "postgresql":
            connection.execute(text("SELECT pg_advisory_xact_lock(225731041)"))
        schema.create_all(connection)
    return engine


def _now() -> int:
    return int(time.time() * 1000)


def _item(row):
    return dict(row) if row is not None else None


class WorkspaceStore:
    def __init__(self, subject: str):
        self.subject = subject
        with _initialization:
            self.engine = _engine(database_url())

    def session_is_revoked(self, digest: str) -> bool:
        with self.engine.connect() as db:
            return db.execute(select(revoked_sessions.c.digest).where(
                revoked_sessions.c.digest == digest,
            )).first() is not None

    def revoke_session(self, digest: str, expires_at: int) -> None:
        with self.engine.begin() as db:
            upsert = pg_insert if db.dialect.name == "postgresql" else sqlite_insert
            db.execute(delete(revoked_sessions).where(revoked_sessions.c.expires_at <= int(time.time())))
            db.execute(upsert(revoked_sessions).values(digest=digest, expires_at=expires_at)
                       .on_conflict_do_nothing(index_elements=[revoked_sessions.c.digest]))

    def connection(self):
        with self.engine.connect() as db:
            return _item(db.execute(select(connections).where(
                connections.c.subject == self.subject)).mappings().first())

    def connect(self, github_id: int, login: str, encrypted_token: str):
        with self.engine.begin() as db:
            upsert = pg_insert if db.dialect.name == "postgresql" else sqlite_insert
            stmt = upsert(connections).values(
                subject=self.subject, github_id=github_id, login=login, token=encrypted_token,
            )
            db.execute(stmt.on_conflict_do_update(
                index_elements=[connections.c.subject],
                set_={"github_id": github_id, "login": login, "token": encrypted_token,
                      "repository": case((connections.c.github_id == github_id, connections.c.repository))},
            ))

    def disconnect(self):
        with self.engine.begin() as db:
            db.execute(delete(connections).where(connections.c.subject == self.subject))

    def select_repository(self, connection: dict, repository: dict) -> bool:
        with self.engine.begin() as db:
            if db.dialect.name == "sqlite":
                db.exec_driver_sql("BEGIN IMMEDIATE")
            current = db.execute(select(connections.c.token, connections.c.repository).where(
                connections.c.subject == self.subject,
            ).with_for_update()).mappings().first()
            if current is None or current["token"] != connection["token"]:
                return False
            db.execute(update(connections).where(connections.c.subject == self.subject).values(repository=repository))
            if (current["repository"] or {}).get("id") != repository["id"]:
                self._event(db, repository["full_name"], "repository_selected")
            return True

    def _event(self, db, repository, event, *, issue_number=None, task_id=None, status=None):
        db.execute(insert(activity).values(
            id=uuid4().hex, subject=self.subject, repository=repository, event=event,
            issue_number=issue_number, task_id=task_id, status=status, created_at=_now(),
        ))

    def create_task(self, repository, issue_number, kind, github_id=None):
        task = dict(id=uuid4().hex, subject=self.subject, github_id=github_id,
                    repository=repository, issue_number=issue_number, kind=kind, status="pending",
                    provider_job=None, result=None, message=None, created_at=_now(), updated_at=_now(),
                    revision=0)
        with self.engine.begin() as db:
            db.execute(insert(tasks).values(**task))
            self._event(db, repository, "triage_requested" if kind == "triage" else "fix_requested",
                        issue_number=issue_number, task_id=task["id"], status="pending")
        return task

    def update_task(self, task, status, *, provider_job=None, result=None, message=None):
        changes = dict(status=status, provider_job=provider_job or task["provider_job"],
                       result=result if result is not None else task["result"], message=message,
                       updated_at=_now(), revision=task["revision"] + 1)
        with self.engine.begin() as db:
            changed = db.execute(update(tasks).where(
                tasks.c.subject == self.subject, tasks.c.id == task["id"],
                tasks.c.revision == task["revision"],
            ).values(**changes)).rowcount
            if changed and status != task["status"] and status in {"completed", "failed"}:
                self._event(db, task["repository"], "task_result", issue_number=task["issue_number"],
                            task_id=task["id"], status=status)
        return {**task, **changes} if changed else self.task(task["id"])

    def task(self, task_id):
        with self.engine.connect() as db:
            return _item(db.execute(select(tasks).where(
                tasks.c.subject == self.subject, tasks.c.id == task_id)).mappings().first())

    def provider_task(self, repository, job_id):
        with self.engine.connect() as db:
            return _item(db.execute(select(tasks).where(
                tasks.c.subject == self.subject, tasks.c.kind == "fix",
                tasks.c.repository == repository, tasks.c.provider_job == job_id,
            ).order_by(tasks.c.created_at.desc()).limit(1)).mappings().first())

    def fail_interrupted_tasks(self, timeout_seconds):
        with self.engine.connect() as db:
            rows = db.execute(select(tasks).where(
                tasks.c.subject == self.subject, tasks.c.status.in_(("pending", "running")),
                tasks.c.provider_job.is_(None), tasks.c.updated_at < _now() - timeout_seconds * 1000,
            )).mappings().all()
        for task in rows:
            self.update_task(dict(task), "failed",
                             message="The request stopped before its result could be saved. Check GitHub before resubmitting a fix.")

    def history(self, table, page, size=30):
        with self.engine.connect() as db:
            rows = db.execute(select(table).where(
                table.c.subject == self.subject,
            ).order_by(table.c.created_at.desc(), table.c.id.desc())
              .offset((page - 1) * size).limit(size + 1)).mappings().all()
        return [dict(row) for row in rows[:size]], len(rows) > size
