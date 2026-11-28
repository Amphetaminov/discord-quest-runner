#!/usr/bin/env python3
"""
Standalone Discord Quest Runner (Python 3.10+, zero external dependencies).
Supports: PLAY_ON_DESKTOP, WATCH_VIDEO, WATCH_VIDEO_ON_MOBILE, PLAY_ACTIVITY.
Reads Discord token locally from DISCORD_TOKEN env var, token.txt, or interactive prompt.
"""

from __future__ import annotations

import base64
import concurrent.futures
import getpass
import hashlib
import json
import os
import random
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

API_BASE = "https://discord.com/api/v9"
QUEST_HOME_REFERER = "https://discord.com/quest-home"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "discord/1.0.9265 Chrome/134.0.6998.179 Electron/35.1.5 Safari/537.36"
)
CLIENT_BUILD_NUMBER = 498210


def build_super_properties(session_id: str) -> str:
    payload = {
        "os": "Windows",
        "browser": "Discord Client",
        "release_channel": "stable",
        "client_version": "1.0.9265",
        "os_version": "10.0.22631",
        "os_arch": "x64",
        "app_arch": "x64",
        "system_locale": "en-US",
        "has_client_mods": False,
        "browser_user_agent": USER_AGENT,
        "browser_version": "35.1.5",
        "os_sdk_version": "22631",
        "client_build_number": CLIENT_BUILD_NUMBER,
        "native_build_number": 74120,
        "client_event_source": None,
        "launch_signature": str(uuid.uuid4()),
        "client_heartbeat_session_id": session_id,
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(raw).decode("ascii")


def synthesize_executable_fingerprint(
    user_id: str, app_id: str, exe_path: str
) -> str:
    """
    Constructs a 146-byte (0x92) executableFingerprint struct matching
    discord_utils.node layout, XOR-obfuscated with SHA-256(userId + careers URL),
    and Base64-encoded to 196 characters.
    """
    seed = f"{user_id}:{app_id}:{exe_path}".encode("utf-8")
    rng = random.Random(int.from_bytes(hashlib.sha256(seed).digest()[:8], "little"))

    version = 0x01
    flags = 0x03 if exe_path.lower().endswith(".exe") else 0x01
    file_size = rng.randint(24 * 1024 * 1024, 130 * 1024 * 1024)
    time_date_stamp = rng.randint(1700000000, 1790000000)
    size_of_image = rng.randint(0x200000, 0x4000000) & ~0xFFF

    pe_headers_sha256 = hashlib.sha256(b"PE_HDR:" + seed).digest()
    hw_sha256 = hashlib.sha256(f"HW:{user_id}".encode("utf-8")).digest()
    sections_sha256 = hashlib.sha256(b"SECTIONS:" + seed).digest()
    cert_sha256 = hashlib.sha256(b"AUTHENTICODE_CERT_V1:" + seed).digest()

    plain = (
        struct.pack("<BBQII", version, flags, file_size, time_date_stamp, size_of_image)
        + pe_headers_sha256
        + hw_sha256
        + sections_sha256
        + cert_sha256
    )
    assert len(plain) == 146

    xor_key = hashlib.sha256(
        f"{user_id}https://discord.com/careers".encode("utf-8")
    ).digest()

    cipher = bytearray(146)
    cipher[0] = plain[0]  # byte 0 (version=0x01) stays un-XORed
    for i in range(1, 146):
        cipher[i] = plain[i] ^ xor_key[(i - 1) % 32]

    return base64.b64encode(bytes(cipher)).decode("ascii")


def normalize_exe_path(raw_path: str | None, app_name: str) -> str:
    if raw_path:
        parts = [
            p for p in raw_path.lower().replace("\\", "/").split("/") if p
        ]
        if len(parts) >= 2:
            return "/".join(parts[-2:])
        if len(parts) == 1:
            slug = "".join(c for c in app_name.lower() if c.isalnum()) or "game"
            return f"{slug}/{parts[0]}"
    slug = "".join(c for c in app_name.lower() if c.isalnum()) or "game"
    return f"{slug}/{slug}.exe"


class DiscordClient:
    def __init__(self, token: str) -> None:
        self.token = token.strip().strip('"').strip("'")
        self.session_id = str(uuid.uuid4())
        self.super_props = build_super_properties(self.session_id)
        self.user_id: str | None = None
        self.username: str | None = None
        self._app_exe_cache: dict[str, str] = {}

    def _headers(self, url: str) -> dict[str, str]:
        headers = {
            "Authorization": self.token,
            "Content-Type": "application/json",
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "User-Agent": USER_AGENT,
            "X-Super-Properties": self.super_props,
            "X-Discord-Locale": "en-US",
            "X-Discord-Timezone": "UTC",
        }
        if "/quests" in url:
            headers["Referer"] = QUEST_HOME_REFERER
            headers["Origin"] = "https://discord.com"
        return headers

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        retries: int = 3,
    ) -> Any:
        url = path if path.startswith("http") else f"{API_BASE}{path}"
        data = (
            json.dumps(payload, separators=(",", ":")).encode("utf-8")
            if payload is not None
            else None
        )

        for attempt in range(retries):
            req = urllib.request.Request(
                url, data=data, headers=self._headers(url), method=method
            )
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as exc:
                body_text = exc.read().decode("utf-8", errors="replace")
                if exc.code == 429 and attempt < retries - 1:
                    retry_after = 5.0
                    try:
                        retry_after = float(
                            json.loads(body_text).get("retry_after", 5.0)
                        )
                    except Exception:
                        pass
                    wait_time = min(retry_after + 0.5, 60.0)
                    print(f"  [429] Rate limited, waiting {wait_time:.1f}s...")
                    time.sleep(wait_time)
                    continue
                raise RuntimeError(f"HTTP {exc.code} on {method} {path}: {body_text[:300]}") from exc
            except urllib.error.URLError as exc:
                if attempt < retries - 1:
                    time.sleep(2.0)
                    continue
                raise RuntimeError(f"Network error on {method} {path}: {exc}") from exc

    def verify_account(self) -> tuple[str, str]:
        me = self.request("GET", "/users/@me")
        self.user_id = str(me["id"])
        self.username = me.get("username", "unknown")
        return self.user_id, self.username

    def get_quests(self) -> dict[str, Any]:
        return self.request("GET", "/quests/@me")

    def enroll_quest(self, quest_id: str) -> dict[str, Any]:
        try:
            return self.request(
                "POST",
                f"/quests/{quest_id}/enroll",
                {"location": 11, "is_targeted": False, "metadata_raw": None},
            )
        except RuntimeError:
            return self.request("POST", f"/quests/{quest_id}/enroll", {"location": 11})

    def resolve_exe_path(self, app_id: str | None, app_name: str) -> str:
        if not app_id:
            return normalize_exe_path(None, app_name)
        if app_id in self._app_exe_cache:
            return self._app_exe_cache[app_id]

        exe_name: str | None = None
        try:
            apps = self.request("GET", f"/applications/public?application_ids={app_id}")
            if isinstance(apps, list) and apps:
                for exe in apps[0].get("executables", []):
                    if exe.get("os") == "win32" and exe.get("name"):
                        exe_name = exe["name"]
                        break
        except Exception:
            pass

        normalized = normalize_exe_path(exe_name, app_name)
        self._app_exe_cache[app_id] = normalized
        return normalized

    def send_game_heartbeat(
        self,
        quest_id: str,
        app_id: str,
        app_name: str,
        terminal: bool = False,
    ) -> dict[str, Any]:
        assert self.user_id is not None
        exe_path = self.resolve_exe_path(app_id, app_name)
        fingerprint = synthesize_executable_fingerprint(self.user_id, app_id, exe_path)
        payload = {
            "application_id": app_id,
            "terminal": terminal,
            "executable_path": exe_path,
            "executable_fingerprint": fingerprint,
        }
        return self.request("POST", f"/quests/{quest_id}/heartbeat", payload)

    def send_activity_heartbeat(
        self, quest_id: str, app_id: str | None, terminal: bool = False
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"terminal": terminal}
        if not terminal and app_id:
            payload["application_id"] = app_id
        return self.request("POST", f"/quests/{quest_id}/heartbeat", payload)

    def send_video_progress(self, quest_id: str, timestamp: float) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/quests/{quest_id}/video-progress",
            {"timestamp": round(timestamp, 3)},
        )

    def claim_reward(self, quest_id: str, platform: int = 4) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/quests/{quest_id}/claim-reward",
            {"platform": platform, "location": 11},
        )


@dataclass
class QuestTask:
    task_type: str
    target: int
    app_id: str | None = None
    progress: float = 0.0
    completed: bool = False


@dataclass
class QuestInfo:
    quest_id: str
    name: str
    app_name: str
    app_id: str | None
    enrolled: bool
    completed: bool
    claimed: bool
    expired: bool
    expires_at: str
    tasks: list[QuestTask] = field(default_factory=list)


def is_quest_expired(expires_at: str) -> bool:
    if not expires_at:
        return False
    try:
        dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt <= datetime.now(timezone.utc)
    except Exception:
        return False


def parse_quests(raw_data: dict[str, Any]) -> list[QuestInfo]:
    quests_raw = raw_data.get("quests", [])
    result: list[QuestInfo] = []

    for q in quests_raw:
        qid = str(q.get("id", ""))
        config = q.get("config", {})
        messages = config.get("messages", {})
        name = messages.get("quest_name") or config.get("application", {}).get("name") or qid
        app_name = config.get("application", {}).get("name") or name
        global_app_id = config.get("application", {}).get("id")

        user_status = q.get("user_status") or {}
        enrolled = bool(user_status.get("enrolled_at"))
        completed = bool(user_status.get("completed_at"))
        claimed = bool(user_status.get("claimed_at"))
        progress_map = user_status.get("progress") or {}

        task_cfg = config.get("task_config_v2") or config.get("task_config") or {}
        tasks_dict = task_cfg.get("tasks") or {}
        join_op = str(task_cfg.get("join_operator", "or")).lower()

        parsed_tasks: list[QuestTask] = []
        for task_key, task_obj in tasks_dict.items():
            target = int(task_obj.get("target", 0))
            apps = task_obj.get("applications") or []
            task_app_id = str(apps[0]["id"]) if apps and "id" in apps[0] else (
                str(global_app_id) if global_app_id else None
            )
            p_entry = progress_map.get(task_key) or {}
            p_val = float(p_entry.get("value", 0.0))
            p_done = bool(p_entry.get("completed_at")) or (target > 0 and p_val >= target)
            parsed_tasks.append(
                QuestTask(
                    task_type=task_key,
                    target=target,
                    app_id=task_app_id,
                    progress=p_val,
                    completed=p_done,
                )
            )

        if not completed and parsed_tasks:
            if join_op == "and":
                completed = all(t.completed for t in parsed_tasks)
            else:
                completed = any(t.completed for t in parsed_tasks)

        expires_at = str(config.get("expires_at", ""))
        expired = is_quest_expired(expires_at)

        result.append(
            QuestInfo(
                quest_id=qid,
                name=name,
                app_name=app_name,
                app_id=str(global_app_id) if global_app_id else None,
                enrolled=enrolled,
                completed=completed,
                claimed=claimed,
                expired=expired,
                expires_at=expires_at,
                tasks=parsed_tasks,
            )
        )

    return result


SUPPORTED_TASKS = {
    "PLAY_ON_DESKTOP",
    "WATCH_VIDEO",
    "WATCH_VIDEO_ON_MOBILE",
    "PLAY_ACTIVITY",
}


def pick_best_task(quest: QuestInfo) -> QuestTask | None:
    priority = [
        "WATCH_VIDEO",
        "WATCH_VIDEO_ON_MOBILE",
        "PLAY_ACTIVITY",
        "PLAY_ON_DESKTOP",
    ]
    by_type = {t.task_type: t for t in quest.tasks}
    for ttype in priority:
        if ttype in by_type:
            return by_type[ttype]
    return quest.tasks[0] if quest.tasks else None


def _sleep(seconds: float, stop_event: threading.Event | None) -> bool:
    """Sleep for `seconds`, returning True if interrupted by stop_event."""
    if stop_event is None:
        time.sleep(seconds)
        return False
    return stop_event.wait(seconds)


def run_video_quest(
    client: DiscordClient,
    quest: QuestInfo,
    task: QuestTask,
    log_fn: Callable[[str], None] = print,
    stop_event: threading.Event | None = None,
    progress_fn: Callable[[str, float, float], None] | None = None,
) -> bool:
    target = max(task.target, 1)
    current = task.progress
    speed = 7.0
    interval = 1.0
    log_fn(f"  [VIDEO] {quest.name}: {current:.1f}/{target}s")

    while current < target:
        if stop_event and stop_event.is_set():
            log_fn(f"  [VIDEO] {quest.name}: stopped.")
            return False
        step = min(speed * interval, target - current)
        if _sleep(interval, stop_event):
            log_fn(f"  [VIDEO] {quest.name}: stopped.")
            return False
        current += step
        jitter = random.uniform(0.0, 0.35) if current < target else random.uniform(0.01, 0.15)
        resp = client.send_video_progress(quest.quest_id, min(current + jitter, target + 0.3))
        if progress_fn:
            progress_fn(quest.quest_id, min(current, target), float(target))
        if resp.get("completed_at"):
            if progress_fn:
                progress_fn(quest.quest_id, float(target), float(target))
            log_fn(f"  [VIDEO] {quest.name}: 100% completed!")
            return True
        pct = min(current / target * 100.0, 100.0)
        log_fn(f"  [VIDEO] {quest.name}: {pct:.1f}% ({current:.0f}/{target}s)")

    return True


def run_play_quest(
    client: DiscordClient,
    quest: QuestInfo,
    task: QuestTask,
    log_fn: Callable[[str], None] = print,
    stop_event: threading.Event | None = None,
    progress_fn: Callable[[str, float, float], None] | None = None,
) -> bool:
    app_id = task.app_id or quest.app_id
    if not app_id:
        log_fn(f"  [SKIP] {quest.name}: missing application_id")
        return False

    target = max(task.target, 1)
    log_fn(f"  [PLAY] {quest.name} (app_id={app_id}): target {target}s")

    while True:
        if stop_event and stop_event.is_set():
            log_fn(f"  [PLAY] {quest.name}: stopped.")
            return False
        resp = client.send_game_heartbeat(quest.quest_id, app_id, quest.app_name, terminal=False)
        p_val = (
            resp.get("progress", {})
            .get("PLAY_ON_DESKTOP", {})
            .get("value", 0)
        )
        done = bool(resp.get("completed_at")) or float(p_val) >= target
        pct = min(float(p_val) / target * 100.0, 100.0)
        if progress_fn:
            progress_fn(quest.quest_id, float(p_val), float(target))
        log_fn(f"  [PLAY] {quest.name}: {pct:.1f}% ({float(p_val):.0f}/{target}s)")

        if done:
            extra_wait = random.uniform(6.0, 14.0)
            log_fn(f"  [PLAY] Target reached, waiting {extra_wait:.1f}s before terminal heartbeat...")
            if _sleep(extra_wait, stop_event):
                return False
            client.send_game_heartbeat(quest.quest_id, app_id, quest.app_name, terminal=True)
            log_fn(f"  [PLAY] {quest.name}: completed!")
            return True

        if _sleep(random.uniform(19.0, 22.0), stop_event):
            log_fn(f"  [PLAY] {quest.name}: stopped.")
            return False


def run_activity_quest(
    client: DiscordClient,
    quest: QuestInfo,
    task: QuestTask,
    log_fn: Callable[[str], None] = print,
    stop_event: threading.Event | None = None,
    progress_fn: Callable[[str, float, float], None] | None = None,
) -> bool:
    app_id = task.app_id or quest.app_id
    target = max(task.target, 1)
    log_fn(f"  [ACTIVITY] {quest.name} (app_id={app_id}): target {target}s")

    while True:
        if stop_event and stop_event.is_set():
            log_fn(f"  [ACTIVITY] {quest.name}: stopped.")
            return False
        resp = client.send_activity_heartbeat(quest.quest_id, app_id, terminal=False)
        p_val = (
            resp.get("progress", {})
            .get("PLAY_ACTIVITY", {})
            .get("value", 0)
        )
        done = bool(resp.get("completed_at")) or float(p_val) >= target
        pct = min(float(p_val) / target * 100.0, 100.0)
        if progress_fn:
            progress_fn(quest.quest_id, float(p_val), float(target))
        log_fn(f"  [ACTIVITY] {quest.name}: {pct:.1f}% ({float(p_val):.0f}/{target}s)")

        if done:
            if _sleep(random.uniform(3.0, 6.0), stop_event):
                return False
            client.send_activity_heartbeat(quest.quest_id, None, terminal=True)
            log_fn(f"  [ACTIVITY] {quest.name}: completed!")
            return True

        if _sleep(random.uniform(19.0, 22.0), stop_event):
            log_fn(f"  [ACTIVITY] {quest.name}: stopped.")
            return False


def get_app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def load_token() -> str:
    env_tok = os.environ.get("DISCORD_TOKEN", "").strip()
    if env_tok:
        return env_tok

    token_file = get_app_dir() / "token.txt"
    if token_file.exists():
        file_tok = token_file.read_text(encoding="utf-8").strip()
        if file_tok:
            return file_tok

    print("Enter your Discord user token (input is hidden, stored only locally):")
    tok = getpass.getpass("Token: ").strip()
    if not tok:
        raise SystemExit("No token provided.")

    save = input("Save token to local token.txt for next runs? [y/N]: ").strip().lower()
    if save == "y":
        token_file.write_text(tok + "\n", encoding="utf-8")
        print(f"Saved to {token_file}")
    return tok


def main() -> None:
    token = load_token()
    client = DiscordClient(token)

    try:
        uid, uname = client.verify_account()
    except Exception as exc:
        print(f"[ERROR] Failed to authenticate: {exc}")
        sys.exit(1)

    print(f"Logged in as: {uname} (id={uid})")
    raw = client.get_quests()

    suspended_until = raw.get("quest_access_suspended_until") or raw.get("questAccessSuspendedUntil")
    if suspended_until:
        print(f"[WARNING] Account has an active quest suspension until: {suspended_until}")
        cont = input("Continue anyway? [y/N]: ").strip().lower()
        if cont != "y":
            return

    quests = parse_quests(raw)
    completed_cnt = sum(1 for q in quests if q.completed or q.claimed)
    expired_cnt = sum(1 for q in quests if not (q.completed or q.claimed) and q.expired)
    incomplete = [q for q in quests if not q.completed and not q.claimed and not q.expired]

    print(
        f"Quests summary: {len(quests)} total | "
        f"{completed_cnt} completed | {expired_cnt} expired | {len(incomplete)} active incomplete"
    )

    if not incomplete:
        print("No active incomplete quests found.")
        return

    print("\nAvailable active incomplete quests:")
    for idx, q in enumerate(incomplete, 1):
        best = pick_best_task(q)
        t_desc = f"{best.task_type} ({best.progress:.0f}/{best.target}s)" if best else "NO_TASKS"
        status = "enrolled" if q.enrolled else "not enrolled"
        supported = "OK" if (best and best.task_type in SUPPORTED_TASKS) else "UNSUPPORTED"
        print(f"  {idx}. [{supported}] {q.name} | {t_desc} | {status}")

    print("\nOptions:")
    print("  a - Run ALL supported incomplete quests sequentially (safer, slower)")
    print("  p - Run ALL supported incomplete quests in PARALLEL (faster, ~15 min total)")
    print("  1,2,... - Run specific quest numbers sequentially (comma-separated)")
    print("  q - Quit")
    choice = input("\nSelect: ").strip().lower()

    if choice == "q" or not choice:
        return

    parallel_mode = choice == "p"
    if choice in ("a", "p"):
        selected = incomplete
    else:
        indices = []
        for part in choice.split(","):
            part = part.strip()
            if part.isdigit():
                i = int(part) - 1
                if 0 <= i < len(incomplete):
                    indices.append(i)
        selected = [incomplete[i] for i in indices]

    print_lock = threading.Lock()

    def execute_quest(q: QuestInfo, stagger_delay: float = 0.0) -> None:
        best = pick_best_task(q)
        if not best or best.task_type not in SUPPORTED_TASKS:
            ttype = best.task_type if best else "NONE"
            with print_lock:
                print(f"\n[SKIP] {q.name} (task type {ttype} is not supported via API)")
            return

        if stagger_delay > 0:
            time.sleep(stagger_delay)

        with print_lock:
            print(f"\n>>> Starting: {q.name} ({best.task_type})")
        try:
            if not q.enrolled:
                with print_lock:
                    print(f"  [{q.name}] Enrolling...")
                client.enroll_quest(q.quest_id)
                time.sleep(random.uniform(1.0, 2.5))

            if best.task_type in ("WATCH_VIDEO", "WATCH_VIDEO_ON_MOBILE"):
                run_video_quest(client, q, best)
            elif best.task_type == "PLAY_ON_DESKTOP":
                run_play_quest(client, q, best)
            elif best.task_type == "PLAY_ACTIVITY":
                run_activity_quest(client, q, best)
        except Exception as exc:
            with print_lock:
                print(f"  [ERROR] {q.name} failed: {exc}")

    if parallel_mode:
        print(f"\nLaunching {len(selected)} quests in parallel (with staggered start)...")
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(selected))) as pool:
            futures = [
                pool.submit(execute_quest, q, idx * random.uniform(2.0, 4.0))
                for idx, q in enumerate(selected)
            ]
            concurrent.futures.wait(futures)
    else:
        for q in selected:
            execute_quest(q)

    print("\nDone! Check Discord Quests tab to claim your rewards.")


if __name__ == "__main__":
    main()
