import os
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.exc import SQLAlchemyError

from . import __version__
from .auth import private, install, get_store
from .analyzer import AnalysisError, analyze
from .analyzers.git_analyzer import _git
from .git_browser import commits, references
from .database.store import Store, StoreError
from .csv_export import Dialect, build_csv
from .sources import resolve_repository

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / 'static'
app = FastAPI(title='RiskLens', version=__version__, docs_url='/api/docs')
app.mount('/static', StaticFiles(directory=STATIC), name='static')
DEFAULT_STORE = Store(os.environ.get('RISKLENS_DB_PATH') or ROOT / 'data' / 'risklens.sqlite3')
app.state.store = DEFAULT_STORE

Database = Annotated[Store, Depends(get_store)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
RepoPath = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Ref = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class RefRequest(BaseModel):
    base_ref: Ref = 'HEAD~1'
    head_ref: Ref = 'HEAD'


class RepositoryRequest(BaseModel):
    repository: RepoPath


class RefsRequest(RepositoryRequest):
    refresh: bool = False


class CommitsRequest(RepositoryRequest):
    ref: Ref = 'HEAD'
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=2_147_483_647)


class AnalysisRequest(RefRequest, RepositoryRequest):
    pass


class ProjectRequest(RepositoryRequest):
    name: Name


class KeepRequest(ProjectRequest):
    base: str = Field(pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
    head: str = Field(pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")


class ReportCSVRequest(BaseModel):
    model_config = {"json_schema_extra": {"description": 'Data already in the current one-off report. No path or Git ref is accepted.'}}
    score: int | None = Field(ge=0, le=100)
    level_code: str
    status: str
    commits: dict
    coverage: dict
    factor_details: dict
    statistics: dict
    languages: dict | None = None
    factors: dict
    revision_info: dict = Field(default_factory=dict)


@app.exception_handler(StoreError)
def store_error(_request: Request, exc: StoreError):
    return JSONResponse(status_code=exc.status, content={'detail': str(exc)})


@app.exception_handler(SQLAlchemyError)
@app.exception_handler(OSError)
def database_error(_request: Request, _exc: Exception):
    return JSONResponse(status_code=503, content={'detail': 'Не удалось выполнить операцию с локальным хранилищем.'})


def validate_repository(raw: str) -> str:
    try:
        return resolve_repository(raw).name
    except (AnalysisError, ValueError, OSError, RuntimeError) as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@app.get('/api/health')
def health() -> dict[str, str]:
    return {'status': 'ok', 'version': __version__}


@private.post('/api/git/refs')
def git_refs(request: RefsRequest) -> dict:
    try:
        source = resolve_repository(request.repository, refresh=request.refresh, allow_stale=True)
        result = references(source.path)
        if source.provider != "local":
            result.update(provider=source.provider, synced_at=source.synced_at, notice=source.notice)
        return result
    except AnalysisError as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@private.post('/api/git/commits')
def git_commits(request: CommitsRequest) -> dict:
    try:
        return commits(resolve_repository(request.repository).path, request.ref,
                       request.limit, request.offset)
    except AnalysisError as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@private.post('/api/analyze',
              description='Compare commits without adding an entry to the analysis history.')
async def analyze_project(request: AnalysisRequest) -> dict:
    try:
        return await run_in_threadpool(analyze, request.repository, request.base_ref, request.head_ref)
    except AnalysisError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@private.post('/api/keep', status_code=201)
def keep(request: KeepRequest, store: Database):
    try:
        report = analyze(request.repository, request.base, request.head)
    except AnalysisError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    if report["commits"] != {"base": request.base, "head": request.head}:
        raise HTTPException(409, detail="Не удалось подтвердить выбранную пару коммитов.")
    return store.keep_analysis(request.name, report)


@private.get('/api/projects')
def projects(store: Database) -> list[dict]:
    return store.list_projects()


@private.post('/api/projects', status_code=201)
def create_project(request: ProjectRequest, store: Database) -> dict:
    return store.create_project(request.name, validate_repository(request.repository))


@private.get('/api/projects/{project_id}')
def get_project(project_id: str, store: Database) -> dict:
    return store.get_project(project_id)


@private.put('/api/projects/{project_id}')
def update_project(project_id: str, request: ProjectRequest, store: Database) -> dict:
    store.get_project(project_id)
    return store.update_project(project_id, request.name, validate_repository(request.repository))


@private.delete('/api/projects/{project_id}', status_code=204)
def delete_project(project_id: str, store: Database) -> Response:
    store.delete_project(project_id)
    return Response(status_code=204)


@private.post('/api/projects/{project_id}/analyses', status_code=201)
def analyze_saved_project(project_id: str, request: RefRequest, store: Database) -> dict:
    project = store.get_project(project_id)
    try:
        report = analyze(project['repository'], request.base_ref, request.head_ref)
    except AnalysisError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return store.save_analysis(project, request.base_ref, request.head_ref, report)


@private.get('/api/projects/{project_id}/analyses')
def history(project_id: str, store: Database, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)) -> dict:
    return store.history(project_id, limit, offset)


@private.get('/api/projects/{project_id}/analyses/{analysis_id}')
def get_analysis(project_id: str, analysis_id: str, store: Database) -> dict:
    return store.get_analysis(project_id, analysis_id)


@private.delete('/api/projects/{project_id}/analyses/{analysis_id}', status_code=204)
def delete_analysis(project_id: str, analysis_id: str, store: Database) -> Response:
    store.delete_analysis(project_id, analysis_id)
    return Response(status_code=204)


@private.post('/api/demo/languages',
              description='Run the same analyzer on a temporary, mixed-language Git project.')
def language_example() -> dict:
    from .example import example_report
    try:
        return example_report()
    except AnalysisError as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@private.get('/api/demo')
def demo() -> dict:
    path = ROOT / 'demo_repository'
    if not path.is_dir():
        raise HTTPException(404, detail='Демо-проект не создан. Запустите scripts/create_demo_repo.py.')
    return {'name': 'Демонстрационный проект', 'repository': validate_repository(str(path))}


@private.get('/api/dashboard')
def dashboard(store: Database, project_id: str | None = None, limit: int = Query(12, ge=1, le=50)) -> dict:
    return store.dashboard(project_id, limit)


@private.get('/api/analyses')
def all_analyses(store: Database, project_id: str | None = None, level: str = 'all',
                 limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)) -> dict:
    return store.history(project_id, limit, offset, level)


def csv_response(data: bytes, filename: str) -> Response:
    return Response(content=data, media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="{filename}.csv"',
        "Cache-Control": "no-store",
    })


@private.get('/api/analyses.csv',
              description='Export all records matching the same scope and filter as the History view.')
def history_csv(store: Database, project_id: str | None = None, level: str = 'all',
                dialect: Dialect = 'excel') -> Response:
    return csv_response(build_csv(store.export_rows(project_id, level), dialect), "risklens-history")


@private.get('/api/projects/{project_id}/analyses/{analysis_id}/csv')
def saved_csv(project_id: str, analysis_id: str, store: Database, dialect: Dialect = 'excel') -> Response:
    snapshot = store.get_analysis(project_id, analysis_id)
    return csv_response(build_csv([snapshot], dialect), "risklens-report")


@private.post('/api/report.csv',
              description='Format an in-memory result without running Git or writing to history.')
def temporary_csv(request: ReportCSVRequest, dialect: Dialect = 'excel') -> Response:
    row = {"report": request.model_dump(), "app_version": __version__}
    try:
        content = build_csv([row], dialect)
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise HTTPException(422, detail="Проверьте структуру разового отчёта.") from exc
    return csv_response(content, "risklens-report")


@private.post('/api/demo/analyses',
              description='Compare up to eight adjacent, pinned demo commits. Never write to the Git repo.')
def analyze_demo(store: Database) -> dict:
    info = demo()
    repo = info['repository']
    existing = store.demo_project(repo)
    if existing:
        return {'project': existing, 'added': 0}
    try:
        log = _git(Path(repo), 'rev-list', '--first-parent', '--max-count=9', 'HEAD')
        commits = str(log).splitlines()[::-1]
        if len(commits) < 2:
            raise AnalysisError('В демо-проекте требуется минимум два коммита.')
        reports = [analyze(repo, base, head) for base, head in zip(commits, commits[1:])]
    except AnalysisError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    return store.save_demo(info['name'], repo, reports)


install(app)
