"""The shell scripts that install and update the service on the Mac mini, as far as they can be tried without one:
whose answer on a port they take for this service's."""
import contextlib
import http.server
import os
import shutil
import socket
import subprocess
import threading
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
pytestmark = pytest.mark.skipif(not (shutil.which("bash") and shutil.which("curl")), reason="needs bash and curl")

OURS = '{"service":"get.ocr","status":"ok","engine":"pp-ocr","ocr":true}'
BEFORE = '{"status":"ok","engine":"pp-ocr","ocr":true,"extraction":true}'  # get.ocr before it named itself
OTHERS = (('{"service":"get.redis","status":"ok"}', 200), ('{"status":"ok"}', 200), ("<html>502 Bad Gateway</html>", 502),
          ('{"service": "get.ekyc", "engine": "pp-ocr"}', 200))
LOCAL = {"NO_PROXY": "localhost,127.0.0.1", "no_proxy": "localhost,127.0.0.1"}


@contextlib.contextmanager
def answering(*bodies, status=200):
    """A stand-in service on a free port of this machine: it answers every path with the next of `bodies`, and
    with the last of them from then on. Gives the port."""
    left = list(bodies)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            data = (left.pop(0) if len(left) > 1 else left[0]).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def who(at, *flags) -> tuple:
    r = subprocess.run(["bash", str(SCRIPTS / "who_answers.sh"), *flags, str(at)], capture_output=True, text=True, timeout=60,
                       env={**os.environ, **LOCAL})
    return r.returncode, r.stdout.strip()


def test_only_this_services_own_answer_is_taken_for_it(client):
    """Another service's installer once waited on this service's port and took its answer for its own. The scripts
    here ask who_answers.sh, which knows get.ocr by the "service" its /health begins with."""
    with answering(client.get("/health").text) as port:  # what the service itself answers
        assert who(port, "--word") == (0, "ours") and who(port) == (0, f"✓ get.ocr answers at http://127.0.0.1:{port}/health")
        assert who(f"http://127.0.0.1:{port}/", "--word") == (0, "ours")  # an address in place of a port
    for body in (OURS, BEFORE):
        with answering(body) as port:
            assert who(port, "--word") == (0, "ours"), body
    for body, status in OTHERS:
        with answering(body, status=status) as port:
            assert who(port, "--word") == (0, "other"), body
            code, said = who(port)
            assert code == 1 and "Another service answers" in said and body in said
    port = closed_port()
    assert who(port, "--word") == (0, "none") and who(port)[0] == 2


def test_every_script_parses():
    for script in sorted(SCRIPTS.glob("*.sh")):
        assert subprocess.run(["bash", "-n", str(script)], capture_output=True).returncode == 0, script.name


@pytest.fixture
def mac(tmp_path):
    """A stand-in Mac for install_service.sh: a checkout with what the installer asks for, and the commands only a
    Mac has, each writing down how it was called and changing nothing. Run it with a port; get the exit status,
    what it said, and what it did with the Mac's password."""
    repo, shims, calls = tmp_path / "get.ocr", tmp_path / "bin", tmp_path / "calls"
    shutil.copytree(SCRIPTS, repo / "scripts")
    (repo / ".venv" / "bin").mkdir(parents=True)
    (repo / ".venv" / "bin" / "uvicorn").write_text("#!/bin/sh\n")
    (repo / ".venv" / "bin" / "uvicorn").chmod(0o755)
    (repo / ".env").write_text("OCR_DATA_DIR=./data\n")
    (repo / "server.log").write_text("the last line of the log\n")
    shims.mkdir()
    for name, body in {"uname": "echo Darwin", "id": 'case "$1" in -u) echo 501 ;; *) echo tester ;; esac',
                       # the job is never there to print, so the installer neither waits for it to go nor finds it loaded
                       "sudo": f'echo "$*" >> "{calls}"; [ "$1 $2" = "launchctl print" ] && exit 1; exit 0',
                       "plutil": "exit 0", "fdesetup": "exit 1", "sleep": "exit 0"}.items():
        (shims / name).write_text("#!/bin/sh\n" + body + "\n")
        (shims / name).chmod(0o755)

    def install(port: int) -> tuple:
        r = subprocess.run(["bash", str(repo / "scripts" / "install_service.sh")], capture_output=True, text=True, timeout=120,
                           env={**os.environ, **LOCAL, "PATH": f"{shims}{os.pathsep}{os.environ['PATH']}", "OCR_PORT": str(port)})
        return r.returncode, r.stdout + r.stderr, calls.read_text() if calls.exists() else ""
    return install


def test_the_installer_refuses_a_port_another_service_answers_on_and_changes_nothing(mac):
    for body, status in OTHERS:
        with answering(body, status=status) as port:
            code, said, did = mac(port)
        assert code == 1 and "Another service answers" in said and "Nothing was changed" in said and f"OCR_PORT=" in said, said
        assert did == "", did  # it never asked for the password: no service stopped, no file written


def test_the_installer_waits_for_this_service_and_no_other(mac):
    # a reinstall: the running service answers before and after
    with answering(OURS) as port:
        code, said, did = mac(port)
    assert code == 0 and "✓ Running" in said and OURS in said and "launchctl bootstrap system" in did, said
    # an install over a version from before the service named itself, which the new one replaces
    with answering(BEFORE, OURS) as port:
        code, said, _ = mac(port)
    assert code == 0 and "✓ Running" in said, said
    # another service took the port while this one was stopped: installed, but not running, and it says which holds the port
    with answering("", OTHERS[0][0]) as port:
        code, said, did = mac(port)
    assert code == 1 and "cannot take port" in said and OTHERS[0][0] in said and "✓ Running" not in said, said
    assert "launchctl bootstrap system" in did
    # nothing answers at all: the failure it always reported, with the end of the log
    code, said, _ = mac(closed_port())
    assert code == 1 and "has not answered after 60 s" in said and "the last line of the log" in said and "✓ Running" not in said, said
