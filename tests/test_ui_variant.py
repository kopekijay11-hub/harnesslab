"""Variant builder API: save round-trip, overwrite refusal, invalid refusal,
no ollama provider. Hermetic (temp project root)."""

import json
import os

import pytest

import harnesslab.ui_server as ui_mod
from tests.test_ui_server import _start_server


def _save(port, token, payload):
    import urllib.request
    import urllib.error
    url = "http://127.0.0.1:%d/api/harness/save" % port
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data,
                                 headers={"X-HarnessLab-Token": token,
                                          "Content-Type": "application/json"},
                                 method="POST")
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _harnesses(port, token):
    import urllib.request
    req = urllib.request.Request("http://127.0.0.1:%d/api/harnesses?token=%s" % (port, token),
                                 headers={"X-HarnessLab-Token": token})
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read().decode("utf-8"))["harnesses"]


def _base_payload():
    return {
        "name": "my-variant",
        "version": "1.0.0",
        "instructions": "Do the thing.",
        "approval_before_write": True,
        "tools_allowed": ["read_file", "write_file"],
        "max_steps": 10,
        "max_seconds": 60,
        "sensors": [{"type": "output_contains", "text": "done"}],
        "provider": "scripted",
        "model_id": "scripted-local",
    }


def test_save_variant_round_trip_validates_and_appears(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    status, result = _save(port, token, _base_payload())
    assert status == 200, (status, result)
    assert result["name"] == "my-variant"
    assert result["path"].endswith("examples/my-variant.json")
    # saved file is inside the (monkeypatched) project examples dir
    assert os.path.exists(os.path.join(root, result["path"]))
    # file validates against the schema (re-loadable)
    harnesses = [h["path"] for h in _harnesses(port, token)]
    assert result["path"] in harnesses
    loaded = json.load(open(os.path.join(root, result["path"]), "r", encoding="utf-8"))
    assert loaded["name"] == "my-variant"
    assert loaded["model"]["provider"] == "scripted"
    assert loaded["sensors"] == [{"type": "output_contains", "text": "done"}]


def test_save_variant_overwrite_refused(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    status, result = _save(port, token, _base_payload())
    assert status == 200
    status, result = _save(port, token, _base_payload())
    assert status == 400, (status, result)
    err = result.get("error", "").lower()
    assert "overwrite" in err or "refus" in err


def test_save_variant_invalid_budget_refused(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    payload = _base_payload()
    payload["max_steps"] = 0
    status, result = _save(port, token, payload)
    assert status == 400, (status, result)
    assert "max_steps" in result.get("error", "")


def test_save_variant_invalid_sensor_refused(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    payload = _base_payload()
    payload["sensors"] = [{"type": "not-a-real-sensor", "text": "x"}]
    status, result = _save(port, token, payload)
    assert status == 400, (status, result)


def test_builder_cannot_set_provider_ollama(tmp_path, monkeypatch):
    server, port, token, root = _start_server(tmp_path, monkeypatch)
    payload = _base_payload()
    payload["provider"] = "ollama"
    status, result = _save(port, token, payload)
    assert status == 400, (status, result)
    err = result.get("error", "").lower()
    assert "ollama" in err
    # ollama is also refused by the ollama gate on run/scorecard
    assert "read-only" in err
