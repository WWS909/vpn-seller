"""Configuration changes on a running VPN Seller Node with a simulated Xray."""
import importlib.util
import json
import os
import socket
import subprocess
import sys
import uuid
from contextlib import ExitStack
from pathlib import Path

import pytest

from test_node import AGENT, Agent, _panel, _spec


@pytest.fixture
def running(tmp_path):
    a = Agent(tmp_path / "node")
    try:
        yield a, _panel(a)
    finally:
        a.stop()


def state(a):
    return json.loads((a.dir / "state" / "state.json").read_text())


def test_config_preflight_keeps_secrets_and_counters(running):
    from app.providers import PanelError

    a, panel = running
    client = _spec("tg42")
    panel.ensure(client)
    before, saved = a.conf.read_bytes(), state(a)
    restarts = a.xray()["restarts"]
    a.poke(reject_config=True, stats={"tg42": {"downlink": 45}})
    with pytest.raises(PanelError, match="config check failed") as err:
        panel.settings({"new_keys": True, "tcp_port": 8444})
    assert "simulated-secret" not in str(err.value)
    assert a.conf.read_bytes() == before and not list(a.conf.parent.glob(".node-*"))
    assert a.xray()["restarts"] == restarts
    assert panel.usage(client) == 45 and state(a)["traffic"]["tg42"]["down"] == 45
    assert state(a)["reality"] == saved["reality"]
    assert panel.info(fresh=True)["inbounds"][0]["pbk"] == saved["reality"]["public"]
    # Re-running the installer must not persist rejected ports either.
    a.poke(reject_config=True)
    job = subprocess.run([sys.executable, str(a.agent), "init", "--tcp-port", "9000"],
                         env=a.env, capture_output=True, text=True)
    assert job.returncode != 0 and "simulated-secret" not in job.stderr
    assert a.conf.read_bytes() == before and state(a)["inbounds"] == saved["inbounds"]


@pytest.mark.parametrize("failure", [{"reject_restarts": 1}, {"die_on_start": True}])
def test_bad_chain_restarts_previous_config(running, failure):
    from app.providers import PanelError

    a, panel = running
    client = _spec("tg43")
    panel.ensure(client)
    before, saved = a.conf.read_bytes(), state(a)
    a.poke(stats={"tg43": {"uplink": 55}}, **failure)
    with pytest.raises(PanelError, match="rolled back") as err:
        panel.set_chain({"address": "exit.example", "port": 443, "sni": "example.org",
                         "uuid": str(uuid.uuid4()), "public": saved["reality"]["public"],
                         "short_id": "aa", "network": "tcp"})
    assert "simulated-secret" not in str(err.value)
    assert panel.info(fresh=True)["role"] == "exit" and state(a)["chain"] is None
    assert state(a)["traffic"]["tg43"]["up"] == 55 and panel.usage(client) == 55
    assert a.xray()["running"] and a.xray()["users"]["vless-tcp"]["tg43"] == client.uuid
    assert a.conf.read_bytes() == before and not list(a.conf.parent.glob(".node-*"))
    # The next successful change must start from the old working configuration.
    assert panel.settings({"tcp_port": 9000})["role"] == "exit"
    assert state(a)["inbounds"]["tcp"]["port"] == 9000
    assert state(a)["clients"] == saved["clients"]


def test_rollback_failure_is_not_reported_as_success(running):
    from app.providers import PanelError

    a, panel = running
    before, saved = a.conf.read_bytes(), state(a)
    a.poke(reject_restarts=2)
    with pytest.raises(PanelError, match="rollback failed"):
        panel.settings({"new_keys": True})
    assert not a.xray()["running"] and a.conf.read_bytes() == before
    assert state(a) == saved
    assert "rollback failed" in panel.info(fresh=True)["last_error"]
    panel.restart()
    assert a.xray()["running"] and a.conf.read_bytes() == before


def test_config_is_private_on_init_and_upgrade(running):
    a, panel = running
    assert a.conf.stat().st_mode & 0o777 == 0o600
    panel.ensure(_spec("tg44"))
    assert a.conf.stat().st_mode & 0o777 == 0o600
    a.stop()
    before = a.conf.read_bytes()
    restarts = a.xray()["restarts"]
    a.conf.chmod(0o644)
    a.env["BN_XRAY_GROUP"] = str(os.getegid())
    a.start()
    assert a.conf.stat().st_mode & 0o777 == 0o640 and a.conf.stat().st_gid == os.getegid()
    assert a.conf.read_bytes() == before and a.xray()["restarts"] == restarts
    panel.settings({"new_keys": True})
    assert a.conf.stat().st_mode & 0o777 == 0o640


@pytest.fixture
def node():
    spec = importlib.util.spec_from_file_location("node", AGENT)
    node = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(node)
    return node


def test_systemd_uses_primary_or_explicit_group(monkeypatch, node):
    import pwd

    monkeypatch.delenv("BN_XRAY_GROUP", raising=False)
    monkeypatch.setattr(node, "RESTART_CMD", node.SYSTEMD_RESTART)
    monkeypatch.setattr(node.os, "geteuid", lambda: 0)
    monkeypatch.setattr(node.subprocess, "check_output",
                        lambda *a, **k: "User=nobody\nGroup=\nDynamicUser=no\n")
    assert node.config_group() == pwd.getpwnam("nobody").pw_gid
    monkeypatch.setattr(node.subprocess, "check_output",
                        lambda *a, **k: "User=nobody\nGroup=0\nDynamicUser=no\n")
    assert node.config_group() == 0


@pytest.mark.skipif(not os.getenv("XRAY_TEST_BIN"), reason="set XRAY_TEST_BIN to run the real node")
def test_real_xray_rolls_back_when_port_is_in_use(tmp_path, node, monkeypatch):
    """The CLI validates this config, but the service cannot bind the new port."""
    node.XRAY_BIN = str(Path(os.environ["XRAY_TEST_BIN"]).resolve())
    node.XRAY_CONF = str(tmp_path / "config.json")
    node.STATE_FILE = str(tmp_path / "state.json")
    node.RESTART_CMD = "test-supervisor"
    monkeypatch.delenv("BN_XRAY_GROUP", raising=False)
    with ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(3)]
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        api, tcp, busy = [sock.getsockname()[1] for sock in sockets]
        sockets[2].listen()
        node.API_ADDR = f"127.0.0.1:{api}"
        state = node.new_state("127.0.0.1", "example.org")
        state["inbounds"]["tcp"]["port"] = tcp
        state["inbounds"]["xhttp"]["enabled"] = False
        state["reality"]["target"] = "127.0.0.1:443"
        agent = node.Node(state)
        proc = None

        def stop():
            if proc is not None:
                proc.terminate()
                proc.wait(timeout=10)

        def restart():
            nonlocal proc
            stop()
            cfg = json.loads(Path(node.XRAY_CONF).read_text())
            for inbound in cfg["inbounds"]:
                inbound["listen"] = "127.0.0.1"
            (tmp_path / "loopback.json").write_text(json.dumps(cfg))
            proc = subprocess.Popen([node.XRAY_BIN, "run", "-c", "loopback.json"], cwd=tmp_path,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        stack.callback(stop)
        node.restart_xray = restart
        sockets[0].close()
        sockets[1].close()
        agent.apply_full(initial=True)
        node.verify_xray()
        original = Path(node.XRAY_CONF).read_bytes()
        with pytest.raises(node.AgentError, match="rolled back"):
            agent.settings({"tcp_port": busy, "new_keys": True})
        assert Path(node.XRAY_CONF).read_bytes() == original
        assert node.load_state() == agent.state == state
        with socket.create_connection(("127.0.0.1", tcp), timeout=1):
            pass
