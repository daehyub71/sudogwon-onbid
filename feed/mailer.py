"""알림 메일 발송 — 하루 한 번 제한, 실패는 맥 알림으로 대체.

메일 발송 실패가 수집을 막지 않도록 `send_alerts` 는 예외를 밖으로 내지 않는다.
비밀번호는 메일 본문·제목·알림 문구에 넣지 않는다.
"""

from __future__ import annotations

import json
import smtplib
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path
from typing import Protocol

from feed.model import Alert


class SmtpLike(Protocol):
    """`smtplib.SMTP_SSL` 이 만족하는 최소 모양."""

    def login(self, user: str, password: str) -> object:
        """SMTP 로그인."""
        ...

    def send_message(self, msg: EmailMessage) -> object:
        """메일 한 통 전송."""
        ...

    def quit(self) -> object:
        """SMTP 연결 종료."""
        ...


SmtpFactory = Callable[[], SmtpLike]
Notifier = Callable[[str], None]


@dataclass(frozen=True)
class MailConfig:
    """메일 발송 설정.

    Attributes:
        address: 보내는 주소(Gmail 계정).
        password: 앱 비밀번호. 로그와 메일에 쓰지 않는다.
        to: 받는 주소.
    """

    address: str
    password: str
    to: str


def load_mail_config(env: Mapping[str, str]) -> MailConfig | None:
    """환경 변수에서 메일 설정을 읽는다.

    Args:
        env: 환경 변수 사전(보통 `os.environ`).

    Returns:
        설정. 보내는 주소나 비밀번호가 없으면 None.
    """
    address = env.get("GMAIL_ADDRESS", "").strip()
    password = env.get("GMAIL_APP_PASSWORD", "").strip()
    if not address or not password:
        return None
    to = env.get("ALERT_MAIL_TO", "").strip() or address
    return MailConfig(address=address, password=password, to=to)


def _read_state(state_path: Path) -> dict[str, list[str]]:
    """발송 기록 파일을 읽는다. 없거나 깨졌으면 빈 기록으로 본다.

    Args:
        state_path: 발송 기록 JSON 경로.

    Returns:
        날짜 → cause 목록. 형이 맞지 않는 항목은 버린다.
    """
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    state: dict[str, list[str]] = {}
    for day, causes in raw.items():
        if isinstance(day, str) and isinstance(causes, list):
            state[day] = [c for c in causes if isinstance(c, str)]
    return state


def filter_unsent(alerts: Sequence[Alert], state_path: Path, today: str) -> list[Alert]:
    """오늘 이미 보낸 cause 를 뺀 알림 목록을 돌려준다.

    Args:
        alerts: 후보 알림.
        state_path: 발송 기록 JSON 경로.
        today: 오늘 날짜(YYYY-MM-DD).

    Returns:
        아직 보내지 않은 알림.
    """
    sent = set(_read_state(state_path).get(today, []))
    return [a for a in alerts if a.cause not in sent]


def mark_sent(alerts: Sequence[Alert], state_path: Path, today: str) -> None:
    """오늘 보낸 cause 를 기록한다. 오늘이 아닌 날짜 열쇠는 지운다.

    Args:
        alerts: 방금 보낸 알림.
        state_path: 발송 기록 JSON 경로. 폴더가 없으면 만든다.
        today: 오늘 날짜(YYYY-MM-DD).
    """
    causes = set(_read_state(state_path).get(today, []))
    causes.update(a.cause for a in alerts)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {today: sorted(causes)}
    state_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def build_message(
    alerts: Sequence[Alert], config: MailConfig, today: str, published: bool
) -> EmailMessage:
    """알림 메일을 만든다.

    Args:
        alerts: 보낼 알림.
        config: 메일 설정.
        today: 오늘 날짜(YYYY-MM-DD).
        published: 그날 피드를 내보냈는지.

    Returns:
        제목·본문이 채워진 메일.
    """
    status = "피드 내보냄" if published else "피드 내보내지 않음"
    lines = [f"{today} · {status}", ""]
    lines.extend(f"- [{a.cause}] {a.message}" for a in alerts)

    msg = EmailMessage()
    msg["From"] = config.address
    msg["To"] = config.to
    msg["Subject"] = f"[sudogwon-onbid] 알림 {len(alerts)}건 ({today})"
    msg.set_content("\n".join(lines) + "\n")
    return msg


def default_smtp_factory() -> SmtpLike:
    """Gmail SMTP(SSL) 연결을 만든다.

    Returns:
        연결되지 않은 SMTP 객체.
    """
    return smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30)


def mac_notify(text: str) -> None:
    """맥 알림 센터로 한 줄을 띄운다. 실패해도 예외를 내지 않는다.

    Args:
        text: 알림 문구. 인자로 넘겨 osascript 코드에 끼워 넣지 않는다.
    """
    cmd = [
        "osascript",
        "-e", "on run argv",
        "-e", 'display notification (item 1 of argv) with title "sudogwon-onbid"',
        "-e", "end run",
        text,
    ]
    try:
        subprocess.run(cmd, check=False, timeout=10, capture_output=True)
    except Exception:  # noqa: BLE001 — 알림 실패는 무시한다
        return


def _notify(notifier: Notifier, text: str) -> None:
    """알림 통로를 호출한다. 통로 자체의 예외는 삼킨다.

    Args:
        notifier: 알림 함수.
        text: 알림 문구.
    """
    try:
        notifier(text)
    except Exception:  # noqa: BLE001 — 알림 실패가 발송 흐름을 깨지 않게 한다
        return


def send_alerts(
    alerts: Sequence[Alert],
    env: Mapping[str, str],
    state_path: Path,
    today: str,
    published: bool,
    *,
    smtp_factory: SmtpFactory | None = None,
    notifier: Notifier | None = None,
) -> bool:
    """알림을 메일로 보낸다. 실패해도 예외를 내지 않는다.

    Args:
        alerts: 후보 알림.
        env: 환경 변수 사전.
        state_path: 발송 기록 JSON 경로.
        today: 오늘 날짜(YYYY-MM-DD).
        published: 그날 피드를 내보냈는지.
        smtp_factory: SMTP 연결 생성 함수. None 이면 Gmail SSL.
        notifier: 실패·설정 없음을 알릴 함수. None 이면 맥 알림.

    Returns:
        메일을 실제로 보냈으면 True.
    """
    if not alerts:
        return False
    notify: Notifier = notifier if notifier is not None else mac_notify

    try:
        pending = filter_unsent(alerts, state_path, today)
    except Exception:  # noqa: BLE001
        pending = list(alerts)
    if not pending:
        return False

    config = load_mail_config(env)
    if config is None:
        _notify(notify, f"메일 설정 없음 — 알림 {len(pending)}건을 보내지 못했다")
        return False

    factory = smtp_factory if smtp_factory is not None else default_smtp_factory
    try:
        msg = build_message(pending, config, today, published)
        smtp = factory()
        try:
            smtp.login(config.address, config.password)
            smtp.send_message(msg)
        finally:
            # 메일이 나간 뒤 quit 이 실패해도 발송은 성공으로 본다(중복 발송 방지).
            try:
                smtp.quit()
            except Exception:  # noqa: BLE001
                pass
    except Exception as exc:  # noqa: BLE001 — 예외 형 이름만 알린다(메시지에 비밀번호가 섞일 수 있음)
        _notify(notify, f"메일 발송 실패 ({type(exc).__name__})")
        return False

    try:
        mark_sent(pending, state_path, today)
    except Exception as exc:  # noqa: BLE001
        _notify(notify, f"발송 기록 저장 실패 ({type(exc).__name__})")
    return True
