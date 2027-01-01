"""Operations: every read and write declared once with ``@operation``.

A ``query`` lives in an app's ``queries.py`` (or a module of its ``queries/`` package) and runs in a ``READ ONLY``
transaction with a local ``statement_timeout``; a ``command`` lives in ``services.py`` (or ``services/``) and runs in
its own transaction. The
ninja route, the live subscription, the assistant and the API keys all call the same
``Operation``, which checks the permission, opens the transaction, validates the output and, for a
command, hands the names of the events it recorded to ``notify_hook`` after the COMMIT.

The transaction opens on ``default`` unless the project names a hook in ``LIVE["operation_database"]``: a dotted
path to ``(operation, context) -> context manager`` that yields the alias to use (the Hub: the hub of
``use_hub``, ``base.tenancy.context.operation_database``). ``READ ONLY``, ``statement_timeout`` and the
notification after the COMMIT follow that alias's transaction; the notification still goes to the control database.
What a ``services.py`` wraps in a savepoint goes through :func:`atomic`, never a bare ``transaction.atomic()`` (whose
alias is ``default``): it opens on :func:`current_alias`, the project's ``LIVE["current_database"]`` (the Hub: the
active ``use_hub``'s alias, ``base.tenancy.context.current_alias``), else the running operation's, else ``default``.

``LIVE["after_command"]`` names what a project does when a command has run: ``(operation, context, data)``, inside the
command's own transaction, once its body has answered and before its COMMIT. What it writes, and the events it records,
are applied and notified with the command; what it raises rolls it back. It opens no transaction around the command's, so
a cut of the database means what it always did.

An operation declared ``database=False`` touches no database: what waits on the network (another service's answer)
runs with no transaction open, so the wait holds no connection. It keeps the permission, the project's hook and the
validated output; a query to any database inside it, an event or an ``on_commit`` is a ``LiveMisuse``.

A project that asks for it (``LIVE["database_cut"]``, ``live.database_cut``) gets a cut of the database as a
``DatabaseCut``, 503, instead of the driver's error: the outermost operation says whether it may run again, by how far its
transaction got. ``repeatable=True`` is a command's own word that a try the database rolled back left nothing behind.

What a screen does, the assistant does too: an operation with a route or a live query and a permission of an app is its
tool without saying ``ai=``, told by its docstring. ``ai=AI(description=…, risk="normal"|"high")`` says it better, or
makes a tool of what has no screen; ``ai=Hidden(reason=…)`` keeps it out, for one of a closed list of reasons. ``INTERNAL``
and a ``dict`` are the declarations before, read by ``Operation.ai_spec()`` until no app writes them. A tool may say
what a person would type to ask for it (``asks``, by language): the selection of tools weighs it (``live.E020``).

``confirm=Confirm(…)`` says its risk and the reads before the yes without ``ai=``, and ``not_for_models="<reason>"``, why no
model is offered it.
"""

import inspect
import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, ContextDecorator, ExitStack, contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import cache, partial
from typing import Any, Literal, TypeVar

import pydantic
from django.conf import settings
from django.db import DEFAULT_DB_ALIAS, Error, connections, transaction
from django.utils.module_loading import import_string
from ninja import Schema

from live import sensitive
from live.confirm import Confirm, confirm_in, refuse_twice, risk_said
from live.context import OperationContext, Scope
from live.database_cut import COMMITTING, CONNECTING, RUNNING, DatabaseCut, command_ended, command_started, is_cut
from live.errors import LiveMisuse
from live.hidden import INTERNAL, Hidden, Internal, Reason
from live.permissions import refusal
from live.screens import on_screen

Kind = Literal["query", "command"]
NAME_RE = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")
QUERY_STATEMENT_TIMEOUT = "5s"
# Where an operation of each kind is declared: the app's services or queries, a file (``<app>.services``) or a module
# of that package (``<app>.services.<module>``). One level only: live.E021 checks the package's own modules.
DOORS: dict[str, str] = {"query": "queries", "command": "services"}

F = TypeVar("F", bound=Callable[..., Any])


class UnknownOperation(LiveMisuse):
    """No operation is registered under that name."""


# Called after the COMMIT of a command with the event names it recorded; LiveConfig.ready() wires
# it to live.outbox.notify.
notify_hook: Callable[[Scope, list[str]], None] | None = None

current_operation: ContextVar[Operation | None] = ContextVar("live_current_operation", default=None)
_pending_events: ContextVar[list[str] | None] = ContextVar("live_pending_events", default=None)
#: The alias the running operation's transaction is open on (``on_commit``).
_operation_alias: ContextVar[str | None] = ContextVar("live_operation_alias", default=None)


#: The words a ``dict`` declaration starts with to say it is no tool (the Hub's before ``INTERNAL`` existed).
NOT_A_TOOL = ("Not an assistant tool", "System only")
#: The risks of a tool: ``normal`` asks a click on its card, ``high`` to type a word (or how many records it touches).
RISKS = ("normal", "high")
#: The languages every tool of an app listed in ``LIVE_ASSISTANT_ASKS_REQUIRED`` says its asks in (``live.E020``).
ASK_LANGUAGES = ("en", "es")
#: The distinct asks such a tool says at least in each of them, and the length of one at most.
MIN_ASKS = 2
MAX_ASK_CHARS = 120


@dataclass(frozen=True)
class AI:
    """An assistant tool: what it does, told to the model in English (``description``); its ``risk`` (``RISKS``); for a
    dangerous write, the read of its own app that shows what it will do on its card (``preview``:
    ``{"operation": <a query>, "fields": [<data of its answer>]}``); what a person would type to the chat to ask
    for it, by language (``asks``: ``{"es": ("créame un producto", …), "en": (…)}``), natural and ambiguous as people
    say it, never its name; and the actions it does that its name does not say (``does``, of
    ``live.assistant.vocabulary.VERBS``: a tax rule is never changed, so creating it is what sets a rate)."""

    description: str
    risk: Literal["normal", "high"] = "normal"
    preview: dict | None = None
    asks: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    does: tuple[str, ...] = ()


@dataclass(eq=False)
class Operation:
    name: str
    kind: Kind
    permission: str | None
    input: type[Schema]
    output: type[Schema]
    expose_api: bool
    #: ``None``: a tool if it opens by default (``ai_spec()``).
    ai: AI | Hidden | Internal | dict | None
    fn: Callable[[OperationContext, Schema], Any]
    #: ``False``: it touches no database and runs with no transaction open (what waits on the network).
    database: bool = True
    #: A command that touches nothing but its database: a cut before its COMMIT may run it again (``live.database_cut``).
    repeatable: bool = False
    #: ``None``: what its ``ai=`` says of it, if anything (``confirmation``).
    confirm: Confirm | None = None
    #: Why no model is offered it (``live.hidden.REASONS``).
    not_for_models: Reason | None = None

    @property
    def confirmation(self) -> Confirm:
        """What is settled before it runs on a person's yes, wherever it says it."""
        return confirm_in(self.ai) if self.confirm is None else self.confirm

    @property
    def app_label(self) -> str:
        return self.name.split(".", 1)[0]

    @property
    def opens_by_default(self) -> bool:
        """Whether it is a tool without saying so: a person may be given its permission and a screen uses it."""
        from live.meta import declared_permissions

        return self.permission in declared_permissions() and on_screen(self.name)

    def ai_spec(self) -> AI | Hidden | Internal | None:
        """What it is to the assistant: as ``ai=`` declares it; without one, the tool its docstring's first paragraph
        describes if it opens by default, else ``None``. A ``dict`` is ``INTERNAL`` without a description, when it says
        it is no tool (``NOT_A_TOOL``) or on what only the platform runs (a permission no app declares), else the tool
        it describes."""
        if self.not_for_models is not None:
            return Hidden(self.not_for_models, self.confirmation.risk)
        if isinstance(self.ai, dict):
            return self._told_by(self.ai)
        if self.ai is None and self.opens_by_default:
            said = (inspect.getdoc(self.fn) or "").partition("\n\n")[0]
            return AI(" ".join(said.split()), self.confirmation.risk, self.confirmation.preview)
        return self.ai if isinstance(self.ai, AI | Hidden | Internal) else None

    def _told_by(self, declared: dict) -> AI | Internal:
        from live.meta import declared_permissions

        description = str(declared.get("description", "")).strip()
        if not description or description.startswith(NOT_A_TOOL) or self.permission not in declared_permissions():
            return INTERNAL
        confirm, does = self.confirmation, tuple(declared.get("does") or ())
        return AI(description, risk_said(confirm), confirm.preview, declared.get("asks") or {}, does)

    def __call__(self, ctx: OperationContext, data: Schema) -> Schema:
        self._authorize(ctx, data)
        if not self.database:
            return self._without_database(ctx, data)
        # An operation inside another, or inside someone's transaction, leaves a cut to the one that owns the transaction.
        outermost = owns_transaction = current_operation.get() is None
        stage = CONNECTING
        operation_token = current_operation.set(self)
        events_token = _pending_events.set([])
        try:
            with _database(self, ctx) as alias:
                owns_transaction = owns_transaction and not transaction.get_connection(alias).in_atomic_block
                with transaction.atomic(using=alias):
                    stage = RUNNING
                    alias_token = _operation_alias.set(alias)
                    try:
                        if self.kind == "query":
                            with transaction.get_connection(alias).cursor() as cursor:
                                cursor.execute("SET TRANSACTION READ ONLY")
                                cursor.execute(f"SET LOCAL statement_timeout = '{QUERY_STATEMENT_TIMEOUT}'")
                        else:
                            command_started(owner=owns_transaction, foreign=outermost and not owns_transaction)
                        result = self._answer(ctx, self.fn(ctx, data))
                        if self.kind == "query":
                            # A query never commits. Nested in another transaction it runs in a savepoint:
                            # Postgres restores READ ONLY when the savepoint ends, but SET LOCAL
                            # statement_timeout would outlive a released savepoint; rolling it back undoes it.
                            transaction.set_rollback(True, using=alias)
                        else:
                            _after_command(self, ctx, data)
                            names = list(_pending_events.get())
                            if names:
                                transaction.on_commit(partial(_notify, ctx.scope, names), using=alias, robust=True)
                    finally:
                        _operation_alias.reset(alias_token)
                    stage = COMMITTING
        except Error as exc:
            if not owns_transaction or not is_cut(exc):
                raise
            repeatable = self._may_repeat_after(stage)
            if repeatable and stage == RUNNING and self.kind == "command":
                command_ended(applied=False)
            raise DatabaseCut(repeatable=repeatable) from exc
        finally:
            _pending_events.reset(events_token)
            current_operation.reset(operation_token)
        if self.kind == "command" and owns_transaction:
            command_ended(applied=True)
        return result

    def _authorize(self, ctx: OperationContext, data: Schema) -> None:
        """Refuse ``ctx`` an operation whose permission it lacks, or an input that fills a field marked with one it
        lacks (``live.sensitive``)."""
        missing = self.permission if not ctx.has(self.permission) else sensitive.unpermitted(ctx, data)
        if missing is not None:
            # Worded now, in the caller's language (the request's, or the live stream's).
            raise refusal(missing)

    def _answer(self, ctx: OperationContext, result: Any) -> Schema:
        """The validated output, as ``ctx`` may see it: each field marked with a permission it lacks, null."""
        return sensitive.hidden(ctx, self._validated(result))

    def _may_repeat_after(self, stage: str) -> bool:
        """Whether a cut at ``stage`` of its transaction leaves this operation free to run again. A read, always; a
        command, if its body never ran, or if it says so and the COMMIT was not sent: once it was, nobody can know."""
        if self.kind == "query" or stage == CONNECTING:
            return True
        return self.repeatable and stage == RUNNING

    def _without_database(self, ctx: OperationContext, data: Schema) -> Schema:
        outermost = current_operation.get() is None
        operation_token = current_operation.set(self)
        events_token = _pending_events.set(None)
        alias_token = _operation_alias.set(None)
        try:
            with _database(self, ctx), _no_queries(self):
                if self.kind == "command":
                    # What it does on the network, no transaction undoes.
                    command_started(owner=outermost)
                result = self._answer(ctx, self.fn(ctx, data))
            if self.kind == "command" and outermost:
                command_ended(applied=True)
            return result
        finally:
            _operation_alias.reset(alias_token)
            _pending_events.reset(events_token)
            current_operation.reset(operation_token)

    def _validated(self, result: Any) -> Schema:
        if isinstance(result, self.output):
            return result
        try:
            return self.output.model_validate(result)
        except pydantic.ValidationError as exc:
            raise LiveMisuse(f"{self.name} returned an output that is not a valid {self.output.__name__}: {exc}") from exc


registry: dict[str, Operation] = {}


def _in_door(module: str, door: str) -> bool:
    """Whether ``module`` is ``<app>.<door>`` or ``<app>.<door>.<module>``."""
    parts = module.split(".")
    return (len(parts) >= 2 and parts[-1] == door) or (len(parts) >= 3 and parts[-2] == door)


def _declaration(op: Operation) -> tuple:
    said = (op.ai, op.confirm, op.not_for_models, op.database, op.repeatable)
    return (op.fn, op.kind, op.permission, op.input, op.output, op.expose_api, *said)


def operation(  # noqa: PLR0913
    name: str,
    *,
    kind: Kind,
    permission: str | None,
    input: type[Schema],
    output: type[Schema],
    expose_api: bool = False,
    ai: AI | Hidden | Internal | dict | None = None,
    database: bool = True,
    repeatable: bool = False,
    confirm: Confirm | None = None,
    not_for_models: Reason | None = None,
) -> Callable[[F], Operation]:
    """Declare and register an operation; misdeclarations fail at import time.

    ``database=False``: the operation touches no database and runs with no transaction open (it waits on the network).
    ``repeatable=True``: a command that touches nothing but its database, so a try the database rolled back left nothing
    behind and a cut before its COMMIT may run it again. Never one that charges, numbers or calls a third party in its
    body: without it, it just answers 503 (``live.database_cut``).
    """
    if not NAME_RE.match(name):
        raise LiveMisuse(f"Operation name {name!r} must be <app>.<entity>.<action> (lowercase snake_case).")
    if kind not in DOORS:
        raise LiveMisuse(f"Operation {name!r}: kind must be 'query' or 'command', not {kind!r}.")
    for role, schema in (("input", input), ("output", output)):
        if not (isinstance(schema, type) and issubclass(schema, Schema)):
            raise LiveMisuse(f"Operation {name!r}: {role} must be a ninja Schema class, not {schema!r}.")
    if repeatable and (kind != "command" or not database):
        raise LiveMisuse(f"Operation {name!r}: repeatable is the word of a command that uses its database.")
    refuse_twice(name, ai, confirm, not_for_models)

    def register(fn: F) -> Operation:
        door = DOORS[kind]
        if not _in_door(fn.__module__, door):
            raise LiveMisuse(
                f"Operation {name!r}: a {kind} must be declared in {door}.py or in a module of a {door}/ package,"
                f" not in {fn.__module__}."
            )
        declared = Operation(
            name=name,
            kind=kind,
            permission=permission,
            input=input,
            output=output,
            expose_api=expose_api,
            ai=ai,
            fn=fn,
            database=database,
            repeatable=repeatable,
            confirm=confirm,
            not_for_models=not_for_models,
        )
        existing = registry.get(name)
        if existing is not None:
            # The same function with the same declaration is the same operation registered again.
            if _declaration(existing) == _declaration(declared):
                return existing
            raise LiveMisuse(f"Operation {name!r} is already declared in {existing.fn.__module__}.")
        registry[name] = declared
        return declared

    return register


def get(name: str) -> Operation:
    try:
        return registry[name]
    except KeyError:
        raise UnknownOperation(f"Unknown operation {name!r}.") from None


def clear_registry() -> None:
    """Forget every operation (tests only)."""
    registry.clear()


def pending_events() -> list[str]:
    """Event names recorded so far by the running operation (a copy; empty outside one)."""
    return list(_pending_events.get() or [])


def on_commit(fn: Callable[[], Any], *, robust: bool = True) -> None:
    """Run ``fn`` after the COMMIT of the running operation's transaction, on that transaction's alias.

    What a ``services.py`` calls instead of ``transaction.on_commit``: with ``LIVE["operation_database"]`` the
    operation's transaction is not on ``default`` (in the Hub: the hub's database), and a callback registered
    there would run at once, before the COMMIT, and also after a rollback. ``robust``: a callback that raises is
    logged and the others still run. Outside an operation it is a misuse.
    """
    running = current_operation.get()
    if running is not None and not running.database:
        raise LiveMisuse(f"{running.name} touches no database (database=False): it has no COMMIT to run on_commit after.")
    alias = _operation_alias.get()
    if alias is None:
        raise LiveMisuse("on_commit runs inside an operation, after the COMMIT of its transaction.")
    transaction.on_commit(fn, using=alias, robust=robust)


def current_alias() -> str:
    """The alias the code running now works on: where :func:`atomic` opens.

    The project's ``LIVE["current_database"]`` (a dotted path to a callable with no arguments) says it when it names one
    (the Hub: the active ``use_hub``'s alias, ``HubContextMissing`` without a context, never a guess): inside an
    operation that is the alias its transaction is open on, or the one of a context entered inside it. Without it, the
    running operation's alias, else ``default`` (the SaaS, with no tenancy). An operation declared ``database=False``
    has none: a misuse.
    """
    running = current_operation.get()
    if running is not None and not running.database:
        raise LiveMisuse(
            f"{running.name} touches no database (database=False): it has no transaction to open atomic() in."
        )
    path = getattr(settings, "LIVE", {}).get("current_database")
    if path:
        return _load_hook(path, "current_database")()
    return _operation_alias.get() or DEFAULT_DB_ALIAS


class _Atomic(ContextDecorator):
    """``transaction.atomic`` on :func:`current_alias`, read when the block is entered (a decorator's, at each call)."""

    def __init__(self, savepoint: bool, durable: bool) -> None:
        self.savepoint, self.durable = savepoint, durable
        self._blocks: list[transaction.Atomic] = []

    def _recreate_cm(self) -> Self:
        # Each call of a decorated function enters a block of its own: a recursive or concurrent one shares nothing.
        return type(self)(self.savepoint, self.durable)

    def __enter__(self) -> None:
        block = transaction.atomic(using=current_alias(), savepoint=self.savepoint, durable=self.durable)
        block.__enter__()
        self._blocks.append(block)

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self._blocks.pop().__exit__(exc_type, exc_value, traceback)


def atomic(func: Callable[..., Any] | None = None, /, *, savepoint: bool = True, durable: bool = False) -> Any:
    """``transaction.atomic`` on the alias the code running now works on (:func:`current_alias`), never ``default`` by
    omission: what a ``services.py`` writes instead of a bare ``transaction.atomic()``.

    Inside an operation it is a savepoint of the operation's own transaction, so ``try: with atomic(): create…
    except IntegrityError:`` rolls back to it and the operation goes on writing; a bare ``transaction.atomic()``
    opens another transaction on ``default`` when the operation's is elsewhere (in the Hub: the hub's database),
    and the error aborts the operation's. As Django's, a context manager or a decorator (``@atomic``, ``@atomic(...)``);
    ``savepoint`` and ``durable`` are Django's. It takes no alias.
    """
    if func is None:
        return _Atomic(savepoint, durable)
    if not callable(func):
        raise LiveMisuse(f"atomic() takes no alias ({func!r}): it opens on current_alias().")
    return _Atomic(savepoint, durable)(func)


def add_pending_event(name: str) -> None:
    """Record an event name to notify after the COMMIT of the running command (deduplicated)."""
    operation = current_operation.get()
    if operation is not None and not operation.database:
        raise LiveMisuse(f"{operation.name} touches no database (database=False): it records no event {name!r}.")
    names = _pending_events.get()
    if operation is None or operation.kind != "command" or names is None:
        raise LiveMisuse(f"Event {name!r} can only be recorded inside a command operation.")
    if name not in names:
        names.append(name)


def _database(op: Operation, ctx: OperationContext) -> AbstractContextManager[str]:
    """The project's ``LIVE["operation_database"]`` for ``op`` in ``ctx``, or ``default`` without one."""
    path = getattr(settings, "LIVE", {}).get("operation_database")
    if not path:
        return nullcontext(DEFAULT_DB_ALIAS)
    return _load_hook(path, "operation_database")(op, ctx)


def _after_command(op: Operation, ctx: OperationContext, data: Schema) -> None:
    """The project's ``LIVE["after_command"]``, inside ``op``'s own transaction, before its COMMIT; nothing without one."""
    path = getattr(settings, "LIVE", {}).get("after_command")
    if path:
        _load_hook(path, "after_command")(op, ctx, data)


@contextmanager
def _no_queries(op: Operation) -> Iterator[None]:
    """While ``op`` runs, a query to any database is refused: it was declared ``database=False``."""

    def refuse(execute, sql, params, many, context):
        raise LiveMisuse(f"{op.name} touches no database (database=False), but it ran: {str(sql)[:80]!r}.")

    with ExitStack() as stack:
        for connection in connections.all(initialized_only=False):
            stack.enter_context(connection.execute_wrapper(refuse))
        yield


@cache
def _load_hook(path: str, key: str) -> Callable[..., Any]:
    """The callable ``settings.LIVE[key]`` names (``operation_database``, ``current_database``, ``after_command``)."""
    try:
        return import_string(path)
    except ImportError as exc:
        raise LiveMisuse(f'settings.LIVE["{key}"] = {path!r} cannot be imported: {exc}') from exc


def _notify(scope: Scope, names: list[str]) -> None:
    if notify_hook is not None:
        notify_hook(scope, names)
