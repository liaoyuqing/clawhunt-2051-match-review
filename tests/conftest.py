"""Test fixtures.

Default runs on an in-memory SQLite database: ``pytest -q`` needs no external
service. Setting ``MATCH_TEST_DB_URL`` points the same suite at a real
PostgreSQL database; ``MATCH_TEST_SCHEMA`` isolates it in a dedicated schema.
"""

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import get_db
from app.main import create_app
from app.models import (
    DEMAND_STATUS_MATCHING,
    ROLE_BUSINESS_MANAGER,
    ROLE_MEMBER_MANAGER,
    ROLE_SUPERVISOR,
    Base,
    Demand,
    Employee,
    Enterprise,
    MatchCandidate,
    MatchRun,
)
from app.services import matching

TEST_DB_URL = os.environ.get("MATCH_TEST_DB_URL", "").strip()
TEST_SCHEMA = os.environ.get("MATCH_TEST_SCHEMA", "match_review_2051")
IS_POSTGRES = TEST_DB_URL.startswith("postgresql")

if IS_POSTGRES:
    admin_engine = create_engine(TEST_DB_URL, future=True)
    with admin_engine.begin() as connection:
        connection.execute(text('CREATE SCHEMA IF NOT EXISTS "%s"' % TEST_SCHEMA))
    admin_engine.dispose()
    engine = create_engine(
        TEST_DB_URL,
        connect_args={"options": "-csearch_path=%s" % TEST_SCHEMA, "connect_timeout": 15},
        pool_pre_ping=True,
        future=True,
    )
else:
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )

TestingSession = sessionmaker(
    bind=engine, autoflush=False, expire_on_commit=False, class_=Session
)


def stable_id(key: str) -> uuid.UUID:
    """Stable identifier so scores are reproducible across test runs."""
    return uuid.uuid5(uuid.NAMESPACE_URL, "clawhunt-2051/" + key)


@pytest.fixture(scope="session", autouse=True)
def _prepare_schema() -> Iterator[None]:
    """PostgreSQL: build the schema once; SQLite rebuilds it per test."""
    if IS_POSTGRES:
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
    yield


def _reset_data() -> None:
    if IS_POSTGRES:
        tables = ", ".join('"%s"' % name for name in Base.metadata.tables)
        with engine.begin() as connection:
            connection.execute(text("TRUNCATE %s RESTART IDENTITY CASCADE" % tables))
    else:
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)


@pytest.fixture()
def session() -> Iterator[Session]:
    _reset_data()
    db = TestingSession()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture()
def client(session: Session) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@dataclass
class Seed:
    org_id: uuid.UUID
    site_id: uuid.UUID
    other_org_id: uuid.UUID
    buyer: Enterprise
    enterprises: dict[str, Enterprise]
    owner: Employee
    business_manager: Employee
    supervisor: Employee
    outsider_member: Employee
    other_org_supervisor: Employee
    inactive_manager: Employee
    demand: Demand
    run: MatchRun
    candidates: dict[str, MatchCandidate]

    def headers(self, employee: Employee) -> dict[str, str]:
        return {"X-Employee-Id": str(employee.id)}

    def candidate(self, name: str) -> MatchCandidate:
        return self.candidates[name]


def _add_employee(
    db: Session,
    key: str,
    name: str,
    role: str,
    org_id: uuid.UUID,
    site_id: uuid.UUID,
    is_active: bool = True,
) -> Employee:
    employee = Employee(
        id=stable_id("employee:" + key),
        org_id=org_id,
        site_id=site_id,
        name=name,
        role=role,
        is_active=is_active,
    )
    db.add(employee)
    return employee


def _add_enterprise(
    db: Session,
    key: str,
    name: str,
    industry: str,
    scale_band: str,
    region: str,
    tags: list[str],
    org_id: uuid.UUID,
    site_id: uuid.UUID,
) -> Enterprise:
    enterprise = Enterprise(
        id=stable_id("enterprise:" + key),
        org_id=org_id,
        site_id=site_id,
        name=name,
        industry=industry,
        scale_band=scale_band,
        region=region,
        capability_tags=tags,
    )
    db.add(enterprise)
    return enterprise


@pytest.fixture()
def seed(session: Session) -> Seed:
    org_id = stable_id("org")
    site_id = stable_id("site")
    other_org_id = stable_id("org-other")

    owner = _add_employee(session, "owner", "张示例", ROLE_MEMBER_MANAGER, org_id, site_id)
    business_manager = _add_employee(
        session, "bm", "李示例", ROLE_BUSINESS_MANAGER, org_id, site_id
    )
    supervisor = _add_employee(session, "supervisor", "赵示例", ROLE_SUPERVISOR, org_id, site_id)
    outsider_member = _add_employee(
        session, "outsider", "钱示例", ROLE_MEMBER_MANAGER, org_id, site_id
    )
    other_org_supervisor = _add_employee(
        session, "other-supervisor", "孙示例", ROLE_SUPERVISOR, other_org_id, stable_id("site-other")
    )
    inactive_manager = _add_employee(
        session, "inactive", "周示例", ROLE_BUSINESS_MANAGER, org_id, site_id, is_active=False
    )

    enterprises = {
        "甲": _add_enterprise(
            session, "jia", "示例甲公司", "装备制造", "中型", "华东", ["设备集成", "售后维保"], org_id, site_id
        ),
        "乙": _add_enterprise(
            session, "yi", "示例乙公司", "装备制造", "中型", "华东", ["设备集成", "备件供应", "现场安装"], org_id, site_id
        ),
        "丙": _add_enterprise(
            session, "bing", "示例丙公司", "工业软件", "小型", "华南", ["数据采集"], org_id, site_id
        ),
        "丁": _add_enterprise(
            session, "ding", "示例丁公司", "装备制造", "大型", "华北", ["整线交付", "培训"], org_id, site_id
        ),
        "戊": _add_enterprise(
            session, "wu", "示例戊公司", "智能物流", "小型", "华东", ["仓储自动化"], org_id, site_id
        ),
    }
    session.flush()

    demand = Demand(
        id=stable_id("demand"),
        org_id=org_id,
        site_id=site_id,
        created_by=owner.id,
        title="示例需求：产线设备采购与现场安装",
        buyer_enterprise_id=enterprises["甲"].id,
        owner_employee_id=owner.id,
        status=DEMAND_STATUS_MATCHING,
        budget_cents=12_000_000,
    )
    session.add(demand)
    session.flush()

    outcome = matching.create_run(session, demand=demand, actor_id=owner.id)
    session.commit()

    names = {enterprise.id: enterprise.name for enterprise in enterprises.values()}
    rows = session.scalars(
        select(MatchCandidate).where(MatchCandidate.run_id == outcome.run_id)
    ).all()
    candidates = {names[row.candidate_enterprise_id]: row for row in rows}
    run = session.get(MatchRun, outcome.run_id)

    return Seed(
        org_id=org_id,
        site_id=site_id,
        other_org_id=other_org_id,
        buyer=enterprises["甲"],
        enterprises=enterprises,
        owner=owner,
        business_manager=business_manager,
        supervisor=supervisor,
        outsider_member=outsider_member,
        other_org_supervisor=other_org_supervisor,
        inactive_manager=inactive_manager,
        demand=demand,
        run=run,
        candidates=candidates,
    )
