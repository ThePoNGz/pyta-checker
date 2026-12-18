import atexit
import json
import os
import shutil
import sys
import tempfile
import time
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import pytest
import pytest_lsp
from lsprotocol import types
from pytest_lsp import ClientServerConfig, LanguageClient

from .conftest import FIXTURES


@pytest_lsp.fixture(config=ClientServerConfig(server_command=[sys.executable, "-m", "pyta_lsp"]))
async def client(lsp_client: LanguageClient) -> AsyncGenerator[None, None]:
    result = await lsp_client.initialize_session(
        types.InitializeParams(
            capabilities=types.ClientCapabilities(),
            root_uri=FIXTURES.as_uri(),
            initialization_options={"runOnOpen": True, "runOnSave": True, "configPath": ""},
        )
    )
    lsp_client.server_capabilities = result.capabilities  # type: ignore[attr-defined]
    yield
    await lsp_client.shutdown_session()


@pytest_lsp.fixture(config=ClientServerConfig(server_command=[sys.executable, "-m", "pyta_lsp"]))
async def quiet_client(lsp_client: LanguageClient) -> AsyncGenerator[None, None]:
    await lsp_client.initialize_session(
        types.InitializeParams(
            capabilities=types.ClientCapabilities(),
            root_uri=FIXTURES.as_uri(),
            initialization_options={"runOnOpen": False, "runOnSave": True, "configPath": ""},
        )
    )
    yield
    await lsp_client.shutdown_session()


STATUS_NOTIFICATION = "pyta/status"


@pytest_lsp.fixture(config=ClientServerConfig(server_command=[sys.executable, "-m", "pyta_lsp"]))
async def status_client(lsp_client: LanguageClient) -> AsyncGenerator[None, None]:
    await lsp_client.initialize_session(
        types.InitializeParams(
            capabilities=types.ClientCapabilities(),
            root_uri=FIXTURES.as_uri(),
            initialization_options={
                "runOnOpen": True,
                "runOnSave": True,
                "configPath": "",
                "statusNotifications": True,
            },
        )
    )
    yield
    await lsp_client.shutdown_session()


def _launcher() -> str:
    """The -c line the Zed extension starts the server with, from scripts/bundle.py."""
    import importlib.util

    script = Path(__file__).resolve().parents[2] / "scripts" / "bundle.py"
    spec = importlib.util.spec_from_file_location("bundle", script)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module.SERVER_LAUNCHER


def _client_started_in_a_shadowing_directory(
    names: tuple[str, ...] = ("json.py",), root_on_pythonpath: bool = False
) -> LanguageClient:
    """A client whose server starts from a directory holding files named after stdlib modules.

    Zed starts language servers at the project root, and nothing stops a
    student from keeping a file named after a standard library module there.
    With root_on_pythonpath the same directory also arrives through PYTHONPATH,
    which the runner subprocess inherits untouched, as it would from the shell.
    """
    client = pytest_lsp.make_test_lsp_client()
    root = Path(tempfile.mkdtemp(prefix="pyta-lsp-shadow-"))
    atexit.register(shutil.rmtree, root, ignore_errors=True)
    for name in names:
        (root / name).write_text(f"raise RuntimeError('the project {name} was imported')\n", encoding="utf-8")
    start_io = client.start_io

    async def start_io_in_root(cmd: str, *args, **kwargs) -> None:
        if root_on_pythonpath:
            env = dict(kwargs.get("env") or os.environ)
            env["PYTHONPATH"] = os.pathsep.join(filter(None, [env.get("PYTHONPATH"), str(root)]))
            kwargs["env"] = env
        await start_io(cmd, *args, cwd=str(root), **kwargs)

    client.start_io = start_io_in_root  # type: ignore[method-assign]
    client.server_root = root  # type: ignore[attr-defined]
    return client


@pytest_lsp.fixture(
    config=ClientServerConfig(
        server_command=[sys.executable, "-m", "pyta_lsp"],
        client_factory=_client_started_in_a_shadowing_directory,
        server_env={**os.environ, "PYTHONSAFEPATH": "1", "PYTHONUTF8": "1"},
    )
)
async def shadowed_client(lsp_client: LanguageClient) -> AsyncGenerator[None, None]:
    await lsp_client.initialize_session(
        types.InitializeParams(
            capabilities=types.ClientCapabilities(),
            root_uri=FIXTURES.as_uri(),
            initialization_options={"runOnOpen": True, "runOnSave": True, "configPath": ""},
        )
    )
    yield
    await lsp_client.shutdown_session()


def _client_in_a_root_full_of_stdlib_names() -> LanguageClient:
    return _client_started_in_a_shadowing_directory(("types.py", "operator.py", "json.py"))


def _client_with_the_root_on_pythonpath() -> LanguageClient:
    return _client_started_in_a_shadowing_directory((), root_on_pythonpath=True)


# No PYTHONSAFEPATH here on purpose: the launcher has to hold up without it.
@pytest_lsp.fixture(
    config=ClientServerConfig(
        server_command=[sys.executable, "-c", _launcher()],
        client_factory=_client_in_a_root_full_of_stdlib_names,
        server_env={k: v for k, v in os.environ.items() if k != "PYTHONSAFEPATH"} | {"PYTHONUTF8": "1"},
    )
)
async def launched_client(lsp_client: LanguageClient) -> AsyncGenerator[None, None]:
    await lsp_client.initialize_session(
        types.InitializeParams(
            capabilities=types.ClientCapabilities(),
            root_uri=FIXTURES.as_uri(),
            initialization_options={"runOnOpen": True, "runOnSave": True, "configPath": ""},
        )
    )
    yield
    await lsp_client.shutdown_session()


@pytest_lsp.fixture(
    config=ClientServerConfig(
        server_command=[sys.executable, "-c", _launcher()],
        client_factory=_client_with_the_root_on_pythonpath,
        server_env={**os.environ, "PYTHONSAFEPATH": "1", "PYTHONUTF8": "1"},
    )
)
async def pythonpath_client(lsp_client: LanguageClient) -> AsyncGenerator[None, None]:
    await lsp_client.initialize_session(
        types.InitializeParams(
            capabilities=types.ClientCapabilities(),
            root_uri=FIXTURES.as_uri(),
            initialization_options={"runOnOpen": True, "runOnSave": True, "configPath": ""},
        )
    )
    yield
    await lsp_client.shutdown_session()


def _open(client: LanguageClient, name: str) -> str:
    path = FIXTURES / name
    uri = path.as_uri()
    client.text_document_did_open(
        types.DidOpenTextDocumentParams(
            text_document=types.TextDocumentItem(
                uri=uri, language_id="python", version=1, text=path.read_text(encoding="utf-8")
            )
        )
    )
    return uri


async def test_open_publishes_diagnostics_honoring_embedded_config(client: LanguageClient) -> None:
    uri = _open(client, "course_style.py")
    await client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)
    diagnostics = client.diagnostics[uri]
    codes = {d.code for d in diagnostics}
    assert "E9989" in codes
    assert "E9999" not in codes
    assert all(d.source == "PythonTA" for d in diagnostics)
    pep8 = next(d for d in diagnostics if d.code == "E9989")
    assert pep8.range.start == types.Position(line=11, character=9)
    assert pep8.range.end == types.Position(line=11, character=len("    total=0"))
    assert pep8.code_description is not None
    assert pep8.code_description.href.endswith("#e9989")


async def test_the_server_checks_from_a_project_root_that_shadows_the_stdlib(
    shadowed_client: LanguageClient,
) -> None:
    # The VS Code client starts the server inside the extension folder. Zed starts
    # it at the project root, so nothing here may depend on the old cwd, and a
    # json.py at that root must not be the json the server or the runner imports.
    from pyta_lsp.diagnostics import FAILURE_CODE

    root = shadowed_client.server_root  # type: ignore[attr-defined]
    assert (root / "json.py").is_file()

    uri = _open(shadowed_client, "course_style.py")
    await shadowed_client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)

    codes = {d.code for d in shadowed_client.diagnostics[uri]}
    assert FAILURE_CODE not in codes, [d.message for d in shadowed_client.diagnostics[uri]]
    assert "E9989" in codes


async def test_the_launcher_checks_from_a_root_full_of_stdlib_names(
    launched_client: LanguageClient,
) -> None:
    # The Zed extension starts the server with the -c launcher in the project root.
    # types.py and operator.py are imported by runpy before __main__ could strip
    # anything, so only a launcher that clears the path first survives them.
    from pyta_lsp.diagnostics import FAILURE_CODE

    root = launched_client.server_root  # type: ignore[attr-defined]
    assert (root / "types.py").is_file()

    uri = _open(launched_client, "course_style.py")
    await launched_client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)

    codes = {d.code for d in launched_client.diagnostics[uri]}
    assert FAILURE_CODE not in codes, [d.message for d in launched_client.diagnostics[uri]]
    assert "E9989" in codes


async def test_pythonpath_is_passed_through_to_the_check_untouched(
    pythonpath_client: LanguageClient,
) -> None:
    # export PYTHONPATH=$PWD is common course advice, so a file in a subfolder
    # imports a package at the root through it. The server passes PYTHONPATH on
    # to the runner exactly as the students own python would see it.
    from pyta_lsp.diagnostics import FAILURE_CODE

    launched_client = pythonpath_client
    root = launched_client.server_root  # type: ignore[attr-defined]
    (root / "mypkg").mkdir()
    (root / "mypkg" / "__init__.py").write_text(
        '"""Pkg."""\n\n\ndef f() -> int:\n    """Doc."""\n    return 1\n', encoding="utf-8"
    )
    (root / "sub").mkdir()
    source = '"""Use."""\nfrom mypkg import f\n\nX = f()\n'
    target = root / "sub" / "use.py"
    target.write_text(source, encoding="utf-8")
    uri = target.as_uri()

    launched_client.text_document_did_open(
        types.DidOpenTextDocumentParams(
            text_document=types.TextDocumentItem(
                uri=uri, language_id="python", version=1, text=source
            )
        )
    )
    await launched_client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)

    codes = {d.code for d in launched_client.diagnostics[uri]}
    assert FAILURE_CODE not in codes, [d.message for d in launched_client.diagnostics[uri]]
    assert "E0401" not in codes, codes


async def test_close_clears_diagnostics(client: LanguageClient) -> None:
    uri = _open(client, "no_config.py")
    await client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)
    assert client.diagnostics[uri]
    client.text_document_did_close(
        types.DidCloseTextDocumentParams(text_document=types.TextDocumentIdentifier(uri=uri))
    )
    await client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)
    assert list(client.diagnostics[uri]) == []


async def test_syntax_error_is_reported(client: LanguageClient) -> None:
    uri = _open(client, "syntax_error.py")
    await client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)
    codes = [d.code for d in client.diagnostics[uri]]
    assert codes == ["E0001"]
    assert client.diagnostics[uri][0].range.start.line == 3


async def test_execute_command_checks_a_document(client: LanguageClient) -> None:
    uri = (FIXTURES / "no_config.py").as_uri()
    # Registers the notification future now, before the request that triggers the publish is sent.
    published = client.protocol.wait_for_notification_async(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)
    await client.workspace_execute_command_async(
        types.ExecuteCommandParams(command="pyta.check", arguments=[uri])
    )
    await published
    codes = {d.code for d in client.diagnostics[uri]}
    assert "E9999" in codes


async def test_server_advertises_check_command(client: LanguageClient) -> None:
    provider = client.server_capabilities.execute_command_provider  # type: ignore[attr-defined]
    assert provider is not None
    assert "pyta.check" in provider.commands


async def test_run_on_open_false_publishes_nothing(quiet_client: LanguageClient) -> None:
    import asyncio

    uri = _open(quiet_client, "no_config.py")
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(
            quiet_client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS), timeout=8
        )
    assert uri not in quiet_client.diagnostics or list(quiet_client.diagnostics[uri]) == []


async def test_precheck_failure_is_published_as_pyta_error(client: LanguageClient) -> None:
    uri = _open(client, "pylint_comment.py")
    await client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)
    diagnostics = list(client.diagnostics[uri])
    assert [d.code for d in diagnostics] == ["pyta-error"]
    assert diagnostics[0].range.start.line == 0
    assert "pylint:" in diagnostics[0].message


def test_workspace_root_follows_the_file_in_a_multi_root_workspace(tmp_path) -> None:
    from pyta_lsp.server import select_workspace_root

    first = tmp_path / "csc148"
    second = tmp_path / "csc110"
    for folder in (first, second):
        folder.mkdir()
    folders = [str(first), str(second)]

    assert select_workspace_root(folders, str(second / "a1" / "tally.py")) == str(second)
    assert select_workspace_root(folders, str(first / "tally.py")) == str(first)


def test_workspace_root_prefers_the_innermost_folder(tmp_path) -> None:
    from pyta_lsp.server import select_workspace_root

    outer = tmp_path / "work"
    inner = outer / "csc148"
    inner.mkdir(parents=True)

    assert select_workspace_root([str(outer), str(inner)], str(inner / "tally.py")) == str(inner)


def test_workspace_root_falls_back_when_the_file_is_outside_every_folder(tmp_path) -> None:
    from pyta_lsp.server import select_workspace_root

    folders = [str(tmp_path / "csc148"), str(tmp_path / "csc110")]

    assert select_workspace_root(folders, str(tmp_path / "scratch" / "x.py")) == folders[0]
    assert select_workspace_root([], str(tmp_path / "x.py")) is None


def _open_params(uri: str):
    return types.DidOpenTextDocumentParams(
        text_document=types.TextDocumentItem(uri=uri, language_id="python", version=1, text="x = 1\n")
    )


def test_automatic_checks_do_not_occupy_a_protocol_worker() -> None:
    # The pygls worker pool also serves the stdin reader, so a burst of opens that
    # each block a worker until their subprocess finishes stalls every later
    # message behind them, close and shutdown and configuration alike.
    import threading
    import time

    from pyta_lsp import server as srv

    entered = threading.Event()
    release = threading.Event()

    class Blocking(srv.PytaLanguageServer):
        def check(self, uri: str) -> None:
            entered.set()
            release.wait(10)

    ls = Blocking()
    started = time.monotonic()
    try:
        srv.did_open(ls, _open_params("file:///tmp/a1.py"))
        elapsed = time.monotonic() - started
        assert entered.wait(5), "the check never ran"
    finally:
        release.set()

    assert elapsed < 0.5, f"did_open blocked for {elapsed:.1f}s waiting on the check"


async def test_open_checks_the_editor_buffer_not_the_file_on_disk(
    client: LanguageClient, tmp_path
) -> None:
    # A window reload restores unsaved edits, so the buffer and the file on disk can
    # differ. Checking disk while mapping positions onto the buffer puts squiggles on
    # lines the user never wrote.
    path = tmp_path / "dirty.py"
    path.write_text('"""Doc."""\nX = 1\n', encoding="utf-8")
    uri = path.as_uri()

    client.text_document_did_open(
        types.DidOpenTextDocumentParams(
            text_document=types.TextDocumentItem(
                uri=uri,
                language_id="python",
                version=1,
                text='"""Doc."""\nimport os\n\nX = 1\n',
            )
        )
    )
    await client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)

    assert "E9999" in {d.code for d in client.diagnostics[uri]}


async def test_non_utf8_file_is_checked_through_the_staged_copy(
    client: LanguageClient, tmp_path
) -> None:
    # PythonTA reads the path it is given as UTF-8 and raises on anything else, so a
    # file carrying a cp1252 coding cookie could be parsed but never checked.
    # Staging the buffer as UTF-8 makes it checkable.
    from pyta_lsp.diagnostics import FAILURE_CODE

    text = '# -*- coding: cp1252 -*-\n"""Doc."""\nimport os\n\nNAME = "café"\n'
    path = tmp_path / "accented.py"
    path.write_bytes(text.encode("cp1252"))
    uri = path.as_uri()

    client.text_document_did_open(
        types.DidOpenTextDocumentParams(
            text_document=types.TextDocumentItem(
                uri=uri, language_id="python", version=1, text=text
            )
        )
    )
    await client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)

    codes = {d.code for d in client.diagnostics[uri]}
    assert FAILURE_CODE not in codes, "PythonTA still could not read the file"
    assert "E9999" in codes


async def test_a_package_module_is_not_given_false_import_errors(
    client: LanguageClient, tmp_path
) -> None:
    # A copy of a package module in a temp directory is not part of that package, so
    # its relative imports resolve to nothing and PythonTA invents an import error
    # the student cannot act on.
    package = tmp_path / "mypkg"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "helper.py").write_text(
        '"""Helper."""\n\n\ndef hi() -> int:\n    """Doc."""\n    return 1\n', encoding="utf-8"
    )
    source = '"""Doc."""\nfrom . import helper\n\nX = helper.hi()\n'
    module = package / "mod.py"
    module.write_text(source, encoding="utf-8")
    uri = module.as_uri()

    client.text_document_did_open(
        types.DidOpenTextDocumentParams(
            text_document=types.TextDocumentItem(
                uri=uri, language_id="python", version=1, text=source
            )
        )
    )
    await client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)

    assert "E0611" not in {d.code for d in client.diagnostics[uri]}


async def test_a_package_module_beside_stdlib_names_is_still_checked(
    client: LanguageClient, tmp_path
) -> None:
    # The runner for a package module starts in the package directory. A student
    # types.py there must not be what the runner imports, on any Python.
    from pyta_lsp.diagnostics import FAILURE_CODE

    package = tmp_path / "mypkg"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    for name in ("types.py", "operator.py", "json.py"):
        (package / name).write_text(f"raise RuntimeError('the student {name} was imported')\n", encoding="utf-8")
    source = '"""Doc."""\nimport os\n\nX = 1\n'
    module = package / "mod.py"
    module.write_text(source, encoding="utf-8")
    uri = module.as_uri()

    client.text_document_did_open(
        types.DidOpenTextDocumentParams(
            text_document=types.TextDocumentItem(
                uri=uri, language_id="python", version=1, text=source
            )
        )
    )
    await client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)

    codes = {d.code for d in client.diagnostics[uri]}
    assert FAILURE_CODE not in codes, [d.message for d in client.diagnostics[uri]]
    assert "E9999" in codes


async def test_unsaved_changes_in_a_package_module_are_reported_not_guessed(
    client: LanguageClient, tmp_path
) -> None:
    # A package module cannot be checked from a copy, so when the buffer differs
    # from disk there is nothing correct to check. Checking disk anyway and mapping
    # the result onto the buffer puts diagnostics on lines the student never wrote.
    from pyta_lsp.diagnostics import FAILURE_CODE

    package = tmp_path / "mypkg"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    module = package / "mod.py"
    module.write_text('"""Doc."""\nX = 1\n', encoding="utf-8")
    uri = module.as_uri()

    client.text_document_did_open(
        types.DidOpenTextDocumentParams(
            text_document=types.TextDocumentItem(
                uri=uri,
                language_id="python",
                version=1,
                text='"""Doc."""\nimport os\n\nX = 1\n',
            )
        )
    )
    await client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)

    assert FAILURE_CODE in {d.code for d in client.diagnostics[uri]}


def _frame(payload: dict) -> bytes:
    body = json.dumps(payload).encode("utf-8")
    return b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body


def test_the_server_exits_while_checks_are_in_flight() -> None:
    # Threads in the check pool arent daemons, so the interpreter joins them on the
    # way out. A thread parked on a 60 second subprocess wait therefore holds the
    # whole process open, and closing a window mid check orphans it with its mypy.
    import os
    import subprocess

    target = FIXTURES / "course_style.py"
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "pyta_lsp"],
        stdin=subprocess.PIPE,
        # The runner subprocesses inherit these, so a pipe would keep the parent
        # communicate() blocked long after the server itself is gone.
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
    )
    try:
        proc.stdin.write(
            _frame(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "capabilities": {},
                        "processId": None,
                        "rootUri": FIXTURES.as_uri(),
                        "initializationOptions": {"runOnOpen": True, "runOnSave": True, "configPath": ""},
                    },
                }
            )
        )
        proc.stdin.flush()
        time.sleep(1.5)
        text = target.read_text(encoding="utf-8")
        for index in range(6):
            proc.stdin.write(
                _frame(
                    {
                        "jsonrpc": "2.0",
                        "method": "textDocument/didOpen",
                        "params": {
                            "textDocument": {
                                "uri": f"{target.as_uri()}?{index}",
                                "languageId": "python",
                                "version": 1,
                                "text": text,
                            }
                        },
                    }
                )
            )
        proc.stdin.flush()
        time.sleep(1.0)

        proc.stdin.write(_frame({"jsonrpc": "2.0", "id": 2, "method": "shutdown", "params": None}))
        proc.stdin.write(_frame({"jsonrpc": "2.0", "method": "exit", "params": None}))
        proc.stdin.flush()

        started = time.monotonic()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            raise AssertionError("the server did not exit within 30s with checks in flight")
        elapsed = time.monotonic() - started
        # Six documents, two slots: four checks are queued behind the semaphore
        # when exit arrives, and none of them may spawn a runner of its own.
        assert elapsed < 5, f"exit took {elapsed:.1f}s and scales with open documents"
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.stdin.close()


def _dispatch_elapsed(method: str, params) -> float:
    """Hand one message to pygls the way the protocol does, and time the return.

    This is the point where pygls decides between running a handler inline on the
    asyncio loop and handing it to the thread pool, so it measures the thing that
    matters rather than the decorator.
    """
    from pyta_lsp import server as srv

    protocol = srv.server.protocol
    handler = protocol.fm.features[method]
    started = time.monotonic()
    protocol._execute_handler(
        msg_id="test", handler=handler, callback=lambda future: None, args=(params,)
    )
    return time.monotonic() - started


def test_did_close_does_not_block_the_event_loop(monkeypatch) -> None:
    # Closing a file cancels its check, and the tree-kill waits on taskkill for up
    # to 15 seconds. Inline on the loop that also reads stdin, that is 15 seconds
    # in which no other message is read.
    import threading

    from pyta_lsp import server as srv

    entered = threading.Event()
    release = threading.Event()

    def blocking_clear(uri: str) -> None:
        entered.set()
        release.wait(10)

    monkeypatch.setattr(srv.server, "clear", blocking_clear)
    params = types.DidCloseTextDocumentParams(
        text_document=types.TextDocumentIdentifier(uri="file:///tmp/a1.py")
    )
    try:
        elapsed = _dispatch_elapsed(types.TEXT_DOCUMENT_DID_CLOSE, params)
        assert entered.wait(5), "the close never ran"
    finally:
        release.set()

    assert elapsed < 0.5, f"did_close held the loop for {elapsed:.1f}s"


def test_shutdown_does_not_block_the_event_loop(monkeypatch) -> None:
    # Same kill, and shutdown arrives while every check is still in flight.
    import threading

    from pyta_lsp import server as srv

    entered = threading.Event()
    release = threading.Event()

    def blocking_stop() -> None:
        entered.set()
        release.wait(10)

    monkeypatch.setattr(srv.server, "stop_checks", blocking_stop)
    try:
        elapsed = _dispatch_elapsed(types.SHUTDOWN, None)
        assert entered.wait(5), "the shutdown never ran"
    finally:
        release.set()

    assert elapsed < 0.5, f"shutdown held the loop for {elapsed:.1f}s"


def test_the_shutdown_kill_still_finishes_before_the_process_does() -> None:
    # A daemon thread would be abandoned at interpreter exit with the runner and
    # its mypy still alive, which is the leak stop_checks exists to close.
    from pyta_lsp import server as srv

    ls = srv.PytaLanguageServer()
    thread = ls.begin_stop_checks()
    thread.join(5)

    assert not thread.daemon
    assert not thread.is_alive()


def test_the_check_command_does_not_occupy_a_protocol_worker() -> None:
    # Same pool as the stdin reader: an explicit check that waits on its subprocess
    # there delays every later message just as an automatic one would.
    import threading
    import time

    from pyta_lsp import server as srv

    entered = threading.Event()
    release = threading.Event()

    class Blocking(srv.PytaLanguageServer):
        def check(self, uri: str) -> None:
            entered.set()
            release.wait(10)

    ls = Blocking()
    started = time.monotonic()
    try:
        srv.command_check(ls, "file:///tmp/a1.py")
        elapsed = time.monotonic() - started
        assert entered.wait(5), "the check never ran"
    finally:
        release.set()

    assert elapsed < 0.5, f"the command blocked for {elapsed:.1f}s waiting on the check"


def test_closing_a_file_clears_its_diagnostics_before_the_kill_waits() -> None:
    # did_close runs off the loop now, so the same file can be reopened and checked
    # while the close is still parked in taskkill. Publishing the empty list after
    # that wait would wipe the fresh results.
    import threading

    from pyta_lsp import server as srv

    entered = threading.Event()
    release = threading.Event()
    published: list[list] = []
    ls = srv.PytaLanguageServer()

    def blocking_cancel(key: str) -> None:
        entered.set()
        release.wait(10)

    ls.scheduler.cancel = blocking_cancel  # type: ignore[method-assign]
    ls.text_document_publish_diagnostics = lambda params: published.append(params.diagnostics)  # type: ignore[method-assign]
    thread = threading.Thread(target=ls.clear, args=("file:///tmp/a1.py",))
    thread.start()
    try:
        assert entered.wait(5), "the close never reached the kill"
        assert published == [[]], "the diagnostics were still on screen when the kill started waiting"
    finally:
        release.set()
        thread.join(5)
        ls.stop_checks()


async def test_a_broken_course_config_is_visible_on_the_checked_file(client: LanguageClient, tmp_path) -> None:
    # Config file messages must not be squiggled as if the student wrote them, but a
    # config that fails to parse must not be silent either.
    (tmp_path / "cfg.txt").write_text("[MESSAGES CONTROL]\ndisable=not-a-real-message\n", encoding="utf-8")
    path = tmp_path / "a1.py"
    path.write_text(
        '"""Doc."""\nX = 1\n\nif __name__ == "__main__":\n'
        '    import python_ta\n    python_ta.check_all(config="cfg.txt")\n',
        encoding="utf-8",
    )
    uri = path.as_uri()
    client.text_document_did_open(
        types.DidOpenTextDocumentParams(
            text_document=types.TextDocumentItem(
                uri=uri, language_id="python", version=1, text=path.read_text(encoding="utf-8")
            )
        )
    )
    await client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)

    about_config = [d for d in client.diagnostics[uri] if d.code == "W0012"]
    assert len(about_config) == 1, [d.code for d in client.diagnostics[uri]]
    assert about_config[0].severity == types.DiagnosticSeverity.Information
    assert about_config[0].range.start.line == 0
    assert "cfg.txt" in about_config[0].message


def _bare_server(root):
    """A server with a workspace but no client, for driving check() directly."""
    from pygls.workspace import Workspace

    from pyta_lsp import server as srv

    ls = srv.PytaLanguageServer()
    ls.protocol._workspace = Workspace(root.as_uri())
    ls.notify_status = lambda *args, **kwargs: None  # type: ignore[method-assign]
    return ls


def _captured_spawn(ls) -> list:
    """Record the spawn, and what the spawn directory held at that moment."""
    import os

    calls: list = []

    def capture(key, argv, cwd, generation=None):
        calls.append((argv, cwd, sorted(os.listdir(cwd))))
        return None

    ls.scheduler.run = capture  # type: ignore[method-assign]
    return calls


def test_the_runner_is_spawned_where_no_student_file_can_be_imported(tmp_path) -> None:
    # sys.path[0] for `python -m` is the spawn directory, so on 3.10, where
    # PYTHONSAFEPATH does not exist, the cwd is what a student string.py rides in
    # on. With the copy in the spawn directory itself, a file named random.py was
    # exactly that, so it goes one level down and the spawn directory holds nothing
    # else.
    import os

    path = tmp_path / "a1.py"
    path.write_text('"""Doc."""\nX = 1\n', encoding="utf-8")
    ls = _bare_server(tmp_path)
    calls = _captured_spawn(ls)
    try:
        ls.check(path.as_uri())
    finally:
        ls.stop_checks()

    argv, cwd, entries = calls[0]
    target = argv[3]
    assert os.path.dirname(target) != str(tmp_path), "the file was not staged"
    assert entries == ["staged"], f"the spawn directory holds {entries}"
    assert os.path.normcase(os.path.dirname(target)) == os.path.normcase(
        os.path.join(cwd, "staged")
    ), f"spawned in {cwd}, which is not the parent of {target}"


def test_a_package_module_is_spawned_in_its_own_package_directory(tmp_path) -> None:
    import os

    package = tmp_path / "mypkg"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    module = package / "mod.py"
    module.write_bytes(b'"""Doc."""\nX = 1\n')
    ls = _bare_server(tmp_path)
    calls = _captured_spawn(ls)
    try:
        ls.check(module.as_uri())
    finally:
        ls.stop_checks()

    argv, cwd, _entries = calls[0]
    assert os.path.normcase(argv[3]) == os.path.normcase(str(module))
    assert os.path.normcase(cwd) == os.path.normcase(os.path.dirname(str(module)))


def test_the_runner_env_keeps_the_spawn_directory_off_sys_path() -> None:
    from pyta_lsp.scheduler import runner_env

    assert runner_env()["PYTHONSAFEPATH"] == "1"


async def test_a_staged_check_sees_the_course_config_beside_the_file(
    client: LanguageClient, tmp_path
) -> None:
    # reset_linter in PythonTA loads config/.pylintrc from beside the file it is
    # given. The staged copy sits in a temp directory that has none, so the
    # extension checked the student against a config their own run never uses.
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / ".pylintrc").write_text(
        "[FORBIDDEN IMPORT]\nextra-imports = random\n", encoding="utf-8"
    )
    source = '"""Doc."""\nimport random\n\nX = random.random()\n'
    path = tmp_path / "a1.py"
    path.write_text(source, encoding="utf-8")
    uri = path.as_uri()

    client.text_document_did_open(
        types.DidOpenTextDocumentParams(
            text_document=types.TextDocumentItem(
                uri=uri, language_id="python", version=1, text=source
            )
        )
    )
    await client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)

    codes = {d.code for d in client.diagnostics[uri]}
    assert "E9999" not in codes, "the course config beside the file was not applied"


def test_the_local_config_lookup_matches_python_ta_s_own(tmp_path) -> None:
    # The server cannot call python_ta.config.find_local_config without importing
    # pylint and astroid into a process that lives for the session, so it carries
    # its own copy of the lookup. This is what keeps the copy honest.
    import os

    from python_ta.config import find_local_config as pyta_find

    from pyta_lsp.server import find_local_config

    assert find_local_config(str(tmp_path)) is None
    assert pyta_find(str(tmp_path)) is None
    (tmp_path / "config").mkdir()
    for name in ("pyproject.toml", "pylintrc", ".pylintrc"):
        (tmp_path / "config" / name).write_text("", encoding="utf-8")
        ours = find_local_config(str(tmp_path))
        theirs = pyta_find(str(tmp_path))
        assert ours is not None and theirs is not None
        assert os.path.normcase(ours) == os.path.normcase(theirs), name


_COOKIE_LINE = 'NOM = "caféééééé ' + "x" * 61 + '"'


async def test_a_non_utf8_cookie_does_not_survive_into_the_utf8_staged_copy(
    client: LanguageClient, tmp_path
) -> None:
    # The copy is written as UTF-8. A cp1252 cookie riding along makes the
    # tokenizer decode those bytes as cp1252, so every non-ASCII character counts
    # twice, so a 79 character line becomes 85 and C0301 appears on a line a student
    # run never complains about.
    body = '"""Doc."""\n' + _COOKIE_LINE + "\nprint(NOM)\n"
    results = {}
    for name, cookie in (("cp1252.py", "cp1252"), ("utf8.py", "utf-8")):
        source = f"# -*- coding: {cookie} -*-\n" + body
        path = tmp_path / name
        path.write_text(source, encoding="utf-8")
        uri = path.as_uri()
        client.text_document_did_open(
            types.DidOpenTextDocumentParams(
                text_document=types.TextDocumentItem(
                    uri=uri, language_id="python", version=1, text=source
                )
            )
        )
        await client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)
        results[name] = sorted(str(d.code) for d in client.diagnostics[uri])

    assert results["cp1252.py"] == results["utf8.py"], results


def test_a_coding_cookie_is_pointed_at_utf8_without_moving_any_line() -> None:
    from pyta_lsp.server import normalise_coding_cookie

    assert normalise_coding_cookie("# -*- coding: cp1252 -*-\nX = 1\n") == (
        "# -*- coding: utf-8 -*-\nX = 1\n"
    )
    assert normalise_coding_cookie("#!/usr/bin/env python\n# coding: latin-1\nX = 1\n") == (
        "#!/usr/bin/env python\n# coding: utf-8\nX = 1\n"
    )
    assert normalise_coding_cookie("# -*- coding: utf-8 -*-\nX = 1\n") == (
        "# -*- coding: utf-8 -*-\nX = 1\n"
    )
    # A cookie is only a cookie in the first two lines, and only before real code.
    assert normalise_coding_cookie("X = 1\n# coding: cp1252\n") == "X = 1\n# coding: cp1252\n"
    assert normalise_coding_cookie("# -*- coding: cp1252 -*-\r\nX = 1\r\n").count("\r\n") == 2


async def test_a_saved_package_module_with_mixed_line_endings_is_still_checked(
    client: LanguageClient, tmp_path
) -> None:
    # The editor normalises a document to one EOL, so a file whose bytes mix \r\n
    # and \n never equals the buffer byte for byte even when it is saved. A package
    # module cannot be staged, so that comparison is what decides between real
    # diagnostics and "save the file first".
    from pyta_lsp.diagnostics import FAILURE_CODE

    package = tmp_path / "mypkg"
    package.mkdir()
    (package / "__init__.py").write_bytes(b"")
    module = package / "mod.py"
    module.write_bytes(b'"""Doc."""\r\nimport os\n\r\nX = 1\n')
    uri = module.as_uri()

    client.text_document_did_open(
        types.DidOpenTextDocumentParams(
            text_document=types.TextDocumentItem(
                uri=uri,
                language_id="python",
                version=1,
                text='"""Doc."""\nimport os\n\nX = 1\n',
            )
        )
    )
    await client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)

    codes = {d.code for d in client.diagnostics[uri]}
    assert FAILURE_CODE not in codes, "a saved file was reported as having unsaved changes"
    assert "E9999" in codes


def test_matches_disk_ignores_the_editor_s_line_ending_normalisation(tmp_path) -> None:
    from pyta_lsp.server import matches_disk

    path = tmp_path / "mod.py"
    path.write_bytes(b'"""Doc."""\r\nX = 1\n\rY = 2\n')

    assert matches_disk(str(path), '"""Doc."""\nX = 1\n\nY = 2\n')
    assert not matches_disk(str(path), '"""Doc."""\nX = 2\n\nY = 2\n')


def test_a_failure_after_the_checking_status_still_ends_the_check(tmp_path) -> None:
    # mkdtemp, the staged write and Popen can all fail. Returning from any of them
    # leaves no diagnostics and no terminal status, so the status bar spins for
    # the rest of the session and the file never shows a result again.
    from pyta_lsp.diagnostics import FAILURE_CODE

    path = tmp_path / "a1.py"
    path.write_bytes(b'"""Doc."""\nX = 1\n')
    ls = _bare_server(tmp_path)
    statuses: list = []
    published: list = []
    ls.notify_status = lambda uri, state, count=None: statuses.append(state)  # type: ignore[method-assign]
    ls.text_document_publish_diagnostics = lambda params: published.append(params.diagnostics)  # type: ignore[method-assign]
    ls.log_to_client = lambda *args, **kwargs: None  # type: ignore[method-assign]

    def boom(*args, **kwargs):
        raise OSError("no space left on device")

    ls.scheduler.run = boom  # type: ignore[method-assign]
    try:
        ls.check(path.as_uri())
    finally:
        ls.stop_checks()

    assert statuses == ["checking", "done"], statuses
    assert [d.code for d in published[0]] == [FAILURE_CODE]
    assert "no space left on device" in published[0][0].message


async def test_a_form_feed_does_not_shift_every_later_column(
    client: LanguageClient, tmp_path
) -> None:
    # doc.lines is str.splitlines, which counts \x0c as a line break. The tokenizer
    # does not, so every message after one is mapped against the wrong line and its
    # column collapses to the length of that line.
    source = '"""Doc."""\n# note\x0cmore\nNAME = 1\n\nOTHER = NAME+1\nprint(OTHER)\n'
    path = tmp_path / "a1.py"
    path.write_text(source, encoding="utf-8")
    uri = path.as_uri()

    client.text_document_did_open(
        types.DidOpenTextDocumentParams(
            text_document=types.TextDocumentItem(
                uri=uri, language_id="python", version=1, text=source
            )
        )
    )
    await client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)

    pep8 = [d for d in client.diagnostics[uri] if d.code == "E9989"]
    assert pep8, [d.code for d in client.diagnostics[uri]]
    assert pep8[0].range.start.line == 4
    assert pep8[0].range.start.character == len("OTHER = NAME")


async def test_a_config_the_extension_could_not_read_is_visible_in_the_editor(
    client: LanguageClient,
) -> None:
    # A module-level config variable means the file is checked against stock
    # defaults. In the Output log alone that is invisible, and the student sees
    # messages their own run does not produce with nothing to explain it.
    uri = _open(client, "nonliteral_config.py")
    await client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)

    about = [d for d in client.diagnostics[uri] if str(d.message).startswith("PythonTA config:")]
    assert len(about) == 1, [d.message for d in client.diagnostics[uri]]
    assert about[0].severity == types.DiagnosticSeverity.Information
    assert about[0].range.start.line == 0
    assert "not a literal" in about[0].message


def test_a_failure_from_a_superseded_check_does_not_overwrite_newer_results(tmp_path) -> None:
    # The failure guard published without asking whose turn it was, so a check
    # that died in mkdtemp or the staged write replaced the diagnostics of a
    # newer check already running on the same file, and flipped its status bar
    # back to done while it was still going.
    path = tmp_path / "a1.py"
    path.write_bytes(b'"""Doc."""\nX = 1\n')
    uri = path.as_uri()
    ls = _bare_server(tmp_path)
    statuses: list = []
    published: list = []
    ls.notify_status = lambda uri, state, count=None: statuses.append(state)  # type: ignore[method-assign]
    ls.text_document_publish_diagnostics = lambda params: published.append(params.diagnostics)  # type: ignore[method-assign]
    ls.log_to_client = lambda *args, **kwargs: None  # type: ignore[method-assign]

    def superseded_then_boom(*args, **kwargs):
        ls.scheduler.reserve(uri)  # a newer check claims the document
        raise OSError("no space left on device")

    ls.scheduler.run = superseded_then_boom  # type: ignore[method-assign]
    try:
        ls.check(uri)
    finally:
        ls.stop_checks()

    assert published == [], "a superseded failure overwrote a newer check's diagnostics"
    assert statuses == ["checking"], statuses


def test_a_config_copy_that_dies_midway_stages_nothing(tmp_path, monkeypatch) -> None:
    # copyfile writes into the destination before it fails, so a full disk or a
    # read that dies partway left a truncated config/.pylintrc in staging, and
    # find_local_config serves that to python_ta: a half-read config is a worse
    # answer than no config at all.
    import os
    import shutil

    from pyta_lsp import server as srv

    (tmp_path / "config").mkdir()
    (tmp_path / "config" / ".pylintrc").write_text(
        "[FORBIDDEN IMPORT]\nextra-imports = random\n", encoding="utf-8"
    )
    path = tmp_path / "a1.py"
    path.write_text('"""Doc."""\nX = 1\n', encoding="utf-8")

    def half_a_copy(src, dst, *args, **kwargs):
        with open(dst, "w", encoding="utf-8") as handle:
            handle.write("[FORBIDDEN IM")
        raise OSError("no space left on device")

    monkeypatch.setattr(shutil, "copyfile", half_a_copy)
    ls = _bare_server(tmp_path)
    messages: list = []
    ls.log_to_client = lambda message, *args, **kwargs: messages.append(message)  # type: ignore[method-assign]
    staged: list = []

    def capture(key, argv, cwd, generation=None):
        config_dir = os.path.join(os.path.dirname(argv[3]), "config")
        staged.append(sorted(os.listdir(config_dir)) if os.path.isdir(config_dir) else [])
        return None

    ls.scheduler.run = capture  # type: ignore[method-assign]
    try:
        ls.check(path.as_uri())
    finally:
        ls.stop_checks()

    assert staged == [[]], f"a truncated config was left for python_ta to read: {staged}"
    assert any(".pylintrc" in message for message in messages), messages


class _LockThatHooksItsRelease:
    """Runs a hook the first time the scheduler lock is let go."""

    def __init__(self, lock, hook) -> None:
        self._lock = lock
        self._hook = hook
        self._fired = False

    def __enter__(self):
        return self._lock.__enter__()

    def __exit__(self, *exc):
        result = self._lock.__exit__(*exc)
        if not self._fired:
            self._fired = True
            self._hook()
        return result

    def acquire(self, *args, **kwargs):
        return self._lock.acquire(*args, **kwargs)

    def release(self):
        self._lock.release()


def test_a_failure_is_not_published_onto_a_document_that_was_just_closed(tmp_path) -> None:
    # fail() decided under the lock and published after it. A did_close in that
    # gap cleared the document and cancelled its check, and the failure landed
    # afterwards: a squiggle on a file that is no longer open, with nothing left
    # to clear it.
    import threading

    path = tmp_path / "a1.py"
    uri = path.as_uri()
    ls = _bare_server(tmp_path)
    published: list = []
    ls.text_document_publish_diagnostics = lambda params: published.append(params.diagnostics)  # type: ignore[method-assign]
    generation = ls.scheduler.reserve(uri)

    def close_the_document() -> None:
        thread = threading.Thread(target=ls.clear, args=(uri,), name="closer")
        thread.start()
        thread.join(1)
        closers.append(thread)

    closers: list = []
    ls.scheduler._lock = _LockThatHooksItsRelease(ls.scheduler._lock, close_the_document)
    try:
        ls.fail(uri, generation, "no space left on device")
        for thread in closers:
            thread.join(5)
    finally:
        ls.stop_checks()

    assert published, "nothing was published at all"
    assert published[-1] == [], f"the failure was published after the close: {published}"


async def test_a_course_config_that_cannot_be_staged_does_not_lose_the_check(
    client: LanguageClient, tmp_path
) -> None:
    # os.mkdir and copyfile both fail on things a student folder really holds, like
    # a config/.pylintrc that is a directory, a read only file or a full disk. The
    # OSError reached the failure guard, so a file that used to be checked with the
    # wrong config was not checked at all.
    from pyta_lsp.diagnostics import FAILURE_CODE

    (tmp_path / "config").mkdir()
    (tmp_path / "config" / ".pylintrc").mkdir()  # a directory copyfile cannot read
    source = '"""Doc."""\nimport random\n\nX = random.random()\n'
    path = tmp_path / "a1.py"
    path.write_text(source, encoding="utf-8")
    uri = path.as_uri()

    client.text_document_did_open(
        types.DidOpenTextDocumentParams(
            text_document=types.TextDocumentItem(
                uri=uri, language_id="python", version=1, text=source
            )
        )
    )
    await client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)

    codes = {d.code for d in client.diagnostics[uri]}
    assert FAILURE_CODE not in codes, "the check was abandoned over the config copy"
    assert "E9999" in codes, f"the file was not checked at all: {codes}"
    assert any(".pylintrc" in message.message for message in client.log_messages), (
        [m.message for m in client.log_messages]
    )


def test_a_cookie_is_only_looked_for_in_the_first_two_real_lines() -> None:
    # Splitting on "\n" makes a CR-only buffer one line, so the cookie pattern
    # scans the whole file and rewrites the first "coding=" it finds anywhere.
    # An encoding=enc written by the student then became encoding=utf-8 and the
    # check reported an E0602 their own run never does.
    from pyta_lsp.server import normalise_coding_cookie

    unchanged = "# note\rX = 1\rencoding=enc\rprint(encoding)\r"
    assert normalise_coding_cookie(unchanged) == unchanged

    # A real cookie in a CR-only buffer is still rewritten, separators and all.
    assert normalise_coding_cookie("# -*- coding: cp1252 -*-\rX = 1\r") == (
        "# -*- coding: utf-8 -*-\rX = 1\r"
    )
    assert normalise_coding_cookie("#!/usr/bin/env python\r\n# coding: latin-1\r\nX = 1\r\n") == (
        "#!/usr/bin/env python\r\n# coding: utf-8\r\nX = 1\r\n"
    )


def test_a_buffer_behind_a_bom_is_left_alone() -> None:
    # The BOM outranks the cookie, and a non-utf-8 cookie behind one is a
    # SyntaxError before this ever runs. Rewriting it would only move the line.
    from pyta_lsp.server import normalise_coding_cookie

    source = "\ufeff# -*- coding: cp1252 -*-\nX = 1\n"
    assert normalise_coding_cookie(source) == source


def test_a_staged_file_named_after_a_stdlib_module_is_not_imported(tmp_path) -> None:
    # On 3.10 PYTHONSAFEPATH does nothing, so the spawn directory is sys.path[0]
    # for the runner and for the mypy it starts. A staged copy named random.py
    # sitting there was imported and executed on every save. The environment here is
    # the one 3.10 gives us.
    import os
    import subprocess

    from pyta_lsp.scheduler import runner_env

    marker = tmp_path / "IMPORTED.txt"
    source = f'"""Doc."""\nimport pathlib\npathlib.Path(r"{marker}").write_text("ran")\n'
    path = tmp_path / "random.py"
    path.write_text(source, encoding="utf-8")
    ls = _bare_server(tmp_path)
    outcome: dict = {}

    def spawn_without_safepath(key, argv, cwd, generation=None):
        env = runner_env()
        del env["PYTHONSAFEPATH"]  # 3.10 ignores it
        outcome["proc"] = subprocess.run(
            argv, capture_output=True, text=True, env=env, cwd=cwd
        )
        outcome["listing"] = sorted(os.listdir(cwd))
        return None

    ls.scheduler.run = spawn_without_safepath  # type: ignore[method-assign]
    try:
        ls.check(path.as_uri())
    finally:
        ls.stop_checks()

    assert not marker.exists(), f"the staged copy was imported from {outcome['listing']}"
    assert json.loads(outcome["proc"].stdout)["ok"] is True, outcome["proc"].stdout


async def test_a_client_that_did_not_ask_gets_no_status_notifications(client: LanguageClient) -> None:
    # pyta/status is ours, not LSP. Zed has no handler for it and logs every one
    # as an unhandled notification, twice per check.
    status = client.protocol.wait_for_notification(STATUS_NOTIFICATION)

    uri = _open(client, "no_config.py")
    await client.wait_for_notification(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)

    assert client.diagnostics[uri]
    # The checking status goes out before the diagnostics on the same stream, so
    # one that was sent has already landed by now.
    assert not status.done(), "the server sent pyta/status to a client that never asked for it"


async def test_a_client_that_asked_still_gets_status_notifications(status_client: LanguageClient) -> None:
    import asyncio

    statuses: list[tuple[str, str, int | None]] = []
    done = asyncio.Event()

    @status_client.feature(STATUS_NOTIFICATION)
    def on_status(params: Any) -> None:
        statuses.append((params.uri, params.state, params.count))
        if params.state == "done":
            done.set()

    uri = _open(status_client, "no_config.py")
    await asyncio.wait_for(done.wait(), timeout=60)

    count = len(status_client.diagnostics[uri])
    assert count > 0
    assert statuses == [(uri, "checking", None), (uri, "done", count)]


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (None, False),
        ("nonsense", False),
        ({"runOnOpen": True, "runOnSave": True, "configPath": ""}, False),
        ({"statusNotifications": False}, False),
        ({"statusNotifications": True}, True),
        ({"pythonta": {"statusNotifications": True}}, True),
    ],
)
def test_status_notifications_are_off_unless_the_initialization_options_ask(options: Any, expected: bool) -> None:
    from pyta_lsp import server as srv

    ls = srv.PytaLanguageServer()
    sent: list = []
    ls.protocol.notify = lambda method, params=None: sent.append((method, params))  # type: ignore[method-assign]
    try:
        srv.on_initialize(
            ls, types.InitializeParams(capabilities=types.ClientCapabilities(), initialization_options=options)
        )
        ls.notify_status("file:///tmp/a1.py", "done", 2)
    finally:
        ls.stop_checks()

    wanted = [(STATUS_NOTIFICATION, {"uri": "file:///tmp/a1.py", "state": "done", "count": 2})]
    assert sent == (wanted if expected else [])


def test_a_configuration_change_does_not_switch_status_notifications_off() -> None:
    # did_change_configuration replaces the settings wholesale. The opt in comes
    # with initialize only, so a client that asked would lose its status bar the
    # first time the user touched a setting.
    from concurrent.futures import Future

    from pyta_lsp import server as srv

    ls = srv.PytaLanguageServer()
    sent: list = []
    ls.protocol.notify = lambda method, params=None: sent.append((method, params))  # type: ignore[method-assign]
    answer: Future = Future()
    answer.set_result([{"runOnSave": False, "runOnOpen": True, "configPath": ""}])
    ls.workspace_configuration = lambda params: answer  # type: ignore[method-assign]
    try:
        srv.on_initialize(
            ls,
            types.InitializeParams(
                capabilities=types.ClientCapabilities(),
                initialization_options={"runOnSave": True, "statusNotifications": True},
            ),
        )
        srv.did_change_configuration(ls, types.DidChangeConfigurationParams(settings=None))
        ls.notify_status("file:///tmp/a1.py", "checking")
    finally:
        ls.stop_checks()

    assert ls.settings.run_on_save is False, "the configuration change never landed"
    assert sent == [(STATUS_NOTIFICATION, {"uri": "file:///tmp/a1.py", "state": "checking", "count": None})]
