"""The real Make/Python/Node bridge belongs to the stack lane, not Node-only CI."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def available_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def test_make_build_start_relative_web_dir_without_implicit_rebuild(tmp_path):
    node = shutil.which("node")
    assert node, "Stack tests require the pinned Node from web-next/.nvmrc"
    app = tmp_path / "web-next"
    app.mkdir()
    (app / "page.tsx").write_text("fixture page")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "web-next/page.tsx"], cwd=tmp_path, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "fixture",
        ],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    npm = tmp_path / "fake-npm"
    npm.write_text(
        f"#!{node}\n"
        + """
const fs = require('node:fs'); const path = require('node:path'); const http = require('node:http');
if (process.argv[3] === 'build') {
  if (process.env.FAKE_BUILD_FAIL) process.exit(7);
  const dist = process.env.NEXT_DIST_DIR;
  fs.mkdirSync(path.join(dist, 'standalone'), {recursive:true});
  fs.writeFileSync(path.join(dist, 'BUILD_ID'), 'test');
  fs.writeFileSync(path.join(dist, 'standalone/server.js'), '// test');
  process.exit(0);
}
const port = Number(process.argv[process.argv.indexOf('--port')+1]);
const server = http.createServer((req,res) => {
  if (req.url === '/_venom/ready' && req.headers['x-venom-start-token'] === process.env.VENOM_UI_START_TOKEN) res.end(process.env.VENOM_UI_START_TOKEN);
  else { res.statusCode=503; res.end('not ready'); }
});
server.listen(port, '127.0.0.1');
process.on('SIGTERM', () => server.close(() => process.exit(0)));
"""
    )
    npm.chmod(0o700)
    env_file = tmp_path / "test.env"
    web_port, api_port = available_port(), available_port()
    env_file.write_text(
        f"ENVIRONMENT_ROLE=dev\nWEB_HOST=127.0.0.1\nWEB_PORT={web_port}\nPORT={api_port}\n"
    )
    pid = tmp_path / "run/ui.pid"
    args = [
        "make",
        "--no-print-directory",
        "ENVIRONMENT=dev",
        "PROFILE=full",
        f"PYTHON_BIN={sys.executable}",
        f"ENV_FILE={env_file}",
        f"WEB_DIR={os.path.relpath(app, ROOT)}",
        f"WEB_PID_FILE={pid}",
        f"WEB_LOG={tmp_path}/logs/ui.log",
        f"NPM={npm}",
    ]
    env = {**os.environ, "WEB_READY_TIMEOUT_SEC": "10"}
    # Preserve the caller's tools; isolate profile/provider configuration from local fixtures.
    for key in (
        "ENV_FILE",
        "WEB_HOST",
        "PORT",
        "WEB_PORT",
        "WEB_API_PROXY_TARGET",
        "VENOM_VARIANT",
        "PROFILE",
        "ENVIRONMENT",
        "ENVIRONMENT_ROLE",
        "API_PROXY_TARGET",
        "NEXT_DIST_DIR",
        "VENOM_RUNTIME_PROFILE",
        "VENOM_STACK_RESOLVED",
        "MAKEFLAGS",
        "MFLAGS",
    ):
        env.pop(key, None)
    try:
        build = subprocess.run(
            [*args, "web-build"],
            cwd=ROOT,
            env=env,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert build.returncode == 0, build.stderr
        # If start attempts another build, the fake fails. Only a prepared artifact is allowed.
        start = subprocess.run(
            [*args, "web"],
            cwd=ROOT,
            env={**env, "FAKE_BUILD_FAIL": "1"},
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert start.returncode == 0, start.stderr
        assert int(pid.read_text()) > 1
        receipt = json.loads(Path(str(pid) + ".identity.json").read_text())
        assert receipt["pid"] == int(pid.read_text())
        assert json.loads(receipt["identity"])["host"] == "127.0.0.1"
    finally:
        stop = subprocess.run(
            [*args, "web-stop"],
            cwd=ROOT,
            env=env,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert stop.returncode == 0, stop.stderr
    assert not pid.exists()
    assert not Path(str(pid) + ".identity.json").exists()


@pytest.mark.parametrize(
    ("target", "arguments"),
    [
        ("start-studio", ["start"]),
        ("status-studio", ["status"]),
        ("stop-studio", ["stop"]),
        ("stack-plan", ["plan"]),
        ("web", ["component", "web"]),
        ("web-stop", ["component", "web-stop"]),
        ("api", ["component", "api"]),
        ("api-dev", ["component", "api-dev"]),
        ("api-stop", ["component", "api-stop"]),
    ],
)
@pytest.mark.parametrize(
    "origin", ["defaults", "dotenv", "environment", "command-line"]
)
def test_make_stack_uses_configured_network_settings(
    tmp_path, origin, target, arguments
):
    env_file = tmp_path / "studio.env"
    values = "ENVIRONMENT_ROLE=dev\nHOST=127.0.0.1\nWEB_HOST=127.0.0.1\n"
    if origin != "defaults":
        values += "PORT=8812\nWEB_PORT=3312\nAPI_PROXY_TARGET=http://127.0.0.1:8812\n"
    env_file.write_text(values)
    inspector = tmp_path / "inspect-start"
    inspector.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "sys.path.insert(0, os.getcwd())\n"
        "from scripts.dev.stack_profile import ROOT, resolve\n"
        f"assert sys.argv[1:] == ['scripts/dev/stack_profile.py', *{arguments!r}]\n"
        "config = resolve(ROOT, os.environ)\n"
        "keys = ('VENOM_VARIANT', 'HOST', 'WEB_HOST', 'PORT', 'WEB_PORT', 'API_PROXY_TARGET')\n"
        "print(json.dumps([config.get(k) for k in keys]))\n"
    )
    inspector.chmod(0o700)
    env = dict(os.environ)
    for key in (
        "HOST",
        "WEB_HOST",
        "PORT",
        "WEB_PORT",
        "API_PROXY_TARGET",
        "WEB_API_PROXY_TARGET",
        "VENOM_VARIANT",
        "MAKEFLAGS",
        "MFLAGS",
    ):
        env.pop(key, None)
    args = [
        "make",
        "--no-print-directory",
        target,
        "ENVIRONMENT=dev",
        f"ENV_FILE={env_file}",
        f"PYTHON_BIN={inspector}",
    ]
    hosts = ["127.0.0.1", "127.0.0.1"]
    ports = ["8000", "3000"] if origin == "defaults" else ["8812", "3312"]
    if origin in {"environment", "command-line"}:
        env.update(HOST="127.0.0.2", WEB_HOST="127.0.0.3", PORT="8813", WEB_PORT="3313")
        hosts, ports = ["127.0.0.2", "127.0.0.3"], ["8813", "3313"]
    if origin == "command-line":
        args += ["HOST=127.0.0.4", "WEB_HOST=127.0.0.5", "PORT=8814", "WEB_PORT=3314"]
        hosts, ports = ["127.0.0.4", "127.0.0.5"], ["8814", "3314"]
    variant = "studio" if target.endswith("-studio") else "venom"
    expected = [variant, *hosts, *ports, f"http://127.0.0.1:{ports[0]}"]

    result = subprocess.run(
        args, cwd=ROOT, env=env, check=True, capture_output=True, text=True, timeout=20
    )
    assert json.loads(result.stdout.splitlines()[-1]) == expected
