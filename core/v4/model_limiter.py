"""Shared V4 model admission. Worker/CLI execution is already serialized by GLOBAL_LOCK."""
import json
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from core.v4.run_control import StopWorkflow, boundary, model_start, register_wait
from core.v4.system_config import load_config
from providers.failures import ProviderFailure
from providers.planning_process import PlanningCancelled
from providers.model_router import ModelRouter

MODEL_CONFIG = Path(__file__).resolve().parents[2] / 'config/models_v3.json'
PROVIDERS = ('codex', 'openrouter')


class ModelPool:
    """Reserve global + vendor slots together, in FIFO order among eligible callers."""
    def __init__(self, config, *, clock=time.monotonic, cooldown=60):
        self._cv = threading.Condition()
        self._clock = clock
        self._cooldown = cooldown
        self._until = 0.0
        self._generation = 0
        self._waiting = []
        self._rows = {key: dict(active=0, completed=0, failed=0, peak=0, last_wait_ms=0,
                                rate_events=0) for key in ('global', *PROVIDERS)}
        self.configure(config)

    def configure(self, config):
        # A settings write and claiming work are mutually exclusive. Keep a rate penalty
        # across Worker polling cycles and changes to an unrelated setting.
        limits = {k: config[f'MODEL_{k.upper()}_LIMIT'] for k in self._rows}
        with self._cv:
            if self._waiting or self._rows['global']['active']:
                raise RuntimeError('模型队列非空，不能重新配置')
            for name, row in self._rows.items():
                limit = limits[name]
                penalized = name == 'codex' and ('limit' in row and
                            (row['effective'] < row['limit'] or self._until > 0))
                row.update(limit=limit, effective=min(row['effective'], limit) if penalized else limit)

    def snapshot(self):
        with self._cv:
            now = self._clock()
            result = {}
            for name, row in self._rows.items():
                starts = [start for vendor, start, _ in self._waiting if name in ('global', vendor)]
                result[name] = dict(row, queued=len(starts),
                                    oldest_wait_ms=max(0, int((now - starts[0]) * 1000)) if starts else 0,
                                    cooldown_ms=max(0, int((self._until - now) * 1000)) if name == 'codex' else 0)
            return result

    def _next(self, now):
        total = self._rows['global']
        if total['active'] >= total['limit']:
            return None
        for ticket in self._waiting:
            provider = ticket[0]
            row = self._rows[provider]
            if provider == 'codex' and now < self._until:
                continue
            if row['active'] < row['effective']:
                return ticket
        return None

    def _admit(self, provider):
        ticket = (provider, self._clock(), object())
        with self._cv:
            self._waiting.append(ticket)
        try:
            while True:
                # Never hold the lock during SQLite checks. Waiting work must be able
                # to pause even when the vendor is cooling down or all slots are busy.
                boundary()
                with self._cv:
                    now = self._clock()
                    if self._next(now) is ticket:
                        self._waiting.remove(ticket)
                        waited = max(0, int((now - ticket[1]) * 1000))
                        for row in (self._rows['global'], self._rows[provider]):
                            row['active'] += 1
                            row['peak'] = max(row['peak'], row['active'])
                            row['last_wait_ms'] = waited
                        self._cv.notify_all()
                        return waited, self._generation
                    self._cv.wait(timeout=0.25)
        except BaseException:
            with self._cv:
                if ticket in self._waiting:
                    self._waiting.remove(ticket)
                    self._cv.notify_all()
            raise

    @contextmanager
    def slot(self, provider):
        if provider not in PROVIDERS:
            raise ValueError('未知模型供应商')
        waited, generation = self._admit(provider)
        outcome, rate = 'failed', None
        try:
            yield waited
            outcome = 'completed'
        except (StopWorkflow, PlanningCancelled):
            outcome = None
            raise
        except ProviderFailure as exc:
            register_wait(exc)
            # A 429 classified as exhausted quota is not a transient rate signal.
            if exc.code == 'provider_rate':
                rate = exc
            raise
        finally:
            with self._cv:
                row = self._rows[provider]
                for r in (self._rows['global'], row):
                    r['active'] -= 1
                    if outcome:
                        r[outcome] += 1
                    if rate is not None:
                        r['rate_events'] += 1
                if provider == 'codex':
                    if rate is not None:
                        self._generation += 1
                        row['effective'] = 1
                        delay = max(self._cooldown, rate.retry_after)
                        self._until = max(self._until, self._clock() + delay)
                    elif outcome == 'completed' and generation == self._generation and (
                            self._until or row['effective'] < row['limit']):
                        # Only a fresh successful probe may lift the penalty. An older
                        # in-flight response cannot release a newer rate-limit window.
                        self._generation += 1
                        self._until = 0.0
                        row['effective'] = min(row['limit'], row['effective'] + 1)
                self._cv.notify_all()


POOL = ModelPool(load_config())


class LimitedModelRouter:
    def __init__(self, router=None, *, pool=None):
        self.router = router if router is not None else ModelRouter()
        self.pool = POOL if pool is None else pool

    def invoke(self, role, prompt):
        config = json.loads(MODEL_CONFIG.read_text(encoding='utf-8'))[role]
        provider = config['provider']
        with self.pool.slot(provider) as waited:
            model_start(provider, config.get('model', ''), waited)
            return self.router.invoke(role, prompt)

    def status(self):
        state = self.pool.snapshot()['global']
        return {key: state[key] for key in ('active', 'peak', 'completed', 'failed')}
