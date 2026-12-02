"""File-request recovery preserves aliases in the real traced OverlayFS view."""
import os

import pytest

from agenttx.conversation import record_tool_record
from agenttx.runtime import AgentTX


def _run(tx, command):
    record = tx.run_tool("shell", ["bash", "-c", command], timeout_s=10)
    assert record.returncode == 0, record.stderr
    record_tool_record(tx.conversation, record, {"cmd": command})
    tx._persist()
    return record


@pytest.mark.parametrize("kind", [
    "lower-dir", "upper-dir", "lower-file", "upper-file", "upper-chain",
    "lower-hard", "upper-hard", "renamed-hard", "deleted-hard",
])
def test_file_recovery_preserves_aliases_and_subsequent_writes(tmp_path, kind):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "real").mkdir()
    (workspace / "real/input").write_text("base")
    directory = kind.endswith("dir")
    hard = kind.endswith("hard")
    alias = "alias/input" if directory else "alias"
    if kind.startswith("lower"):
        if hard:
            os.link(workspace / "real/input", workspace / "alias")
        else:
            (workspace / "alias").symlink_to(
                "real" if directory else "real/input", target_is_directory=directory,
            )
    tx = AgentTX.begin(workspace, session_dir=tmp_path / "session", trace_backend="strace")
    tx.conversation.seed("Use tools.", "Recover the requested file.")
    try:
        if not kind.startswith("lower"):
            if hard:
                _run(tx, "ln real/input alias; ln real/input second")
                if kind == "renamed-hard":
                    _run(tx, "mv alias renamed")
                    alias = "renamed"
            elif kind == "upper-chain":
                _run(tx, "ln -s real directory; ln -s directory/input alias")
            else:
                _run(tx, "ln -s " + ("real" if directory else "real/input") + " alias")
        checkpoint = _run(tx, "true")
        command = "printf wrong > real/input"
        if kind == "deleted-hard":
            command += "; rm alias"
        producer = _run(tx, command)
        keep = _run(tx, "printf independent > keep.txt")
        read_path = "second" if kind == "deleted-hard" else alias
        consumer = _run(tx, f"cat {read_path} > derived.txt")
        assert producer.step_id in consumer.parents

        # The only recovery hint is a file path; no manual read annotations.
        outcome = tx.recover_file([read_path], checkpoint_step=checkpoint.step_id)
        assert outcome.applied and outcome.audit["valid"], outcome
        assert {producer.step_id, consumer.step_id} <= set(outcome.plan.required_step_ids)
        assert keep.step_id not in outcome.plan.required_step_ids
        assert producer.step_id not in tx.conversation.active_step_ids()
        assert consumer.step_id not in tx.conversation.active_step_ids()
        check = _run(tx, f"cat real/input; printf '|'; cat {alias}; "
                     "printf '|'; cat keep.txt; test ! -e derived.txt")
        assert check.stdout == "base|base|independent"
        if hard:
            # Equal bytes alone would miss a split hard-link group.
            _run(tx, f"test real/input -ef {alias}")
            if not kind.startswith("lower"):
                _run(tx, "test real/input -ef second")
        _run(tx, f"printf next > {alias}; test \"$(cat real/input)\" = next")
        assert (workspace / "real/input").read_text() == "base"
    finally:
        tx.close(destroy=True)
