from types import SimpleNamespace

import pytest
from nornir_operations.config import (
    CommitConfigInput,
    CommitConfigOutput,
    ConfigureInput,
    ConfirmCommitInput,
    ConfirmCommitOutput,
    DiffConfigInput,
    DiscardConfigInput,
    GetCommitStatusInput,
    GetCommitStatusOutput,
    LoadConfigInput,
    LoadConfigOutput,
    RollbackConfigInput,
    RollbackConfigOutput,
)
from nornir_operations.exceptions import (
    CandidateAlreadyLoaded,
    CommitConfigError,
    DeviceRejectedError,
    LoadConfigError,
    NoCandidateLoaded,
    NoPendingCommit,
    PendingCommitExists,
    RollbackConfigError,
    UnsupportedInput,
)
from nornir_operations.getters import GetConfigInput, GetConfigOutput

from nornir_scrapli.operations import rules
from nornir_scrapli.operations._io import Send, run_sync
from nornir_scrapli.operations.platforms.base import (
    DeviceRejected,
    PendingCommit,
    RollbackUnavailable,
)
from nornir_scrapli.operations.state import Candidate, OperationState

from .scripted import drive


class FakePlatform:
    """Platform that records its calls and yields one `Send` per call."""

    name = "fake"

    def __init__(
        self,
        *,
        has_startup=True,
        supports_message=False,
        revert_problem=None,
        message_problem=None,
        load_rejects=None,
        commit_rejects=None,
        rollback_rejects=None,
        rollback_unavailable=False,
        pending=False,
        device_diff="+ hostname r2",
        changed=True,
        running="hostname r1\n",
        discard_fails=False,
        rejects=None,
    ):
        self.has_startup = has_startup
        self.supports_message = supports_message
        self.revert_problem = revert_problem
        self.message_problem_text = message_problem
        self.load_rejects = load_rejects
        self.commit_rejects = commit_rejects
        self.rollback_rejects = rollback_rejects
        self.rollback_unavailable = rollback_unavailable
        self.pending = pending
        self.device_diff = device_diff
        self.changed = changed
        self.running = running
        self.discard_fails = discard_fails
        self.rejects = rejects or {}
        self.calls = []
        self.args = {}

    def _step(self, name, **kwargs):
        self.calls.append(name)
        self.args[name] = kwargs
        yield Send(name)
        if name in self.rejects:
            raise DeviceRejected(self.rejects[name])

    def revert_in_problem(self, revert_in, replace):
        return self.revert_problem

    def message_problem(self, message):
        return self.message_problem_text

    def load(self, candidate):
        yield from self._step("load", candidate=candidate)
        if self.load_rejects is not None:
            raise DeviceRejected(self.load_rejects)
        candidate.session = "session-1"

    def diff(self, candidate):
        yield from self._step("diff", candidate=candidate)
        return self.device_diff, self.changed

    def discard(self, candidate):
        yield from self._step("discard", candidate=candidate)
        if self.discard_fails:
            raise DeviceRejected("% discard failed")

    def commit(self, candidate, message, revert_in, save):
        yield from self._step(
            "commit", candidate=candidate, message=message, revert_in=revert_in, save=save
        )
        if self.commit_rejects is not None:
            raise DeviceRejected(self.commit_rejects)
        if revert_in is not None:
            self.pending = True

    def pending_commit(self, candidate):
        yield from self._step("pending_commit", candidate=candidate)
        return PendingCommit(session="pending-1") if self.pending else None

    def confirm(self, pending):
        yield from self._step("confirm", pending=pending)
        self.pending = False

    def cancel_pending(self, pending):
        yield from self._step("cancel_pending", pending=pending)
        self.pending = False

    def rollback(self):
        yield from self._step("rollback")
        if self.rollback_unavailable:
            raise RollbackUnavailable("no rollback file")
        if self.rollback_rejects is not None:
            raise DeviceRejected(self.rollback_rejects)

    def save_startup(self):
        yield from self._step("save_startup")

    def read_config(self, source, candidate):
        yield from self._step("read_config", source=source, candidate=candidate)
        return self.running if source != "candidate" else candidate.config

    def clean(self, config):
        return config.replace("! timestamp\n", "")


# load_config


def test_load_stores_candidate_with_platform_session():
    state = OperationState()
    fake = FakePlatform()
    output, sent = drive(rules.load_config(state, fake, LoadConfigInput(config="x", replace=True)))
    assert output == LoadConfigOutput(replace=True)
    assert state.candidate == Candidate("x", True, session="session-1")
    assert sent == [Send("load")]


def test_load_with_candidate_raises_already_loaded():
    state = OperationState(candidate=Candidate("old", False))
    fake = FakePlatform()
    with pytest.raises(CandidateAlreadyLoaded) as e:
        drive(rules.load_config(state, fake, LoadConfigInput(config="x")))
    assert e.value.operation == "load_config"
    assert fake.calls == [] and state.candidate.config == "old"


def test_load_rejected_raises_load_error_and_keeps_state():
    state = OperationState()
    fake = FakePlatform(load_rejects="% Invalid input")
    with pytest.raises(LoadConfigError) as e:
        drive(rules.load_config(state, fake, LoadConfigInput(config="x")))
    assert e.value.device_output == "% Invalid input" and e.value.operation == "load_config"
    assert state.candidate is None


# diff_config


def test_diff_without_candidate_raises():
    with pytest.raises(NoCandidateLoaded):
        drive(rules.diff_config(OperationState(), FakePlatform(), DiffConfigInput()))


def test_diff_merge_has_device_diff_only():
    state = OperationState(candidate=Candidate("hostname r2\n", False))
    fake = FakePlatform()
    output, _ = drive(rules.diff_config(state, fake, DiffConfigInput()))
    assert output.device_diff == "+ hostname r2" and output.changed is True
    assert output.unified_diff is None and output.additions is None
    assert output.subtractions is None
    assert fake.calls == ["diff"]


def test_diff_replace_adds_client_diff_of_cleaned_configs():
    candidate = Candidate("! timestamp\nhostname r2\n", True)
    state = OperationState(candidate=candidate)
    fake = FakePlatform(running="! timestamp\nhostname r1\n")
    output, _ = drive(rules.diff_config(state, fake, DiffConfigInput()))
    assert fake.calls == ["diff", "read_config"]
    assert fake.args["read_config"] == {"source": "running", "candidate": candidate}
    assert output.additions == ["hostname r2"] and output.subtractions == ["hostname r1"]
    assert output.unified_diff.startswith("--- running\n+++ candidate")


# discard_config


def test_discard_without_candidate_reports_false():
    fake = FakePlatform()
    output, _ = drive(rules.discard_config(OperationState(), fake, DiscardConfigInput()))
    assert output.discarded is False and fake.calls == []


def test_discard_removes_candidate():
    state = OperationState(candidate=Candidate("x", False))
    fake = FakePlatform()
    output, _ = drive(rules.discard_config(state, fake, DiscardConfigInput()))
    assert output.discarded is True and state.candidate is None and fake.calls == ["discard"]


# commit_config


def test_commit_without_candidate_raises():
    fake = FakePlatform()
    with pytest.raises(NoCandidateLoaded) as e:
        drive(rules.commit_config(OperationState(), fake, CommitConfigInput()))
    assert e.value.operation == "commit_config" and fake.calls == []


def test_commit_with_pending_commit_raises_and_keeps_candidate():
    state = OperationState(candidate=Candidate("x", False))
    fake = FakePlatform(pending=True)
    with pytest.raises(PendingCommitExists):
        drive(rules.commit_config(state, fake, CommitConfigInput()))
    assert state.candidate is not None and fake.calls == ["pending_commit"]
    assert fake.args["pending_commit"] == {"candidate": state.candidate}


def test_commit_message_unsupported_keeps_candidate():
    state = OperationState(candidate=Candidate("x", False))
    fake = FakePlatform(supports_message=False)
    with pytest.raises(UnsupportedInput) as e:
        drive(rules.commit_config(state, fake, CommitConfigInput(message="CHG-1")))
    assert e.value.field == "message" and state.candidate is not None
    # Refused before any device command, including the read of the pending commit.
    assert fake.calls == []


def test_commit_message_the_platform_cannot_send_is_refused_before_any_command():
    state = OperationState(candidate=Candidate("x", False))
    fake = FakePlatform(supports_message=True, message_problem="cannot hold a line break")
    with pytest.raises(UnsupportedInput) as e:
        drive(rules.commit_config(state, fake, CommitConfigInput(message="a\nb")))
    assert e.value.field == "message" and e.value.reason == "cannot hold a line break"
    assert state.candidate is not None and fake.calls == []


def test_commit_saves_and_clears_candidate():
    candidate = Candidate("x", False)
    state = OperationState(candidate=candidate)
    fake = FakePlatform(supports_message=True)
    output, _ = drive(rules.commit_config(state, fake, CommitConfigInput(message="CHG-1")))
    assert output == CommitConfigOutput(pending_confirmation=False, saved=True)
    assert fake.args["commit"] == {
        "candidate": candidate,
        "message": "CHG-1",
        "revert_in": None,
        "save": True,
    }
    assert state.candidate is None and state.last_commit_saved is True


def test_commit_save_false_records_it():
    state = OperationState(candidate=Candidate("x", False))
    fake = FakePlatform()
    output, _ = drive(rules.commit_config(state, fake, CommitConfigInput(save=False)))
    assert output.saved is False and fake.args["commit"]["save"] is False
    assert state.last_commit_saved is False


def test_commit_without_startup_does_not_save():
    state = OperationState(candidate=Candidate("x", False))
    fake = FakePlatform(has_startup=False)
    output, _ = drive(rules.commit_config(state, fake, CommitConfigInput()))
    assert output.saved is False and fake.args["commit"]["save"] is False


def test_commit_rejected_clears_candidate_and_raises_commit_error():
    state = OperationState(candidate=Candidate("x", False))
    fake = FakePlatform(commit_rejects="% Error")
    with pytest.raises(CommitConfigError) as e:
        drive(rules.commit_config(state, fake, CommitConfigInput()))
    assert e.value.device_output == "% Error" and state.candidate is None


def test_commit_unsupported_input_keeps_candidate():
    state = OperationState(candidate=Candidate("x", False))
    fake = FakePlatform(revert_problem="multiples of 60")
    with pytest.raises(UnsupportedInput) as e:
        drive(rules.commit_config(state, fake, CommitConfigInput(revert_in=90)))
    assert e.value.field == "revert_in" and state.candidate is not None
    # Refused before any device command, including the read of the pending commit.
    assert fake.calls == []


def test_commit_with_revert_in_does_not_save():
    state = OperationState(candidate=Candidate("x", False))
    fake = FakePlatform()
    output, _ = drive(rules.commit_config(state, fake, CommitConfigInput(revert_in=300)))
    assert output == CommitConfigOutput(pending_confirmation=True, saved=False)
    assert fake.args["commit"]["save"] is False and fake.args["commit"]["revert_in"] == 300
    assert state.pending_save is True and state.last_commit_saved is None


# confirm_commit


def test_confirm_without_pending_commit_raises():
    fake = FakePlatform()
    with pytest.raises(NoPendingCommit):
        drive(rules.confirm_commit(OperationState(), fake, ConfirmCommitInput()))
    assert fake.calls == ["pending_commit"]
    assert fake.args["pending_commit"] == {"candidate": None}


@pytest.mark.parametrize(("pending_save", "saved"), [(True, True), (None, True), (False, False)])
def test_confirm_saves_unless_commit_had_save_false(pending_save, saved):
    state = OperationState(pending_save=pending_save)
    fake = FakePlatform(pending=True)
    output, _ = drive(rules.confirm_commit(state, fake, ConfirmCommitInput()))
    assert output == ConfirmCommitOutput(saved=saved)
    expected = ["pending_commit", "confirm"] + (["save_startup"] if saved else [])
    assert fake.calls == expected
    assert fake.args["confirm"] == {"pending": PendingCommit(session="pending-1")}
    assert state.last_commit_saved is saved and state.pending_save is None


def test_confirm_without_startup_does_not_save():
    fake = FakePlatform(pending=True, has_startup=False)
    output, _ = drive(rules.confirm_commit(OperationState(), fake, ConfirmCommitInput()))
    assert output.saved is False and "save_startup" not in fake.calls


# rollback_config


def test_rollback_cancels_pending_commit_and_follows_its_save_flag():
    state = OperationState(pending_save=False, last_commit_saved=True)
    fake = FakePlatform(pending=True)
    output, _ = drive(rules.rollback_config(state, fake, RollbackConfigInput()))
    assert output == RollbackConfigOutput(cancelled_pending_commit=True)
    assert fake.calls == ["pending_commit", "cancel_pending"]
    assert fake.args["pending_commit"] == {"candidate": None}
    assert state.pending_save is None


def test_rollback_without_pending_commit_rolls_back_and_saves():
    state = OperationState(last_commit_saved=True)
    fake = FakePlatform()
    output, _ = drive(rules.rollback_config(state, fake, RollbackConfigInput()))
    assert output.cancelled_pending_commit is False
    assert fake.calls == ["pending_commit", "rollback", "save_startup"]


def test_rollback_after_commit_with_save_false_does_not_save():
    fake = FakePlatform()
    drive(
        rules.rollback_config(OperationState(last_commit_saved=False), fake, RollbackConfigInput())
    )
    assert fake.calls == ["pending_commit", "rollback"]


def test_rollback_in_new_process_saves():
    fake = FakePlatform()
    drive(rules.rollback_config(OperationState(), fake, RollbackConfigInput()))
    assert fake.calls == ["pending_commit", "rollback", "save_startup"]


def test_rollback_without_startup_does_not_save():
    fake = FakePlatform(has_startup=False)
    drive(rules.rollback_config(OperationState(), fake, RollbackConfigInput()))
    assert fake.calls == ["pending_commit", "rollback"]


def test_rollback_unavailable_raises_rollback_error():
    fake = FakePlatform(rollback_unavailable=True)
    with pytest.raises(RollbackConfigError) as e:
        drive(rules.rollback_config(OperationState(), fake, RollbackConfigInput()))
    assert e.value.operation == "rollback_config"
    assert "save_startup" not in fake.calls


def test_rollback_rejected_raises_rollback_error():
    fake = FakePlatform(rollback_rejects="% Error")
    with pytest.raises(RollbackConfigError) as e:
        drive(rules.rollback_config(OperationState(), fake, RollbackConfigInput()))
    assert e.value.device_output == "% Error"


@pytest.mark.parametrize(
    ("operation", "params"),
    [("confirm_commit", ConfirmCommitInput()), ("rollback_config", RollbackConfigInput())],
)
def test_confirm_and_rollback_with_candidate_raise_already_loaded(operation, params):
    candidate = Candidate("x", False)
    state = OperationState(candidate=candidate, pending_save=True, last_commit_saved=True)
    fake = FakePlatform(pending=True)
    with pytest.raises(CandidateAlreadyLoaded) as e:
        drive(getattr(rules, operation)(state, fake, params))
    assert e.value.operation == operation
    assert fake.calls == []
    assert state == OperationState(candidate=candidate, pending_save=True, last_commit_saved=True)


# get_commit_status


@pytest.mark.parametrize("pending", [True, False])
def test_get_commit_status_reads_device(pending):
    candidate = Candidate("x", False)
    fake = FakePlatform(pending=pending)
    output, _ = drive(
        rules.get_commit_status(OperationState(candidate=candidate), fake, GetCommitStatusInput())
    )
    assert output == GetCommitStatusOutput(pending_confirmation=pending, revert_in=None)
    assert fake.args["pending_commit"] == {"candidate": candidate}


# configure


def test_configure_commits_change():
    state = OperationState()
    fake = FakePlatform()
    output, _ = drive(rules.configure(state, fake, ConfigureInput(config="x"), dry_run=False))
    assert output.committed is True and output.saved is True
    assert output.pending_confirmation is False
    assert output.diff.device_diff == "+ hostname r2" and output.diff.changed is True
    assert fake.calls == ["load", "diff", "pending_commit", "commit"]
    assert state.candidate is None and state.last_commit_saved is True


def test_configure_passes_commit_inputs():
    fake = FakePlatform(supports_message=True)
    output, _ = drive(
        rules.configure(
            OperationState(),
            fake,
            ConfigureInput(config="x", message="CHG-1", revert_in=300, save=True),
            dry_run=False,
        )
    )
    assert output.pending_confirmation is True and output.saved is False
    assert fake.args["commit"]["message"] == "CHG-1"
    assert fake.args["commit"]["revert_in"] == 300


def test_configure_dry_run_discards_and_reports_changed():
    state = OperationState()
    fake = FakePlatform()
    output, _ = drive(rules.configure(state, fake, ConfigureInput(config="x"), dry_run=True))
    assert output.committed is False and output.diff.changed is True
    assert output.pending_confirmation is False and output.saved is False
    assert fake.calls == ["load", "diff", "discard"] and state.candidate is None


def test_configure_without_change_discards():
    state = OperationState()
    fake = FakePlatform(device_diff="", changed=False)
    output, _ = drive(rules.configure(state, fake, ConfigureInput(config="x"), dry_run=False))
    assert output.committed is False and output.diff.changed is False
    assert fake.calls == ["load", "diff", "discard"] and state.candidate is None


def test_configure_replace_fills_client_diff():
    fake = FakePlatform()
    output, _ = drive(
        rules.configure(
            OperationState(), fake, ConfigureInput(config="hostname r2\n", replace=True), True
        )
    )
    assert output.diff.additions == ["hostname r2"]


def test_configure_failure_after_load_discards_then_raises():
    state = OperationState()
    fake = FakePlatform(revert_problem="multiples of 60")
    with pytest.raises(UnsupportedInput) as e:
        drive(rules.configure(state, fake, ConfigureInput(config="x", revert_in=90), False))
    assert e.value.operation == "configure" and e.value.field == "revert_in"
    assert fake.calls == ["load", "diff", "discard"]
    assert state.candidate is None


def test_configure_pending_commit_discards_then_raises():
    state = OperationState()
    fake = FakePlatform(pending=True)
    with pytest.raises(PendingCommitExists) as e:
        drive(rules.configure(state, fake, ConfigureInput(config="x"), dry_run=False))
    assert e.value.operation == "configure"
    assert fake.calls[-1] == "discard" and state.candidate is None


def test_configure_discard_error_is_suppressed():
    state = OperationState()
    fake = FakePlatform(revert_problem="multiples of 60", discard_fails=True)
    with pytest.raises(UnsupportedInput):
        drive(rules.configure(state, fake, ConfigureInput(config="x", revert_in=90), False))
    assert fake.calls[-1] == "discard"


def test_configure_failed_commit_does_not_discard_again():
    state = OperationState()
    fake = FakePlatform(commit_rejects="% Error")
    with pytest.raises(CommitConfigError) as e:
        drive(rules.configure(state, fake, ConfigureInput(config="x"), dry_run=False))
    assert e.value.operation == "configure" and e.value.device_output == "% Error"
    assert fake.calls == ["load", "diff", "pending_commit", "commit"]
    assert state.candidate is None


def test_configure_load_rejected_raises_with_configure_name():
    state = OperationState()
    fake = FakePlatform(load_rejects="% Invalid")
    with pytest.raises(LoadConfigError) as e:
        drive(rules.configure(state, fake, ConfigureInput(config="x"), dry_run=False))
    assert e.value.operation == "configure" and fake.calls == ["load"]


def test_configure_keeps_candidate_loaded_before_it():
    state = OperationState(candidate=Candidate("old", False))
    fake = FakePlatform()
    with pytest.raises(CandidateAlreadyLoaded) as e:
        drive(rules.configure(state, fake, ConfigureInput(config="x"), dry_run=False))
    assert e.value.operation == "configure"
    assert fake.calls == [] and state.candidate.config == "old"


# get_config


def test_get_config_sanitized_unsupported():
    fake = FakePlatform()
    with pytest.raises(UnsupportedInput) as e:
        drive(rules.get_config(OperationState(), fake, GetConfigInput(sanitized=True)))
    assert e.value.field == "sanitized" and e.value.operation == "get_config"
    assert fake.calls == []


def test_get_config_startup_without_startup_unsupported():
    fake = FakePlatform(has_startup=False)
    with pytest.raises(UnsupportedInput) as e:
        drive(rules.get_config(OperationState(), fake, GetConfigInput(source="startup")))
    assert e.value.field == "source"


def test_get_config_candidate_without_candidate_raises():
    with pytest.raises(NoCandidateLoaded) as e:
        drive(
            rules.get_config(OperationState(), FakePlatform(), GetConfigInput(source="candidate"))
        )
    assert e.value.operation == "get_config"


def test_get_config_reads_and_cleans():
    candidate = Candidate("x", False)
    fake = FakePlatform(running="! timestamp\nhostname r1\n")
    state = OperationState(candidate=candidate)
    output, _ = drive(rules.get_config(state, fake, GetConfigInput(clean=True)))
    assert output == GetConfigOutput(source="running", config="hostname r1\n")
    assert fake.args["read_config"] == {"source": "running", "candidate": candidate}


def test_get_config_without_clean_returns_raw_text():
    fake = FakePlatform(running="! timestamp\nhostname r1\n")
    output, _ = drive(rules.get_config(OperationState(), fake, GetConfigInput()))
    assert output.config == "! timestamp\nhostname r1\n"


def test_get_config_candidate():
    state = OperationState(candidate=Candidate("hostname r2\n", False))
    output, _ = drive(rules.get_config(state, FakePlatform(), GetConfigInput(source="candidate")))
    assert output == GetConfigOutput(source="candidate", config="hostname r2\n")


# DeviceRejected from steps without their own catalog error


def test_discard_rejected_raises_device_rejected_error_and_keeps_candidate():
    state = OperationState(candidate=Candidate("x", False))
    fake = FakePlatform(rejects={"discard": "% discard failed"})
    with pytest.raises(DeviceRejectedError) as e:
        drive(rules.discard_config(state, fake, DiscardConfigInput()))
    assert type(e.value) is DeviceRejectedError
    assert e.value.operation == "discard_config" and e.value.device_output == "% discard failed"
    assert state.candidate is not None


def test_confirm_rejected_raises_commit_error():
    fake = FakePlatform(pending=True, rejects={"confirm": "% confirm failed"})
    with pytest.raises(CommitConfigError) as e:
        drive(rules.confirm_commit(OperationState(), fake, ConfirmCommitInput()))
    assert e.value.operation == "confirm_commit" and e.value.device_output == "% confirm failed"
    assert "save_startup" not in fake.calls


def test_confirm_save_rejected_raises_commit_error():
    fake = FakePlatform(pending=True, rejects={"save_startup": "% copy failed"})
    with pytest.raises(CommitConfigError) as e:
        drive(rules.confirm_commit(OperationState(), fake, ConfirmCommitInput()))
    assert e.value.operation == "confirm_commit" and e.value.device_output == "% copy failed"


def test_rollback_cancel_rejected_raises_rollback_error():
    fake = FakePlatform(pending=True, rejects={"cancel_pending": "% cancel failed"})
    with pytest.raises(RollbackConfigError) as e:
        drive(rules.rollback_config(OperationState(), fake, RollbackConfigInput()))
    assert e.value.operation == "rollback_config" and e.value.device_output == "% cancel failed"
    assert "save_startup" not in fake.calls


def test_rollback_save_rejected_raises_rollback_error():
    fake = FakePlatform(rejects={"save_startup": "% copy failed"})
    with pytest.raises(RollbackConfigError) as e:
        drive(rules.rollback_config(OperationState(), fake, RollbackConfigInput()))
    assert e.value.operation == "rollback_config" and e.value.device_output == "% copy failed"


def test_configure_discard_rejected_on_dry_run_carries_configure():
    state = OperationState()
    fake = FakePlatform(rejects={"discard": "% discard failed"})
    with pytest.raises(DeviceRejectedError) as e:
        drive(rules.configure(state, fake, ConfigureInput(config="x"), dry_run=True))
    assert e.value.operation == "configure"
    assert fake.calls == ["load", "diff", "discard"]


# DeviceRejected from the steps that read the device


@pytest.mark.parametrize(
    ("operation", "params", "state"),
    [
        ("commit_config", CommitConfigInput(), OperationState(candidate=Candidate("x", False))),
        ("confirm_commit", ConfirmCommitInput(), OperationState()),
        ("rollback_config", RollbackConfigInput(), OperationState()),
        ("get_commit_status", GetCommitStatusInput(), OperationState()),
    ],
)
def test_pending_commit_rejected_raises_device_rejected_error(operation, params, state):
    fake = FakePlatform(rejects={"pending_commit": "% unreadable"})
    with pytest.raises(DeviceRejectedError) as e:
        drive(getattr(rules, operation)(state, fake, params))
    assert type(e.value) is DeviceRejectedError
    assert e.value.operation == operation and e.value.device_output == "% unreadable"
    assert fake.calls == ["pending_commit"]


def test_diff_rejected_raises_device_rejected_error():
    state = OperationState(candidate=Candidate("x", False))
    fake = FakePlatform(rejects={"diff": "% diff failed"})
    with pytest.raises(DeviceRejectedError) as e:
        drive(rules.diff_config(state, fake, DiffConfigInput()))
    assert type(e.value) is DeviceRejectedError
    assert e.value.operation == "diff_config" and e.value.device_output == "% diff failed"
    assert state.candidate is not None


@pytest.mark.parametrize(
    ("operation", "params", "state"),
    [
        ("diff_config", DiffConfigInput(), OperationState(candidate=Candidate("x", True))),
        ("get_config", GetConfigInput(), OperationState()),
    ],
)
def test_read_config_rejected_raises_device_rejected_error(operation, params, state):
    fake = FakePlatform(rejects={"read_config": "% read failed"})
    with pytest.raises(DeviceRejectedError) as e:
        drive(getattr(rules, operation)(state, fake, params))
    assert type(e.value) is DeviceRejectedError
    assert e.value.operation == operation and e.value.device_output == "% read failed"


def test_configure_read_rejected_discards_then_raises_device_rejected_error():
    state = OperationState()
    fake = FakePlatform(rejects={"diff": "% diff failed"})
    with pytest.raises(DeviceRejectedError) as e:
        drive(rules.configure(state, fake, ConfigureInput(config="x"), dry_run=False))
    assert e.value.operation == "configure" and e.value.device_output == "% diff failed"
    assert fake.calls == ["load", "diff", "discard"]
    assert state.candidate is None


# connection errors, driven by the sync runner


class RaisingCli:
    """Connection that raises on the given commands and records what it sends."""

    def __init__(self, *failing):
        self.failing = failing
        self.sent = []

    def send_input(self, *, input_, requested_mode="", operation_timeout_ns=None):
        self.sent.append(input_)
        if input_ in self.failing:
            raise TimeoutError(f"timeout on {input_}")
        return SimpleNamespace(result="", failed=False)


def test_connection_error_during_commit_clears_candidate():
    state = OperationState(candidate=Candidate("x", False))
    with pytest.raises(TimeoutError) as e:
        run_sync(
            RaisingCli("commit"), rules.commit_config(state, FakePlatform(), CommitConfigInput())
        )
    assert e.value is not None and state.candidate is None


def test_connection_error_during_configure_diff_discards():
    state = OperationState()
    cli = RaisingCli("diff")
    with pytest.raises(TimeoutError) as e:
        run_sync(cli, rules.configure(state, FakePlatform(), ConfigureInput(config="x"), False))
    assert str(e.value) == "timeout on diff"
    assert cli.sent == ["load", "diff", "discard"] and state.candidate is None


def test_connection_error_during_configure_commit_does_not_discard():
    state = OperationState()
    cli = RaisingCli("commit")
    with pytest.raises(TimeoutError):
        run_sync(cli, rules.configure(state, FakePlatform(), ConfigureInput(config="x"), False))
    assert cli.sent == ["load", "diff", "pending_commit", "commit"] and state.candidate is None
