import asyncio
import logging
import secrets
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles

from app.api import admin, chat, public, system
from app.api.deps import MIN_ADMIN_KEY_LENGTH, admin_enabled
from app.clients.db import close_pool, create_pool
from app.clients.provider import create_http_client
from app.clients.redis import RedisGuard, create_redis
from app.config import Settings, load_providers
from app.db.migrate import run_migrations
from app.errors import install_error_handlers
from app.logging import setup_logging
from app.middleware import RequestContextMiddleware, SecurityHeadersMiddleware
from app.repositories import provider_events
from app.services.health import run_checks
from app.services.limiter import Limiter
from app.services.metrics import Metrics
from app.services.refusals import Refusals
from app.services.sim import sim_app
from app.services.status import ProviderStatus
from app.services.ttl_cache import TTLCache
from app.services.usage import UsageWriter

log = logging.getLogger(__name__)


async def settle_background(tasks: set[asyncio.Task]) -> None:
    if tasks:
        _, pending = await asyncio.wait(tasks, timeout=2)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


async def cancel(task: asyncio.Task) -> None:
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


UI_DIST = Path(__file__).resolve().parent.parent / "admin-ui" / "dist"


class SinglePageFiles(StaticFiles):
    async def get_response(self, path, scope):
        try:
            return await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != 404:
                raise
            return await super().get_response("index.html", scope)


def mount_dashboard(app: FastAPI, directory: Path) -> None:
    if directory.is_dir():
        app.mount("/dashboard", SinglePageFiles(directory=directory, html=True), name="dashboard")


def log_access_settings(settings: Settings) -> None:
    if admin_enabled(settings):
        log.info(
            "admin API on, failed logins limited per client address",
            extra={"trust_x_forwarded_for": settings.trust_x_forwarded_for},
        )
    else:
        log.warning(
            f"admin API off: ADMIN_KEY is empty or shorter than {MIN_ADMIN_KEY_LENGTH} characters,"
            " every /admin request gets 503"
        )
    if not settings.metrics_token:
        log.warning("/metrics is open: set METRICS_TOKEN before the gateway is reachable by others")


def write_event(app: FastAPI, provider: str, event: str) -> None:
    task = asyncio.create_task(provider_events.record(app.state.db, provider, event))
    app.state.background.add(task)
    task.add_done_callback(app.state.background.discard)


def create_app(settings: Settings | None = None) -> FastAPI:
    if settings is None:
        load_dotenv(override=False)
        settings = Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        setup_logging(settings.log_level)
        log_access_settings(settings)
        app.state.settings = settings
        # Random per process when unset; set KEY_CACHE_SECRET to share cache across processes.
        app.state.key_cache_secret = settings.key_cache_secret.encode() or secrets.token_bytes(32)
        app.state.background = set()
        # Callbacks run in reverse order on exit, and all of them run even if one raises.
        async with AsyncExitStack() as stack:
            app.state.providers = load_providers(settings.providers_file)
            app.state.redis = create_redis(settings.redis_url)
            stack.push_async_callback(app.state.redis.aclose)
            app.state.db = await create_pool(settings.database_url)
            stack.push_async_callback(close_pool, app.state.db)
            await run_migrations(app.state.db)
            app.state.http = create_http_client(app.state.providers.providers.values())
            stack.push_async_callback(app.state.http.aclose)
            app.state.metrics = Metrics()
            app.state.guard = RedisGuard(settings.redis_retry_s, app.state.metrics)
            app.state.limiter = Limiter(
                app.state.redis,
                app.state.db,
                app.state.guard,
                settings.fallback_rpm,
            )
            app.state.provider_status = ProviderStatus(
                app.state.providers,
                failures=settings.breaker_failures,
                window_s=settings.breaker_window_s,
                cooldown_s=settings.breaker_cooldown_s,
                on_event=lambda provider, event: write_event(app, provider, event),
                metrics=app.state.metrics,
            )
            app.state.public_cache = TTLCache()
            app.state.demo_run = None
            app.state.usage = UsageWriter(
                app.state.db, settings.usage_buffer_max, app.state.metrics
            )
            app.state.usage.start()
            app.state.metrics.usage_slots_held.set_function(lambda: app.state.usage.reserved)
            app.state.metrics.usage_rows_unwritten.set_function(app.state.usage.unwritten)
            stack.push_async_callback(app.state.usage.stop)
            app.state.refusals = Refusals(app.state.db)
            stack.push_async_callback(app.state.refusals.flush)
            flushing = asyncio.create_task(app.state.refusals.run(settings.refusals_flush_s))
            stack.push_async_callback(cancel, flushing)
            stack.push_async_callback(settle_background, app.state.background)
            stack.push_async_callback(app.state.usage.calls_ended)
            checks = asyncio.create_task(
                run_checks(app.state.http, app.state.provider_status, settings.health_interval_s)
            )
            stack.push_async_callback(cancel, checks)
            yield

    docs = settings.api_docs
    app = FastAPI(
        title="LLM gateway",
        lifespan=lifespan,
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
    )
    app.add_middleware(RequestContextMiddleware, max_body_bytes=settings.max_body_bytes)
    app.add_middleware(SecurityHeadersMiddleware)
    install_error_handlers(app)
    app.include_router(system.router)
    app.include_router(chat.router)
    app.include_router(admin.router)
    app.include_router(public.router)
    if settings.demo_key:
        app.mount("/sim", sim_app(), name="sim")
    mount_dashboard(app, UI_DIST)
    return app
