"""V4.2: LangGraph owns execution. SQLite task rows remain the authority for side effects."""
from concurrent.futures import FIRST_COMPLETED, wait
from pathlib import Path
from time import monotonic_ns
from typing import TypedDict

from langgraph.func import task as graph_task
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from core.v3.generation import GenerationError, RETRYABLE, public_issue
from core.v3.task_executor import TaskExecutor
from core.v4.config import MAX_WORKERS
from core.v4 import stages
from core.v4.acceptance import preflight
from core.v4.design_review import APPROVED_FILE, load_approved
from core.v4.integrity import check_outputs
from core.v4.delivery_pipeline import DeliveryPipeline
from core.v4.dependency_manager import validate_tasks
from core.v4.graph_checkpoint import ProjectSaver
from core.v4.model_limiter import LimitedModelRouter
from core.v4.run_control import RunJournal, StopWorkflow, boundary, observe
from core.v4.storage_manager import StorageManager
from core.v4.task_store import TaskStore


class ProjectState(TypedDict):
    # Never put requirements, model responses or the delivery report in checkpoints.
    route: str


def _checked_tasks(store, plan):
    tasks = store.get_tasks()
    validate_tasks(tasks)
    validate_tasks(plan['tasks'])
    approved = {t['id']: t for t in plan['tasks']}
    fields = ('role', 'title', 'description', 'dependencies', 'deliverables')
    if len(tasks) != len(approved) or any(
        t['id'] not in approved or any(t[k] != approved[t['id']][k] for k in fields) for t in tasks
    ):
        raise ValueError('任务数据库与已审批方案不一致')
    return tasks


def _dispatch(store, plan, requirement, router, limit, journal, retry_hints, scope=None):
    """Use LangGraph task futures, not an independent executor or a barrier per DAG level."""
    rows = store.get_tasks()
    done = {t['id'] for t in rows if t['status'] == 'completed'}
    by_id = {t['id']: t for t in rows}
    pending = {key: t for key, t in by_id.items() if t['status'] == 'pending' and (scope is None or key in scope)}
    # Probe with the interrupted request itself. Do not fan out speculative retries.
    probe = journal.resume_task if journal and journal.resume_task in pending else None
    inflight, ready_at = {}, {}
    request = None

    def execute(name):
        current = by_id[name]
        node = 'task:' + name
        if journal and journal.signal():
            return False
        StorageManager().check_ready()
        start = monotonic_ns()
        queued = (start - ready_at[name]) // 1_000_000
        if journal:
            journal.event(node, 'running', wait_ms=queued)
        print(f"[LangGraph] {name} {current['role']}", flush=True)
        try:
            # The executor performs the single atomic claim including dependency checks.
            with observe(journal, node):
                executor = TaskExecutor(store.root, store, router=router, create_only=True,
                                        previous_issue=retry_hints.get(name))
                success = executor.execute(current, plan, requirement)
        except StopWorkflow:
            if journal:
                journal.event(node, 'deferred', (monotonic_ns() - start) // 1_000_000, queued)
            return False
        except Exception as error:
            store.set_status(name, 'failed', error=str(error))
            success = False
        if journal:
            journal.event(node, 'completed' if success else 'failed',
                          (monotonic_ns() - start) // 1_000_000, queued)
        print(f'[任务结束] {name} success={success}', flush=True)
        return success

    while pending or inflight:
        request = request or (journal.signal() if journal else None)
        if not request:
            for name, current in list(pending.items()):
                if probe and name != probe:
                    continue
                if not done.issuperset(current['dependencies']):
                    continue
                ready_at.setdefault(name, monotonic_ns())
                if len(inflight) >= limit:
                    continue
                # Submit only ready work. Every completion frees a slot immediately.
                future = graph_task(execute, name='task_' + name)(name)
                inflight[future] = name
                del pending[name]
        if not inflight:
            break
        finished, _ = wait(inflight, return_when=FIRST_COMPLETED)
        for future in finished:
            name = inflight.pop(future)
            if future.result():
                done.add(name)
                if name == probe:
                    probe = None
            elif name == probe:
                return journal.signal() or 'summarize'
    return request or (journal.signal() if journal else None) or 'summarize'


def _run_graph(project_path, store, plan, requirement, *, deliver, router=None,
               max_workers=MAX_WORKERS, stage_callback=None, retry_failed=False,
               accept_existing=False, new_release=False, control=None, auto_thread=None):
    if type(max_workers) is not int or not 1 <= max_workers <= MAX_WORKERS:
        raise ValueError('非法并发数量')
    from core.v4.acceptance_planning import validate_review
    from core.v4 import repair_routing
    try:
        validate_review(plan, requirement)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError):
        return {'success': False, 'status': 'verification_incomplete', 'routing': repair_routing.handoff('mapping')}
    tasks = _checked_tasks(store, plan)
    if plan.get('design_review'):
        load_approved(project_path, plan)
    reviewed = {}
    conflict = check_outputs(store, tasks, review=reviewed if accept_existing else None)
    if conflict:
        return conflict

    journal = saver = split = None
    deferred = set()
    retry_hints = {}
    if deliver:
        from core.v4.assurance import PLAN, planned, read_plan
        from core.v4.workspace_manager import WorkspaceManager
        if planned(plan):
            root = Path(project_path).resolve()
            current = WorkspaceManager().hashes(root)
            if PLAN not in current or read_plan(root, current) != plan:
                raise ValueError('扩展验收与已批准规划不符')
        readiness = preflight(plan, requirement=requirement)
        can_reuse = not (new_release or accept_existing) and all(t['status'] == 'completed' for t in tasks)
        if planned(plan) and not (accept_existing or new_release or can_reuse):
            split = stages.schedule(plan, readiness)
            if split:
                from core.v4.requirement_gate import approved_text
                approved_text(root, current, expected=requirement)
                deferred = {k for group in split['groups'] for k in group['waiting']}
        if readiness['blockers'] and not can_reuse and not deferred:
            route = repair_routing.preflight(readiness)
            return {'success': False, 'status': ('verification_incomplete' if route['kind'] == 'planning'
                                                 else 'environment_unavailable'),
                    'acceptance': readiness, 'routing': route}
        saver = ProjectSaver(store)
        journal = RunJournal(store, plan, requirement, control, reviewed=reviewed,
                             new_release=new_release, accept_existing=accept_existing, auto_thread=auto_thread)
        if journal.auto_blockers:
            if not split or not set(journal.auto_blockers) <= stages.TERMINAL:
                raise RuntimeError('无法复核自动续跑的原终端范围')
            split['blockers'] = sorted(set(split['blockers']) | set(journal.auto_blockers))
            deferred.update(stages.restrict(plan, split))
        store.recover_interrupted()
        if retry_failed and auto_thread is None:
            # Validated completed nodes keep their hashes and attempt counts. Only reset
            # failed/blocked tasks; dependent tasks still require a successful parent.
            for task in tasks:
                if task['status'] == 'failed':
                    issue = public_issue(task['error'])
                    if issue['code'] in RETRYABLE:
                        retry_hints[task['id']] = GenerationError(issue['code'], issue['line'], issue['column'])
            store.retry_failed_tasks(deferred=deferred)
    if router is None:
        router = LimitedModelRouter()
    report = {}

    def dispatch(state: ProjectState):
        action = journal.signal('developing') if journal else None
        if action:
            return {'route': action}
        if stage_callback:
            stage_callback('developing')
        if not split:
            return {'route': _dispatch(store, plan, requirement, router, max_workers, journal, retry_hints)}
        for group in split['groups']:
            if group['id'] != 'base' and not group['waiting']:
                deferred.update(stages.restrict(plan, split))
            scope = set(group['tasks']) - deferred
            if not scope or all(t['status'] == 'completed' for t in store.get_tasks() if t['id'] in scope):
                continue
            journal.event('stage:' + group['id'], 'developing')
            action = _dispatch(store, plan, requirement, router, max_workers, journal, retry_hints, scope)
            if action != 'summarize':
                return {'route': action}
            if any(t['status'] != 'completed' for t in store.get_tasks() if t['id'] in scope):
                break
            journal.event('stage:' + group['id'], 'generated')
        return {'route': 'summarize'}

    def summarize(state: ProjectState):
        nonlocal report
        store.mark_blocked_tasks(deferred=deferred)
        current = _checked_tasks(store, plan)
        complete = [t for t in current if t['status'] == 'completed']
        conflict = check_outputs(store, complete, approved=reviewed)
        if deferred and not conflict and all(t['status'] == 'completed' or (
                t['id'] in deferred and t['status'] == 'pending') for t in current):
            return {'route': 'stage_check'}
        success = not conflict and len(complete) == len(tasks)
        report = conflict or {'success': success, 'status': 'generated' if success else 'generation_failed'}
        return {'route': 'verify' if deliver and success else END}

    def stage_check(state: ProjectState):
        nonlocal report
        from core.v4.stage_checks import check_base
        try:
            with observe(journal):
                boundary('verifying', 'stage:local')
                if stage_callback:
                    stage_callback('verifying')
                current = _checked_tasks(store, plan)
                verified = {}
                conflict = check_outputs(store, current, verified=verified)
                if conflict:
                    report = conflict
                    return {'route': END}
                check = check_base(store, journal, split, plan, requirement, verified)
                boundary()
                current = _checked_tasks(store, plan)
                conflict = check_outputs(store, current)
                outcome = check['status']
                status = {'failed': 'quality_failed', 'environment_unavailable': 'environment_unavailable'}.get(
                    outcome, 'stage_waiting')
                report = conflict or dict(status=status, success=False, stages=stages.summary(split, current, check),
                                          routing=repair_routing.handoff('test' if outcome == 'failed' else 'environment'))
        except StopWorkflow as stop:
            return {'route': stop.action}
        return {'route': END}

    def verify(state: ProjectState):
        nonlocal report
        verified = {}
        if plan.get('design_review'):
            verified[APPROVED_FILE] = plan['design_review']['file_sha256']
        current = _checked_tasks(store, plan)
        if any(t['status'] != 'completed' for t in current):
            return {'route': 'dispatch'}
        conflict = check_outputs(store, current, approved=reviewed, verified=verified)
        if conflict:
            report = conflict
            return {'route': END}
        options = {}
        if new_release:
            options['new_release'] = True
        if accept_existing:
            options['revalidate'] = True
        if readiness['blockers']:
            options['blockers'] = readiness
        try:
            with observe(journal):
                boundary('verifying')
                if stage_callback:
                    stage_callback('verifying')
                pipeline = DeliveryPipeline(expected_outputs=verified, approved_requirement=requirement,
                                            approved_plan=plan)
                report = pipeline.run(Path(project_path), **options)
        except StopWorkflow as stop:
            return {'route': stop.action}
        if report['success']:
            approved = {**reviewed, **report.pop('repair_hashes', {})}
            conflict = check_outputs(store, store.get_tasks(), approved=approved, save=True)
            if conflict:
                report = conflict
        return {'route': END}

    def hold(state: ProjectState):
        # A separate node means interrupt replay cannot re-run generator side effects.
        kind = journal.model_wait['reason'] + '_waiting' if journal.model_wait else 'pause'
        if interrupt({'kind': kind, 'thread_id': journal.thread}) != 'resume':
            raise RuntimeError('非法恢复指令')
        return {'route': 'dispatch'}

    def cancel(state: ProjectState):
        nonlocal report
        report = {'success': False, 'status': 'cancelled'}
        return {'route': END}

    graph = StateGraph(ProjectState)
    for name, fn in [('dispatch', dispatch), ('summarize', summarize), ('stage_check', stage_check), ('verify', verify),
                     ('pause', hold), ('cancel', cancel)]:
        graph.add_node(name, fn)
    graph.add_edge(START, 'dispatch')
    for node, routes in [('dispatch', ['summarize', 'pause', 'cancel']), ('summarize', ['verify', 'stage_check', END]),
                         ('stage_check', ['pause', 'cancel', END]),
                         ('verify', ['dispatch', 'pause', 'cancel', END])]:
        graph.add_conditional_edges(node, lambda s: s['route'], routes)
    graph.add_edge('pause', 'dispatch')
    graph.add_edge('cancel', END)
    app = graph.compile(checkpointer=saver)
    # One slot for the orchestration node; the number of actual tasks never exceeds max_workers.
    config = {'max_concurrency': max_workers + 1, 'recursion_limit': len(tasks) + 12}
    start = {'route': 'dispatch'}
    try:
        if journal:
            config['configurable'] = {'thread_id': journal.thread}
            if journal.reopening:
                previous = app.get_state(config)
                if previous.interrupts:
                    start = Command(resume='resume')
                elif auto_thread is not None:
                    raise RuntimeError('缺少原等待断点，禁止自动继续')
                elif previous.next in (('summarize',), ('verify',)) and all(
                        t['status'] == 'completed' for t in store.get_tasks()):
                    start = None
                # After a hard stop in a concurrent dispatch, never match positional
                # task writes to a differently ordered frontier. Re-enter from verified rows.
        output = app.invoke(start, config=config, **({'durability': 'sync'} if journal else {}))
        if output.get('__interrupt__'):
            report = {'success': False, 'status': 'paused'}
            if journal.model_wait and not journal.user_request():
                # In-flight siblings may still commit. A genuine concurrent failure
                # must never become eligible for an automatic retry.
                current = _checked_tasks(store, plan)
                conflict = check_outputs(store, current, approved=reviewed)
                if conflict:
                    report = conflict
                elif any(t['status'] not in ('pending', 'completed') for t in current):
                    report['status'] = 'generation_failed'
                else:
                    report.update(status=journal.model_wait['reason'] + '_waiting', wait=journal.model_wait)
        if not report:
            raise RuntimeError('工作流结束但缺少本轮验收结果')
    except BaseException:
        if journal:
            journal.finish('interrupted')
        raise
    if journal:
        status = journal.finish(report['status'], blockers=split['blockers'] if split else ())
        if status in ('cancelled', 'paused'):
            report = {'success': False, 'status': status}
        if split and 'stages' not in report and status not in ('cancelled', 'paused'):
            report['stages'] = stages.summary(split, store.get_tasks())
        report = {**report, 'thread_id': journal.thread}
    return report


def run_workflow(project_path, store, plan, requirement, router=None, *, max_workers=MAX_WORKERS):
    """Generation-only compatibility entry, no deployment or durable workflow control."""
    return _run_graph(project_path, store, plan, requirement, deliver=False,
                      router=router, max_workers=max_workers)['success']


def run_project(root, plan, requirement, *, retry_failed=False, stage_callback=None,
                accept_existing=False, new_release=False, control=None, auto_thread=None):
    """CLI and Worker call after approval while holding the project execution lock."""
    return _run_graph(root, TaskStore(root), plan, requirement, deliver=True,
                      retry_failed=retry_failed, stage_callback=stage_callback, control=control,
                      accept_existing=accept_existing, new_release=new_release, auto_thread=auto_thread)
