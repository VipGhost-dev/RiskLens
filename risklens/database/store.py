from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from threading import Lock
from uuid import uuid4

from sqlalchemy import URL, case, create_engine, event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer

from .models import Analysis, Base, Project
from .. import __version__
from .migrate import migrate

SCHEMA_VERSION = 2
REPORT_SCHEMA = 2


class StoreError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def repository_key(path: str) -> str:
    return path if path.startswith("https://") else os.path.normcase(path)


def project_dict(p: Project) -> dict:
    return {k: getattr(p, k) for k in ('id', 'name', 'repository', 'created_at', 'updated_at')}


def analysis_dict(a: Analysis) -> dict:
    return {k: getattr(a, k) for k in ('id', 'project_id', 'project_name', 'repository', 'created_at',
        'base_ref', 'head_ref', 'base_commit', 'head_commit', 'app_version',
        'report_schema', 'score', 'status')}


RISK_LEVELS = {
    'low': Analysis.score < 25,
    'medium': Analysis.score.between(25, 49),
    'high': Analysis.score.between(50, 74),
    'critical': Analysis.score >= 75,
    'unassessed': Analysis.score.is_(None),
}
HISTORY_FILTERS = {**RISK_LEVELS, 'partial': Analysis.status == 'partial',
                   'elevated': Analysis.score >= 50}


def _summaries():
    return select(Analysis).options(defer(Analysis.report, raiseload=True)).order_by(
        Analysis.created_at.desc(), Analysis.id.desc())


def _snapshot(project: dict, base_ref: str, head_ref: str, report: dict, created: str) -> Analysis:
    return Analysis(id=uuid4().hex, project_id=project['id'], project_name=project['name'],
                    repository=report['repository'], created_at=created, base_ref=base_ref, head_ref=head_ref,
                    base_commit=report['commits']['base'], head_commit=report['commits']['head'],
                    app_version=__version__, report_schema=REPORT_SCHEMA, score=report['score'],
                    status=report['status'], report=report)


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser().resolve()
        self.engine = create_engine(URL.create('sqlite+pysqlite', database=str(self.path)),
                                    connect_args={'timeout': 15, 'check_same_thread': False})
        self._lock = Lock()
        self._initialized = False

        @event.listens_for(self.engine, 'connect')
        def configure_sqlite(dbapi_connection, _):
            cursor = dbapi_connection.cursor()
            cursor.execute('PRAGMA foreign_keys=ON')
            cursor.close()

    def initialize(self) -> None:
        with self._lock:
            if self._initialized:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.engine.begin() as conn:
                conn.exec_driver_sql('BEGIN IMMEDIATE')
                version = conn.exec_driver_sql('PRAGMA user_version').scalar_one()
                if version not in (0, 1, SCHEMA_VERSION):
                    raise StoreError(503, 'Версия базы данных не поддерживается этой версией RiskLens.')
                if version == 1:
                    try:
                        migrate(conn, self.path)
                    except Exception as exc:
                        raise StoreError(503, 'Не удалось перенести историю. Проверьте базу, права записи и место на диске. Исходные данные сохранены.') from exc
                Base.metadata.create_all(conn)
                if version != SCHEMA_VERSION:
                    conn.exec_driver_sql(f'PRAGMA user_version={SCHEMA_VERSION}')
            self._initialized = True

    def session(self) -> Session:
        self.initialize()
        return Session(self.engine, expire_on_commit=False)

    @staticmethod
    def _project(session: Session, project_id: str) -> Project:
        p = session.get(Project, project_id)
        if p is None:
            raise StoreError(404, 'Проект не найден.')
        return p

    @staticmethod
    def _project_stats(s: Session) -> list[dict]:
        query = select(
            Project, func.count(Analysis.id), func.round(func.avg(Analysis.score), 1),
            func.max(Analysis.created_at), func.count(case((Analysis.score >= 50, 1)))
        ).outerjoin(Analysis).group_by(Project.id).order_by(Project.name, Project.id)
        return [{**project_dict(p), 'analysis_count': n, 'average_score': avg, 'last_analysis': last,
                 'elevated_count': elevated} for p, n, avg, last, elevated in s.execute(query)]

    def list_projects(self) -> list[dict]:
        with self.session() as s:
            return self._project_stats(s)

    def dashboard(self, project_id: str | None, limit: int) -> dict:
        with self.session() as s:
            s.connection().exec_driver_sql('BEGIN')
            projects = self._project_stats(s)
            if project_id is not None and not any(p['id'] == project_id for p in projects):
                raise StoreError(404, 'Проект не найден.')
            scope = () if project_id is None else (Analysis.project_id == project_id,)
            counters = [func.count(case((condition, 1))).label(k) for k, condition in RISK_LEVELS.items()]
            totals = s.execute(select(
                func.count(Analysis.id).label('total'),
                func.round(func.avg(Analysis.score), 1).label('average_score'),
                func.count(case((Analysis.status == 'partial', 1))).label('partial'),
                *counters
            ).where(*scope)).mappings().one()
            recent = [analysis_dict(a) for a in s.scalars(_summaries().where(*scope).limit(5))]
            trend_id = project_id or (recent[0]['project_id'] if recent else None)
            trend = []
            if recent:
                query = _summaries().where(Analysis.project_id == trend_id).limit(limit)
                trend = [analysis_dict(a) for a in s.scalars(query)][::-1]
            return {'projects': projects, 'project_id': project_id, 'total': totals['total'],
                    'average_score': totals['average_score'], 'partial': totals['partial'],
                    'levels': {k: totals[k] for k in RISK_LEVELS}, 'recent': recent,
                    'trend_project_id': trend_id, 'trend': trend, 'limit': limit}

    def get_project(self, project_id: str) -> dict:
        with self.session() as s:
            return project_dict(self._project(s, project_id))

    def create_project(self, name: str, repository: str) -> dict:
        p = Project(id=uuid4().hex, name=name, repository=repository, repository_key=repository_key(repository),
                    created_at=utc_now(), updated_at=utc_now())
        try:
            with self.session() as s, s.begin():
                s.add(p)
                s.flush()
                return project_dict(p)
        except IntegrityError as exc:
            raise StoreError(409, 'Этот репозиторий уже зарегистрирован.') from exc

    def update_project(self, project_id: str, name: str, repository: str) -> dict:
        try:
            with self.session() as s, s.begin():
                p = self._project(s, project_id)
                p.name, p.repository, p.repository_key = name, repository, repository_key(repository)
                p.updated_at = utc_now()
                s.flush()
                return project_dict(p)
        except IntegrityError as exc:
            raise StoreError(409, 'Этот репозиторий уже зарегистрирован.') from exc

    def delete_project(self, project_id: str) -> None:
        with self.session() as s, s.begin():
            s.delete(self._project(s, project_id))

    def save_analysis(self, project: dict, base_ref: str, head_ref: str, report: dict) -> dict:
        a = _snapshot(project, base_ref, head_ref, report, utc_now())
        try:
            with self.session() as s, s.begin():
                current = self._project(s, project['id'])
                if current.updated_at != project['updated_at']:
                    raise StoreError(409, 'Проект изменился во время анализа. Запустите анализ повторно.')
                s.add(a)
                s.flush()
                return {**analysis_dict(a), 'report': a.report}
        except IntegrityError as exc:
            raise StoreError(409, 'Не удалось сохранить анализ: проект мог быть удалён.') from exc

    def keep_analysis(self, name: str, report: dict) -> dict:
        repo = report['repository']
        key = repository_key(repo)
        with self.session() as s, s.begin():
            s.connection().exec_driver_sql('BEGIN IMMEDIATE')
            p = s.scalar(select(Project).where(Project.repository_key == key))
            if p is None:
                p = Project(id=uuid4().hex, name=name, repository=repo, repository_key=key,
                            created_at=utc_now(), updated_at=utc_now())
                s.add(p)
                s.flush()
            commits = report['commits']
            item = _snapshot(project_dict(p), commits['base'], commits['head'], report, utc_now())
            s.add(item)
            s.flush()
            return {**analysis_dict(item), 'report': item.report}

    def demo_project(self, repository: str) -> dict | None:
        with self.session() as s:
            p = s.scalar(select(Project).where(Project.repository_key == repository_key(repository)))
            if p is not None and s.scalar(select(Analysis.id).where(Analysis.project_id == p.id).limit(1)):
                return project_dict(p)
            return None

    def save_demo(self, name: str, repository: str, reports: list[dict]) -> dict:
        key = repository_key(repository)
        with self.session() as s, s.begin():
            s.connection().exec_driver_sql('BEGIN IMMEDIATE')
            p = s.scalar(select(Project).where(Project.repository_key == key))
            if p is None:
                p = Project(id=uuid4().hex, name=name, repository=repository, repository_key=key,
                            created_at=utc_now(), updated_at=utc_now())
                s.add(p)
                s.flush()
            elif s.scalar(select(Analysis.id).where(Analysis.project_id == p.id).limit(1)):
                return {'project': project_dict(p), 'added': 0}
            start = datetime.now(timezone.utc)
            for i, report in enumerate(reports):
                commits = report['commits']
                stamp = (start + timedelta(microseconds=i)).isoformat(timespec='microseconds')
                s.add(_snapshot(project_dict(p), commits['base'], commits['head'], report, stamp))
            s.flush()
            return {'project': project_dict(p), 'added': len(reports)}

    def _history_filters(self, s: Session, project_id: str | None, level: str) -> list:
        filters = []
        if project_id is not None:
            self._project(s, project_id)
            filters.append(Analysis.project_id == project_id)
        if level != 'all':
            if level not in HISTORY_FILTERS:
                raise StoreError(422, 'Неизвестный фильтр истории.')
            filters.append(HISTORY_FILTERS[level])
        return filters

    def export_rows(self, project_id: str | None, level: str) -> Iterator[dict]:
        with self.session() as s:
            filters = self._history_filters(s, project_id, level)
            query = select(Analysis).where(*filters).order_by(
                Analysis.created_at.desc(), Analysis.id.desc()).execution_options(yield_per=4)
            for a in s.scalars(query):
                yield {**analysis_dict(a), 'report': a.report}

    def history(self, project_id: str | None, limit: int, offset: int, level: str = 'all') -> dict:
        with self.session() as s:
            filters = self._history_filters(s, project_id, level)
            query = _summaries().where(*filters).offset(offset).limit(limit + 1)
            rows = list(s.scalars(query))
            total = s.scalar(select(func.count(Analysis.id)).where(*filters))
            return {'items': [analysis_dict(a) for a in rows[:limit]], 'limit': limit,
                    'offset': offset, 'has_more': len(rows) > limit, 'total': total}

    def get_analysis(self, project_id: str, analysis_id: str) -> dict:
        with self.session() as s:
            a = s.get(Analysis, analysis_id)
            if a is None or a.project_id != project_id:
                raise StoreError(404, 'Анализ не найден в этом проекте.')
            return {**analysis_dict(a), 'report': a.report}

    def delete_analysis(self, project_id: str, analysis_id: str) -> None:
        with self.session() as s, s.begin():
            a = s.get(Analysis, analysis_id)
            if a is None or a.project_id != project_id:
                raise StoreError(404, 'Анализ не найден в этом проекте.')
            s.delete(a)
