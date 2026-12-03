"""The shell scripts that install and update the service on the Mac mini, as far as they can be tried without one:
whose answer on a port they take for this service's."""
import contextlib
import http.server
import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
pytestmark = pytest.mark.skipif(not (shutil.which("bash") and shutil.which("curl")), reason="needs bash and curl")

OURS = '{"service":"get.ocr","status":"ok","engine":"pp-ocr","ocr":true}'
BEFORE = '{"status":"degraded","engine":"pp-ocr","ocr":false,"extraction":true}'  # get.ocr before it named itself
OTHERS = (('{"service":"get.redis","status":"ok"}', 200), ('{"status":"ok"}', 200), ("<html>502 Bad Gateway</html>", 502),
          ('{"service": "get.ekyc", "engine": "pp-ocr"}', 200),
          # services that only mention get.ocr: one that lists what it needs, one that passes get.ocr's answer on
          ('{"service":"get.sibling","status":"ok","needs":[{"service":"get.ocr","status":"down"}]}', 200),
          ('{"uses": [\n{"service":"get.ocr","status":"ok","engine":"pp-ocr"}\n]}', 200),
          ('{"upstream":{"status":"ok","engine":"pp-ocr","ocr":true}}', 200))
EMPTY = (200, 204, 302, 307, 403, 404)  # an answer can be a status and nothing after it
LOCAL = {"NO_PROXY": "localhost,127.0.0.1", "no_proxy": "localhost,127.0.0.1"}
# what the public address of a healthy get.ocr answers, as far as check_public.sh asks
PUBLIC = {"/health": (200, OURS), "/admin": (200, "<html>the console</html>"), "/admin/api/clients": (401, '{"error":"unauthorized"}'),
          "/openapi.json": (404, ""), "/v1/ocr": (401, '{"error":"unauthorized"}')}


@contextlib.contextmanager
def answering(*answers, status=200, routes=None, at=0, slow=0.0, headers=None):
    """A stand-in service on a free port of this machine, or on the port `at`. It answers every path with the next of
    `answers`, and with the last of them from then on: a text, or None for a connection closed without a word
    (nothing is there yet). `routes` gives a path an answer of its own, as (status, text) or (status, text, where it
    sends the caller on to). `slow`: the seconds it takes over each of `answers`; `headers`: what it sends with
    them. Gives the port."""
    left = list(answers)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            more = dict(headers or {})
            if routes and self.path in routes:
                code, text, *on = routes[self.path]
                more = {"Location": on[0]} if on else {}
            elif left:
                code, text = status, (left.pop(0) if len(left) > 1 else left[0])
                if slow:
                    time.sleep(slow)
            else:
                code, text = 404, ""
            if text is None:
                self.close_connection = True
                return
            data = text.encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(data)))
            for name, value in more.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        do_POST = do_GET  # noqa: N815

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", at), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()  # so that it stops at once
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def proxied() -> dict:
    """A proxy set for this Mac, which nothing answers at, and no exception made for this Mac's own address."""
    dead = f"http://127.0.0.1:{closed_port()}"
    return {"http_proxy": dead, "HTTP_PROXY": dead, "all_proxy": dead, "ALL_PROXY": dead, "NO_PROXY": "", "no_proxy": ""}


def who(at, *flags, cwd=None, **env) -> tuple:
    r = subprocess.run(["bash", str(SCRIPTS / "who_answers.sh"), *flags, str(at)], capture_output=True, text=True, timeout=60,
                       env={**os.environ, **LOCAL, **env}, cwd=cwd)
    return r.returncode, r.stdout.strip()


def test_only_this_services_own_answer_is_taken_for_it(client):
    """Another service's installer once waited on this service's port and took its answer for its own. The scripts
    here ask who_answers.sh, which knows get.ocr by the "service" its /health begins with."""
    with answering(client.get("/health").text) as port:  # what the service itself answers
        assert who(port, "--word") == (0, "ours") and who(port) == (0, f"✓ get.ocr answers at http://127.0.0.1:{port}/health")
        assert who(f"http://127.0.0.1:{port}/", "--word") == (0, "ours")  # an address in place of a port
    with answering(routes={"/health": (200, OURS)}) as port:  # the health address itself: /health is not added twice
        for address in (f"http://127.0.0.1:{port}", f"http://127.0.0.1:{port}/health", f"http://127.0.0.1:{port}/health/"):
            assert who(address) == (0, f"✓ get.ocr answers at http://127.0.0.1:{port}/health"), address
        assert who(f"http://127.0.0.1:{port}/healthz", "--word") == (0, "other")  # only a whole /health on the end is taken for it
    # nor is a host that is itself named "health" cut off its address (the stand-in is the proxy that leads to it)
    with answering(routes={"http://health/health": (200, OURS)}) as proxy:
        for address in ("http://health", "http://health/", "http://health/health", "http://health/health/"):
            assert who(address, http_proxy=f"http://127.0.0.1:{proxy}") == (0, "✓ get.ocr answers at http://health/health"), address
    for body in (OURS, BEFORE, BEFORE.replace("degraded", "ok")):
        with answering(body) as port:
            assert who(port, "--word") == (0, "ours"), body
    for body, status in OTHERS:
        with answering(body, status=status) as port:
            assert who(port, "--word") == (0, "other"), body
            code, said = who(port)
            assert code == 1 and "Another service answers" in said and body.replace("\n", " ") in said
    port = closed_port()
    assert who(port, "--word") == (0, "none") and who(port)[0] == 2


def test_an_answer_with_nothing_in_it_is_still_another_services():
    """A redirect, or a refusal, has a status and no text. Taken for "nothing answers", it let the installer stop a
    running get.ocr and put it on a port that was not free."""
    for status in EMPTY:
        with answering("", status=status) as port:
            assert who(port, "--word") == (0, "other"), status
            code, said = who(port)
            assert code == 1 and "Another service answers" in said and f"HTTP {status}" in said, said
    with answering(None) as port:  # a connection closed without a word is no answer
        assert who(port, "--word") == (0, "none") and who(port)[0] == 2


def test_a_port_is_asked_without_a_proxy_and_not_for_ever():
    with answering(OURS) as port:  # a proxy set for this Mac is not asked for a port of this Mac
        assert who(port, "--word", **proxied()) == (0, "ours")
    with socket.socket() as deaf:  # a port that takes the call and never says a word
        deaf.bind(("127.0.0.1", 0))
        deaf.listen(5)
        began = time.monotonic()
        assert who(deaf.getsockname()[1], "--word", WHO_ANSWERS_TIMEOUT="1") == (0, "none")
        assert time.monotonic() - began < 4  # the limit it was given
        began = time.monotonic()
        assert who(deaf.getsockname()[1], "--word") == (0, "none")
        assert 4 < time.monotonic() - began < 9  # and five seconds of its own: the thirty turns of a wait stay minutes


def test_a_port_is_asked_without_the_owners_curl_settings(tmp_path):
    """Some keep a settings file for curl in their home folder. A setting there that sends every answer into a file
    made a healthy get.ocr another service; one that follows redirects made another service get.ocr."""
    home, rc, stray = {"HOME": str(tmp_path), "CURL_HOME": str(tmp_path)}, tmp_path / ".curlrc", tmp_path / "answer.txt"
    with answering(OURS) as port:
        for setting in (f'output = "{stray}"', "include", "head", "fail"):
            rc.write_text(setting + "\n")
            assert who(port, "--word", **home) == (0, "ours") and not stray.exists(), setting
        rc.write_text("location\n")  # a service that sends the caller on to get.ocr is not get.ocr
        with answering("", status=302, headers={"Location": f"http://127.0.0.1:{port}/health"}) as elsewhere:
            assert who(elsewhere, "--word", **home) == (0, "other")
        # An address is asked with that file: it may name the proxy that leads outside (here the stand-in is that
        # proxy, and answers for a name that leads nowhere). Its answer is still taken bare.
        rc.write_text(f'proxy = "http://127.0.0.1:{port}"\ninclude\n')
        assert who("http://ocr.example.test", "--word", **home) == (0, "ours")
        # nor is it saved under the name its address ends in, in the folder the script is called from
        rc.write_text(f'proxy = "http://127.0.0.1:{port}"\nremote-name-all\n')
        assert who("http://ocr.example.test", "--word", cwd=tmp_path, **home) == (0, "ours") and not (tmp_path / "health").exists()


def test_the_port_asked_is_a_port():
    """A number with a digit too many passed for a port: the installer stopped the running service, wrote the number
    into the startup job, and every script run after it read it back from there."""
    for port in ("8123", "1", "65535"):
        assert who("--port", OCR_PORT=port) == (0, port)
    for port in ("80 90", "localhost:8090", "-h", "8090/x", "0", "65536", "80911", "291622", "9" * 30):
        r = subprocess.run(["bash", str(SCRIPTS / "who_answers.sh"), "--port"], capture_output=True, text=True, timeout=60,
                           env={**os.environ, **LOCAL, "OCR_PORT": port})
        assert r.returncode == 64 and r.stdout == "" and "OCR_PORT must be a port number" in r.stderr, port
    for port in ("0", "65536", "80911"):  # and so for a port named after the script
        r = subprocess.run(["bash", str(SCRIPTS / "who_answers.sh"), port], capture_output=True, text=True, timeout=60,
                           env={**os.environ, **LOCAL})
        assert r.returncode == 64 and r.stdout == "" and "A port is a number from 1 to 65535" in r.stderr, port


def test_every_script_parses():
    for script in sorted(SCRIPTS.glob("*.sh")):
        assert subprocess.run(["bash", "-n", str(script)], capture_output=True).returncode == 0, script.name


def test_the_answer_is_judged_without_a_temporary_file():
    """The bash every Mac has writes a here-string to a temporary file before the command reads it. With the disk
    full that fails, and the test of the answer with it: a healthy get.ocr was then called another service. Linux
    cannot meet that state by itself, so this holds the script to what needs no file."""
    assert "<<" not in (SCRIPTS / "who_answers.sh").read_text()


class Mac:
    """A stand-in Mac: a checkout with what the scripts ask for, and the commands only a Mac has (or that would
    reach outside), each writing down how it was called. Run a script on it, with a port for OCR_PORT or without;
    get the exit status, what it said, and what it did with the Mac's password and with git."""

    def __init__(self, folder: Path):
        self.repo, self.calls = folder / "get.ocr", folder / "calls"
        shims, daemons = folder / "bin", folder / "LaunchDaemons"
        self.job, self.elsewhere = daemons / "my.getride.ocr.plist", folder / "elsewhere"
        shutil.copytree(SCRIPTS, self.repo / "scripts")
        daemons.mkdir()
        (self.elsewhere / "scripts").mkdir(parents=True)  # another folder that has a "scripts" in it
        for name in ("install_service.sh", "who_answers.sh"):  # the startup job is written to a folder of the test's, and read there
            script = self.repo / "scripts" / name
            text = script.read_text()
            assert text.count("/Library/LaunchDaemons") == 1, name
            script.write_text(text.replace("/Library/LaunchDaemons", str(daemons)))
        (self.repo / "scripts" / "get_models.sh").write_text("#!/bin/sh\necho '✓ a model is already there'\necho Done.\n")
        (self.repo / ".venv" / "bin").mkdir(parents=True)
        for name in ("uvicorn", "pip"):
            (self.repo / ".venv" / "bin" / name).write_text("#!/bin/sh\n")
            (self.repo / ".venv" / "bin" / name).chmod(0o755)
        (self.repo / ".env").write_text("OCR_DATA_DIR=./data\n")
        (self.repo / "server.log").write_text("the last line of the log\n")
        shims.mkdir()
        for name, body in {
            "uname": "echo Darwin", "id": 'case "$1" in -u) echo 501 ;; *) echo tester ;; esac',
            "plutil": "exit 0", "fdesetup": "exit 1", "sleep": "exit 0",
            "git": f'echo "git $*" >> "{self.calls}"; [ "$1" = log ] && echo "abc1234 The newest commit"; exit 0',
            # The job is never there to print, so the installer neither waits for it to go nor finds it loaded.
            # The startup job's file is really written and removed, in the folder that stands in for the Mac's.
            "sudo": f'echo "$*" >> "{self.calls}"; [ "$1 $2" = "launchctl print" ] && exit 1\n'
                    f'case "${{@: -1}}" in "{daemons}"/*)\n'
                    '  [ "$1" = install ] && cp "${@: -2:1}" "${@: -1}"\n'
                    '  [ "$1 $2" = "rm -f" ] && rm -f "$3" ;;\n'
                    "esac\nexit 0",
            # what is asked of the public address goes to a stand-in on this machine
            "curl": 'args=(); for a in "$@"; do args+=("${a/#https:\\/\\/ocr.example.test/http://127.0.0.1:${PUBLIC_PORT:-9}}"); done\n'
                    f'exec "{shutil.which("curl")}" "${{args[@]}}"',
        }.items():
            (shims / name).write_text("#!/bin/bash\n" + body + "\n")
            (shims / name).chmod(0o755)
        self.env = {**os.environ, **LOCAL, "PATH": f"{shims}{os.pathsep}{os.environ['PATH']}"}
        self.env.pop("OCR_PORT", None)

    def run(self, script: str, *args, port=None, near="", cwd=None, **env) -> tuple:
        """`near`: called by its path from the checkout, in a shell where CDPATH is set to this. `cwd`: the folder
        it is called from, where that is to be known."""
        done = len(self.calls.read_text()) if self.calls.exists() else 0
        env = {**self.env, **env, **({"OCR_PORT": str(port)} if port is not None else {}), **({"CDPATH": near} if near else {})}
        r = subprocess.run(["bash", f"scripts/{script}" if near else str(self.repo / "scripts" / script), *args],
                           capture_output=True, text=True, timeout=120, env=env, cwd=self.repo if near else cwd)
        return r.returncode, r.stdout + r.stderr, (self.calls.read_text() if self.calls.exists() else "")[done:]


@pytest.fixture
def mac(tmp_path):
    return Mac(tmp_path)


def test_the_installer_refuses_a_port_another_service_answers_on_and_changes_nothing(mac):
    for body, status in OTHERS + tuple(("", status) for status in EMPTY):
        with answering(body, status=status) as port:
            code, said, did = mac.run("install_service.sh", port=port)
        assert code == 1 and "Another service answers" in said and "Nothing was changed" in said and "OCR_PORT=" in said, said
        assert did == "", did  # it never asked for the password: no service stopped, no file written
    for port in ("80 90", "80911"):  # a port that is none: said before the running service is touched
        code, said, did = mac.run("install_service.sh", port=port)
        assert code == 1 and "OCR_PORT must be a port number" in said and did == "", said
    # the port it offers in place of the refused one is not that same port, nor another where something answers
    try:
        with answering(OTHERS[0][0], at=8091), answering(OTHERS[1][0], at=8092):
            code, said, did = mac.run("install_service.sh", port=8091)
    except OSError:  # this machine has one of the two ports in use
        return
    assert code == 1 and "Nothing was changed" in said and did == "", said
    assert "OCR_PORT=8091" not in said and "OCR_PORT=8092" not in said and "OCR_PORT=809" in said, said


def test_the_installer_waits_for_this_service_and_no_other(mac):
    other = OTHERS[0][0]
    # a reinstall: the running service answers before and after
    with answering(OURS) as port:
        code, said, did = mac.run("install_service.sh", port=port, **proxied())  # (its answer is shown, proxy or not)
    assert code == 0 and "✓ Running" in said and OURS in said and "launchctl bootstrap system" in did, said
    assert "While get.ocr was starting" not in said, said
    # a first install: nothing answers until the service has started, and no other service is spoken of
    with answering(None, None, None, OURS) as port:
        code, said, _ = mac.run("install_service.sh", port=port)
    assert code == 0 and "✓ Running" in said and "While get.ocr was starting" not in said, said
    with answering(None, *[None] * 29, OURS) as port:  # it is given thirty turns, a minute as before, and no more
        code, said, _ = mac.run("install_service.sh", port=port)
    assert code == 0 and "✓ Running" in said, said
    with answering(None, *[None] * 30, OURS) as port:
        code, said, _ = mac.run("install_service.sh", port=port)
    assert code == 1 and "has not answered after" in said and "✓ Running" not in said, said
    # an install over a version from before the service named itself, which the new one replaces
    with answering(BEFORE, OURS) as port:
        code, said, _ = mac.run("install_service.sh", port=port)
    assert code == 0 and "✓ Running" in said, said
    # As a Mac allows it: another program listens on every address with this port number. It does not keep get.ocr
    # off the port, and answers there while get.ocr is starting. That is no failure, and it is told.
    with answering(OURS, other, other, OURS) as port:
        code, said, _ = mac.run("install_service.sh", port=port)
    assert code == 0 and "✓ Running" in said and "While get.ocr was starting" in said and other in said, said
    # another service has the port for good: installed, but not running, with what answers there and the end of the log
    with answering(None, other) as port:
        code, said, did = mac.run("install_service.sh", port=port)
    assert code == 1 and "still not get.ocr that answers on port" in said and other in said and "✓ Running" not in said, said
    assert "the last line of the log" in said and "launchctl bootstrap system" in did
    # it answered once and was gone: nothing answers at the end, and no other service is blamed
    with answering(None, other, None) as port:
        code, said, _ = mac.run("install_service.sh", port=port)
    assert code == 1 and "has not answered after" in said and "still not get.ocr" not in said and "✓ Running" not in said, said
    # nothing answers at all: the failure it always reported, with the end of the log
    code, said, _ = mac.run("install_service.sh", port=closed_port())
    assert code == 1 and "has not answered after" in said and "the last line of the log" in said and "✓ Running" not in said, said


def test_the_update_waits_for_this_service_and_no_other(mac):
    other = OTHERS[0][0]
    with answering(OURS) as port:
        code, said, did = mac.run("update.sh", port=port, **proxied())  # (its answer is shown, proxy or not)
    assert code == 0 and "✓ Updated to abc1234" in said and OURS in said and "While get.ocr was starting" not in said, said
    assert "git merge --ff-only origin/main" in did and "launchctl kickstart -k system/my.getride.ocr" in did, did
    with answering(None, None, OURS) as port:  # as after every restart: nothing answers until the service has started
        code, said, _ = mac.run("update.sh", port=port)
    assert code == 0 and "✓ Updated" in said and "While get.ocr was starting" not in said, said
    with answering(*[None] * 29, OURS) as port:  # it is given thirty turns, a minute as before, and no more
        code, said, _ = mac.run("update.sh", port=port)
    assert code == 0 and "✓ Updated" in said, said
    with answering(*[None] * 30, OURS) as port:
        code, said, _ = mac.run("update.sh", port=port)
    assert code == 1 and "has not answered after" in said and "✓ Updated" not in said, said
    with answering(other, other, OURS) as port:  # another program with the same port number answers while get.ocr starts
        code, said, _ = mac.run("update.sh", port=port)
    assert code == 0 and "✓ Updated" in said and "While get.ocr was starting" in said and other in said, said
    with answering(other) as port:
        code, said, _ = mac.run("update.sh", port=port)
    assert code == 1 and "still not get.ocr that answers on port" in said and other in said and "✓ Updated" not in said, said
    assert "the last line of the log" in said
    with answering(other, None) as port:  # it answered once and was gone: nothing answers at the end, and no other service is blamed
        code, said, _ = mac.run("update.sh", port=port)
    assert code == 1 and "has not answered after" in said and "still not get.ocr" not in said and "✓ Updated" not in said, said
    code, said, _ = mac.run("update.sh", port=closed_port())
    assert code == 1 and "has not answered after" in said and "the last line of the log" in said and "✓ Updated" not in said, said
    code, said, did = mac.run("update.sh", port="80 90")
    assert code == 1 and "OCR_PORT must be a port number" in said and did == "", said  # said before anything is fetched


def test_the_public_check_takes_only_this_services_answer(mac):
    with answering(OURS) as port, answering(routes=PUBLIC) as outside:
        code, said, _ = mac.run("check_public.sh", "ocr.example.test", port=port, PUBLIC_PORT=str(outside))
    assert code == 0 and f"✓ The service answers on this Mac (port {port})" in said and "answers from outside" in said, said
    assert "asks for a token" in said and "The API asks for a key" in said and "Ready:" in said, said
    # the service's first answer after a pause can take six seconds: the one try on this Mac waits for it
    with answering(OURS, slow=5.5) as port, answering(routes=PUBLIC) as outside:
        code, said, _ = mac.run("check_public.sh", "ocr.example.test", port=port, PUBLIC_PORT=str(outside))
    assert code == 0 and f"✓ The service answers on this Mac (port {port})" in said and "Ready:" in said, said
    with answering(routes=PUBLIC) as outside:  # the helper takes a public name as check_public.sh does, without https:// in front
        for name in ("ocr.example.test", "ocr.example.test/", "ocr.example.test/health"):
            assert mac.run("who_answers.sh", name, PUBLIC_PORT=str(outside))[:2] == (0, "✓ get.ocr answers at https://ocr.example.test/health\n"), name
    # the public name leads to another service, which answers 200 as well
    with answering(OURS) as port, answering(routes={**PUBLIC, "/health": (200, OTHERS[1][0])}) as outside:
        code, said, _ = mac.run("check_public.sh", "ocr.example.test", port=port, PUBLIC_PORT=str(outside))
    assert code == 1 and "answered 200, not this service" in said and "Ready:" not in said, said
    # on this Mac's port: another service, and nothing
    with answering(OTHERS[0][0]) as port:
        code, said, _ = mac.run("check_public.sh", "ocr.example.test", port=port)
    assert code == 1 and "Another service answers on this Mac" in said and "✓" not in said, said
    code, said, _ = mac.run("check_public.sh", "ocr.example.test", port=closed_port())
    assert code == 1 and "does not answer on this Mac" in said and "✓" not in said, said
    with answering(OURS) as port:  # nothing answers at the public address: said as no answer, once
        code, said, _ = mac.run("check_public.sh", "ocr.example.test", port=port, PUBLIC_PORT=str(closed_port()))
    assert code == 1 and "/health answered 000, not this service" in said and "000000" not in said and "Ready:" not in said, said


def test_the_public_check_tells_each_status_as_it_is_whatever_the_owners_curl_settings(mac, tmp_path):
    """The requests to the public address read the settings file some keep for curl (it may name the proxy that
    leads outside). With "follow redirects" in it, a console behind a sign-in page was reported as readable by
    anyone, "stop the service"; with "fail on errors", the 401 of a service that asks for its key as 401000."""
    home = {"HOME": str(tmp_path), "CURL_HOME": str(tmp_path)}
    (tmp_path / ".curlrc").write_text("fail\n")
    with answering(OURS) as port, answering(routes=PUBLIC) as outside:
        code, said, _ = mac.run("check_public.sh", "ocr.example.test", port=port, PUBLIC_PORT=str(outside), **home)
    assert code == 0 and "asks for a token" in said and "The API asks for a key" in said and "Ready:" in said, said
    (tmp_path / ".curlrc").write_text("location\n")
    behind = {**PUBLIC, "/admin": (302, "", "/signin"), "/admin/api/clients": (302, "", "/signin"), "/signin": (200, "<html>sign in</html>")}
    with answering(OURS) as port, answering(routes=behind) as outside:
        code, said, _ = mac.run("check_public.sh", "ocr.example.test", port=port, PUBLIC_PORT=str(outside), **home)
    assert code == 0 and "The console is not reachable from outside" in said and "answers 302" in said and "Ready:" in said, said
    assert "readable from outside" not in said
    # "save every answer under the name its address ends in": a healthy get.ocr was "not this service", and a file
    # named health was left in the folder the check was called from
    (tmp_path / ".curlrc").write_text("remote-name-all\n")
    with answering(OURS) as port, answering(routes=PUBLIC) as outside:
        code, said, _ = mac.run("check_public.sh", "ocr.example.test", port=port, PUBLIC_PORT=str(outside), cwd=tmp_path, **home)
    assert code == 0 and "answers from outside" in said and "Ready:" in said and not (tmp_path / "health").exists(), said
    # The proxy that leads outside, named in that file and nowhere else: every request to the public address goes
    # through it (the stand-in is that proxy; it is asked what the stand-in Mac's curl makes of the public address).
    through = {"http://127.0.0.1:9" + path: answer for path, answer in PUBLIC.items()}
    with answering(OURS) as port, answering(routes=through) as proxy:
        (tmp_path / ".curlrc").write_text(f'proxy = "http://127.0.0.1:{proxy}"\n')
        code, said, _ = mac.run("check_public.sh", "ocr.example.test", port=port, **{**home, "NO_PROXY": "", "no_proxy": ""})
    assert code == 0 and "answers from outside" in said and "asks for a token" in said and "Ready:" in said, said


def test_the_public_check_does_not_wait_for_ever():
    """An address that takes the call and never says a word: each request of the check has a limit. Five of them at
    twenty seconds are too long to try here, so this holds the script to the limit by its text."""
    asks = [line for line in (SCRIPTS / "check_public.sh").read_text().splitlines() if "%{http_code}" in line]
    assert len(asks) == 1 and " -m 20 " in asks[0], asks


def test_the_answer_is_shown_whatever_the_owners_curl_settings(mac, tmp_path):
    """The installer and the update show get.ocr's answer once it is there. That request too is made without the
    settings file some keep for curl: a setting there sent the answer into a file, and an empty line was shown."""
    home, stray = {"HOME": str(tmp_path), "CURL_HOME": str(tmp_path)}, tmp_path / "answer.txt"
    (tmp_path / ".curlrc").write_text(f'output = "{stray}"\n')
    with answering(OURS) as port:
        for script, good in (("install_service.sh", "✓ Running"), ("update.sh", "✓ Updated")):
            code, said, _ = mac.run(script, port=port, **home)
            assert code == 0 and good in said and OURS in said and not stray.exists(), (script, said)


def test_a_service_installed_on_a_port_of_its_own_is_asked_there(mac):
    """Where another service has 8090, the installer advises a port of its own for get.ocr. The scripts run later,
    without OCR_PORT in front, ask the port in the startup job; they asked 8090 and reported the other service's
    answer as get.ocr's failure."""
    assert mac.run("who_answers.sh", "--port")[:2] == (0, "8090\n")  # not installed: the usual port
    with answering(OURS) as port, answering(routes=PUBLIC) as outside:
        code, said, _ = mac.run("install_service.sh", port=port)
        assert code == 0 and f"on port {port}" in said, said
        assert mac.run("who_answers.sh", "--port")[:2] == (0, f"{port}\n")
        assert mac.run("who_answers.sh", "--port", port=8123)[:2] == (0, "8123\n")  # OCR_PORT in front still decides
        assert mac.run("who_answers.sh")[:2] == (0, f"✓ get.ocr answers at http://127.0.0.1:{port}/health\n")
        code, said, _ = mac.run("update.sh")
        assert code == 0 and "✓ Updated" in said, said
        # the startup job written anew by a tool for such files, which gives every argument a line of its own
        as_written = mac.job.read_text()
        mac.job.write_text(as_written.replace("</string><string>", "</string>\n    <string>"))
        assert "<string>--port</string>\n" in mac.job.read_text() and mac.run("who_answers.sh", "--port")[:2] == (0, f"{port}\n")
        mac.job.write_text(as_written)
        code, said, _ = mac.run("check_public.sh", "ocr.example.test", PUBLIC_PORT=str(outside))
        assert code == 0 and f"(port {port})" in said and "Ready:" in said, said
        code, said, _ = mac.run("install_service.sh")  # a reinstall stays on its port
        assert code == 0 and f"on port {port}" in said, said
    code, said, did = mac.run("install_service.sh", "--uninstall")
    assert code == 0 and "rm -f" in did and mac.run("who_answers.sh", "--port")[:2] == (0, "8090\n"), said
    # A startup job from which no port can be read (written by hand, or kept in another form): the usual port is
    # asked and that is said, once, where the port is worked out; OCR_PORT, which was not given, is not blamed.
    for job in ("<string>--port</string><string>80 90</string>\n", "<string>--port</string>\n<string>80911</string>\n", "bplist00\n"):
        mac.job.write_text(job)
        code, said, _ = mac.run("who_answers.sh", "--port")
        assert code == 0 and said.startswith("8090\n") and "no port could be read from it: asking 8090" in said, said
        assert "OCR_PORT must be" not in said
    # (what answers on 8090 of the machine the test runs on is not this test's matter)
    code, said, _ = mac.run("who_answers.sh", WHO_ANSWERS_TIMEOUT="1")  # the owner asking by hand is told as well
    assert said.count("no port could be read from it: asking 8090") == 1, said
    code, said, _ = mac.run("update.sh", WHO_ANSWERS_TIMEOUT="1")
    assert said.count("no port could be read") == 1, said
    assert "no port could be read" not in mac.run("who_answers.sh", "--word", str(closed_port()))[1]


def test_a_startup_job_that_cannot_be_opened_is_told(mac):
    """The job is there, so get.ocr is installed, on a port this user cannot read: the usual port is asked and that
    is said, as for a job no port can be read from. Asked without a word, another service's answer on the usual
    port was reported as get.ocr's failure."""
    mac.job.write_text("<string>--port</string><string>8123</string>\n")
    mac.job.chmod(0)
    if os.access(mac.job, os.R_OK):
        pytest.skip("this user opens every file (root): nothing here cannot be opened")
    code, said, _ = mac.run("who_answers.sh", "--port")
    assert code == 0 and said.startswith("8090\n") and said.count("no port could be read from it: asking 8090") == 1, said


def test_the_scripts_find_their_checkout_in_a_shell_with_cdpath(mac):
    """With CDPATH set, cd prints the folder it went to: a script that takes its own folder from cd then holds two
    lines for a path, and finds nothing there. And cd looks in CDPATH's folders first: where one of them has a
    "scripts" of its own, the script went there, and would have fetched and merged in the wrong folder."""
    with answering(OURS) as port, answering(routes=PUBLIC) as outside:
        for cdpath in (".:/nowhere", f"{mac.elsewhere}:."):
            for script, args, good in (("install_service.sh", (), "✓ Running"), ("update.sh", (), "✓ Updated"),
                                       ("check_public.sh", ("ocr.example.test",), "Ready:")):
                code, said, _ = mac.run(script, *args, port=port, near=cdpath, PUBLIC_PORT=str(outside))
                assert code == 0 and good in said, (cdpath, said)
