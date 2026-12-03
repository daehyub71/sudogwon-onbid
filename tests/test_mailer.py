"""feed/mailer.py 테스트 — SMTP·알림은 전부 가짜로 주입한다. 실제 메일은 보내지 않는다."""

from __future__ import annotations

import json
import subprocess
from email.message import EmailMessage
from pathlib import Path

import pytest

from feed import mailer
from feed.mailer import (
    MailConfig,
    build_message,
    filter_unsent,
    load_mail_config,
    mac_notify,
    mark_sent,
    send_alerts,
)
from feed.model import Alert

PASSWORD = "pw-SECRET-123"
ENV = {
    "GMAIL_ADDRESS": "sender@example.com",
    "GMAIL_APP_PASSWORD": PASSWORD,
    "ALERT_MAIL_TO": "owner@example.com",
}
ALERTS = [
    Alert(cause="feed_growth", message="피드 크기 급증: 12MB → 15MB"),
    Alert(cause="count_drop", message="건수 급감: 1000 → 300"),
]
TODAY = "2026-11-30"
YESTERDAY = "2026-11-29"


class AuthBoom(Exception):
    """로그인 실패를 흉내 내는 예외. 메시지에 비밀번호를 섞어 누출 여부를 본다."""


class FakeSmtp:
    """SmtpLike 를 만족하는 가짜. 호출 순서를 log 에 쌓는다."""

    def __init__(
        self,
        log: list[str],
        *,
        login_error: Exception | None = None,
        send_error: Exception | None = None,
        quit_error: Exception | None = None,
    ) -> None:
        self.log = log
        self.login_error = login_error
        self.send_error = send_error
        self.quit_error = quit_error
        self.logins: list[tuple[str, str]] = []
        self.messages: list[EmailMessage] = []

    def login(self, user: str, password: str) -> object:
        self.log.append("login")
        self.logins.append((user, password))
        if self.login_error is not None:
            raise self.login_error
        return (235, b"ok")

    def send_message(self, msg: EmailMessage) -> object:
        self.log.append("send")
        if self.send_error is not None:
            raise self.send_error
        self.messages.append(msg)
        return {}

    def quit(self) -> object:
        self.log.append("quit")
        if self.quit_error is not None:
            raise self.quit_error
        return (221, b"bye")


def test_mailer_config_reads_env_and_defaults_to_address() -> None:
    cfg = load_mail_config(
        {"GMAIL_ADDRESS": " sender@example.com ", "GMAIL_APP_PASSWORD": " pw "}
    )
    assert cfg == MailConfig(
        address="sender@example.com", password="pw", to="sender@example.com"
    )

    explicit = load_mail_config(ENV)
    assert explicit is not None
    assert explicit.to == "owner@example.com"

    blank_to = load_mail_config({**ENV, "ALERT_MAIL_TO": "   "})
    assert blank_to is not None
    assert blank_to.to == "sender@example.com"


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"GMAIL_ADDRESS": "sender@example.com"},
        {"GMAIL_APP_PASSWORD": PASSWORD},
        {"GMAIL_ADDRESS": " ", "GMAIL_APP_PASSWORD": PASSWORD},
    ],
)
def test_mailer_config_missing_values_returns_none(env: dict[str, str]) -> None:
    assert load_mail_config(env) is None


def test_mailer_send_success_order_and_message(tmp_path: Path) -> None:
    state = tmp_path / "sent.json"
    log: list[str] = []
    smtp = FakeSmtp(log)
    notes: list[str] = []

    sent = send_alerts(
        ALERTS, ENV, state, TODAY, True,
        smtp_factory=lambda: smtp, notifier=notes.append,
    )

    assert sent is True
    assert log == ["login", "send", "quit"]
    assert smtp.logins == [("sender@example.com", PASSWORD)]
    assert len(smtp.messages) == 1
    msg = smtp.messages[0]
    assert msg["From"] == "sender@example.com"
    assert msg["To"] == "owner@example.com"
    assert msg["Subject"] == f"[sudogwon-onbid] 알림 2건 ({TODAY})"
    body = msg.get_content()
    assert "피드 내보냄" in body
    assert "- [feed_growth] 피드 크기 급증: 12MB → 15MB" in body
    assert "- [count_drop] 건수 급감: 1000 → 300" in body
    assert notes == []

    data = json.loads(state.read_text(encoding="utf-8"))
    assert list(data) == [TODAY]
    assert set(data[TODAY]) == {"feed_growth", "count_drop"}


def test_mailer_same_cause_same_day_not_resent(tmp_path: Path) -> None:
    state = tmp_path / "sent.json"
    factory_calls: list[int] = []
    smtp = FakeSmtp([])

    def factory() -> FakeSmtp:
        factory_calls.append(1)
        return smtp

    notes: list[str] = []
    first = send_alerts(
        ALERTS, ENV, state, TODAY, True, smtp_factory=factory, notifier=notes.append
    )
    second = send_alerts(
        ALERTS, ENV, state, TODAY, True, smtp_factory=factory, notifier=notes.append
    )

    assert first is True
    assert second is False
    assert len(factory_calls) == 1
    assert notes == []


def test_mailer_other_cause_same_day_is_sent(tmp_path: Path) -> None:
    state = tmp_path / "sent.json"
    smtp = FakeSmtp([])
    send_alerts(
        ALERTS[:1], ENV, state, TODAY, True,
        smtp_factory=lambda: smtp, notifier=lambda _t: None,
    )

    sent = send_alerts(
        ALERTS[1:], ENV, state, TODAY, True,
        smtp_factory=lambda: smtp, notifier=lambda _t: None,
    )

    assert sent is True
    assert len(smtp.messages) == 2


def test_mailer_new_day_resends_and_prunes_old_keys(tmp_path: Path) -> None:
    state = tmp_path / "sent.json"
    state.write_text(json.dumps({YESTERDAY: ["feed_growth", "count_drop"]}), encoding="utf-8")
    smtp = FakeSmtp([])

    sent = send_alerts(
        ALERTS, ENV, state, TODAY, False,
        smtp_factory=lambda: smtp, notifier=lambda _t: None,
    )

    assert sent is True
    assert len(smtp.messages) == 1
    data = json.loads(state.read_text(encoding="utf-8"))
    assert list(data) == [TODAY]


def test_mailer_no_config_notifies_without_smtp(tmp_path: Path) -> None:
    state = tmp_path / "sent.json"
    factory_calls: list[int] = []
    notes: list[str] = []

    def factory() -> FakeSmtp:
        factory_calls.append(1)
        return FakeSmtp([])

    sent = send_alerts(ALERTS, {}, state, TODAY, True, smtp_factory=factory, notifier=notes.append)

    assert sent is False
    assert factory_calls == []
    assert len(notes) == 1
    assert "메일 설정 없음" in notes[0]
    assert "2" in notes[0]
    assert not state.exists()


def test_mailer_login_error_returns_false_and_notifies_type_only(tmp_path: Path) -> None:
    state = tmp_path / "sent.json"
    log: list[str] = []
    smtp = FakeSmtp(log, login_error=AuthBoom(f"login refused for {PASSWORD}"))
    notes: list[str] = []

    sent = send_alerts(
        ALERTS, ENV, state, TODAY, True,
        smtp_factory=lambda: smtp, notifier=notes.append,
    )

    assert sent is False
    assert "quit" in log
    assert "send" not in log
    assert len(notes) == 1
    assert "메일 발송 실패" in notes[0]
    assert "AuthBoom" in notes[0]
    assert PASSWORD not in notes[0]
    assert not state.exists()


def test_mailer_factory_error_returns_false(tmp_path: Path) -> None:
    state = tmp_path / "sent.json"
    notes: list[str] = []

    def factory() -> FakeSmtp:
        raise OSError("no network")

    sent = send_alerts(ALERTS, ENV, state, TODAY, True, smtp_factory=factory, notifier=notes.append)

    assert sent is False
    assert len(notes) == 1
    assert "메일 발송 실패" in notes[0]
    assert "OSError" in notes[0]
    assert not state.exists()


def test_mailer_quit_error_after_send_still_marks_sent(tmp_path: Path) -> None:
    # 메일은 이미 나갔으므로 quit 실패로 다음 실행에 또 보내지 않게 기록을 남긴다.
    state = tmp_path / "sent.json"
    smtp = FakeSmtp([], quit_error=OSError("bye failed"))
    notes: list[str] = []

    sent = send_alerts(
        ALERTS, ENV, state, TODAY, True,
        smtp_factory=lambda: smtp, notifier=notes.append,
    )

    assert sent is True
    assert notes == []
    recorded = json.loads(state.read_text(encoding="utf-8"))[TODAY]
    assert set(recorded) == {"feed_growth", "count_drop"}


@pytest.mark.parametrize(
    "content",
    ["{not json", "[1, 2]", json.dumps({TODAY: "feed_growth"})],
)
def test_mailer_corrupt_state_treated_as_unsent(tmp_path: Path, content: str) -> None:
    state = tmp_path / "sent.json"
    state.write_text(content, encoding="utf-8")

    assert filter_unsent(ALERTS, state, TODAY) == ALERTS

    smtp = FakeSmtp([])
    sent = send_alerts(
        ALERTS, ENV, state, TODAY, True,
        smtp_factory=lambda: smtp, notifier=lambda _t: None,
    )
    assert sent is True
    assert json.loads(state.read_text(encoding="utf-8"))[TODAY]


def test_mailer_notifier_error_is_swallowed(tmp_path: Path) -> None:
    state = tmp_path / "sent.json"

    def broken_notifier(_text: str) -> None:
        raise RuntimeError("notifier down")

    sent = send_alerts(ALERTS, {}, state, TODAY, True, notifier=broken_notifier)

    assert sent is False


def test_mailer_message_has_no_secret_and_states_publish() -> None:
    cfg = MailConfig(address="sender@example.com", password=PASSWORD, to="owner@example.com")

    msg = build_message(ALERTS, cfg, TODAY, False)

    text = str(msg)
    assert PASSWORD not in text
    assert "피드 내보내지 않음" in msg.get_content()
    assert "피드 내보냄" not in msg.get_content()


def test_mailer_empty_alerts_returns_false(tmp_path: Path) -> None:
    state = tmp_path / "sent.json"
    factory_calls: list[int] = []
    notes: list[str] = []

    def factory() -> FakeSmtp:
        factory_calls.append(1)
        return FakeSmtp([])

    sent = send_alerts([], ENV, state, TODAY, True, smtp_factory=factory, notifier=notes.append)

    assert sent is False
    assert factory_calls == []
    assert notes == []
    assert not state.exists()


def test_mailer_mark_sent_creates_folder(tmp_path: Path) -> None:
    state = tmp_path / "a" / "b" / "sent.json"

    mark_sent(ALERTS, state, TODAY)

    assert json.loads(state.read_text(encoding="utf-8")) == {
        TODAY: ["count_drop", "feed_growth"]
    }


def test_mailer_mac_notify_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: object, **_kwargs: object) -> None:
        raise subprocess.SubprocessError("osascript missing")

    monkeypatch.setattr(mailer.subprocess, "run", boom)

    assert mac_notify("테스트") is None
