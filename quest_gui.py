#!/usr/bin/env python3
"""
Discord Quest Runner GUI (tkinter, zero external dependencies).
Allows entering a Discord token locally, viewing active quests with checkboxes,
selecting Sequential or Parallel mode, and watching live progress & logs.
"""

from __future__ import annotations

import concurrent.futures
import queue
import random
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, scrolledtext, ttk

import quest_runner as qr


BG_DARK = "#1e1f22"
BG_PANEL = "#2b2d31"
BG_CARD = "#313338"
BG_INPUT = "#111214"
FG_TEXT = "#dbdee1"
FG_MUTED = "#949ba4"
ACCENT = "#5865f2"
GREEN = "#23a55a"
RED = "#f23f43"
YELLOW = "#f0b232"


class QuestApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Discord Quest Runner")
        self.root.geometry("820x680")
        self.root.minsize(720, 560)
        self.root.configure(bg=BG_DARK)

        self.client: qr.DiscordClient | None = None
        self.quests: list[qr.QuestInfo] = []
        self.quest_vars: dict[str, tk.BooleanVar] = {}
        self.quest_status_labels: dict[str, tk.Label] = {}

        self.log_queue: queue.Queue[str] = queue.Queue()
        self.progress_queue: queue.Queue[tuple[str, float, float]] = queue.Queue()
        self.stop_event = threading.Event()
        self.is_running = False

        self.token_var = tk.StringVar()
        self.save_token_var = tk.BooleanVar(value=False)
        self.show_token_var = tk.BooleanVar(value=False)
        self.mode_var = tk.StringVar(value="sequential")
        self.account_var = tk.StringVar(value="Not connected")
        self.summary_var = tk.StringVar(value="Load quests to see active tasks")

        self._load_local_token()
        self._build_ui()
        self._poll_queues()

    def _load_local_token(self) -> None:
        token_file = qr.get_app_dir() / "token.txt"
        if token_file.exists():
            tok = token_file.read_text(encoding="utf-8").strip()
            if tok:
                self.token_var.set(tok)
                self.save_token_var.set(True)

    def _build_ui(self) -> None:
        # Top Frame: Token & Connect
        top = tk.Frame(self.root, bg=BG_PANEL, padx=12, pady=10)
        top.pack(fill=tk.X, padx=10, pady=(10, 6))

        tk.Label(
            top, text="Discord Token:", bg=BG_PANEL, fg=FG_TEXT, font=("Segoe UI", 10, "bold")
        ).grid(row=0, column=0, sticky="w")

        self.token_entry = tk.Entry(
            top,
            textvariable=self.token_var,
            show="*",
            bg=BG_INPUT,
            fg=FG_TEXT,
            insertbackground=FG_TEXT,
            relief=tk.FLAT,
            font=("Consolas", 10),
        )
        self.token_entry.grid(row=0, column=1, sticky="ew", padx=(8, 6), ipady=5)
        top.columnconfigure(1, weight=1)

        self.show_btn = tk.Button(
            top,
            text="Show",
            command=self._toggle_token,
            bg=BG_CARD,
            fg=FG_TEXT,
            relief=tk.FLAT,
            padx=8,
            cursor="hand2",
        )
        self.show_btn.grid(row=0, column=2, padx=(0, 6))

        self.connect_btn = tk.Button(
            top,
            text="Connect & Load Quests",
            command=self._on_connect,
            bg=ACCENT,
            fg="#ffffff",
            font=("Segoe UI", 9, "bold"),
            relief=tk.FLAT,
            padx=12,
            pady=5,
            cursor="hand2",
        )
        self.connect_btn.grid(row=0, column=3)

        sub_top = tk.Frame(top, bg=BG_PANEL)
        sub_top.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(6, 0))

        tk.Checkbutton(
            sub_top,
            text="Save token locally (token.txt)",
            variable=self.save_token_var,
            bg=BG_PANEL,
            fg=FG_MUTED,
            selectcolor=BG_INPUT,
            activebackground=BG_PANEL,
            activeforeground=FG_TEXT,
        ).pack(side=tk.LEFT)

        tk.Label(
            sub_top,
            textvariable=self.account_var,
            bg=BG_PANEL,
            fg=YELLOW,
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.RIGHT)

        # Middle Frame: Quests List
        mid = tk.Frame(self.root, bg=BG_PANEL, padx=12, pady=10)
        mid.pack(fill=tk.BOTH, expand=True, padx=10, pady=6)

        header = tk.Frame(mid, bg=BG_PANEL)
        header.pack(fill=tk.X, pady=(0, 6))

        tk.Label(
            header, textvariable=self.summary_var, bg=BG_PANEL, fg=FG_TEXT, font=("Segoe UI", 10, "bold")
        ).pack(side=tk.LEFT)

        tk.Button(
            header,
            text="Deselect All",
            command=lambda: self._set_all_checks(False),
            bg=BG_CARD,
            fg=FG_TEXT,
            relief=tk.FLAT,
            padx=8,
            cursor="hand2",
        ).pack(side=tk.RIGHT, padx=(4, 0))

        tk.Button(
            header,
            text="Select All",
            command=lambda: self._set_all_checks(True),
            bg=BG_CARD,
            fg=FG_TEXT,
            relief=tk.FLAT,
            padx=8,
            cursor="hand2",
        ).pack(side=tk.RIGHT)

        # Scrollable canvas for quests
        canvas_wrap = tk.Frame(mid, bg=BG_DARK)
        canvas_wrap.pack(fill=tk.BOTH, expand=True)

        self.canvas = tk.Canvas(canvas_wrap, bg=BG_DARK, highlightthickness=0)
        scrollbar = ttk.Scrollbar(canvas_wrap, orient="vertical", command=self.canvas.yview)
        self.quest_list_frame = tk.Frame(self.canvas, bg=BG_DARK)

        self.quest_list_frame.bind(
            "<Configure>",
            lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
        )
        self.canvas_window = self.canvas.create_window((0, 0), window=self.quest_list_frame, anchor="nw")
        self.canvas.bind(
            "<Configure>",
            lambda e: self.canvas.itemconfig(self.canvas_window, width=e.width),
        )
        self.canvas.configure(yscrollcommand=scrollbar.set)

        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # Controls Frame: Mode + Start/Stop
        ctrl = tk.Frame(self.root, bg=BG_PANEL, padx=12, pady=8)
        ctrl.pack(fill=tk.X, padx=10, pady=4)

        tk.Label(
            ctrl, text="Mode:", bg=BG_PANEL, fg=FG_TEXT, font=("Segoe UI", 9, "bold")
        ).pack(side=tk.LEFT, padx=(0, 8))

        tk.Radiobutton(
            ctrl,
            text="Sequential (Safer)",
            variable=self.mode_var,
            value="sequential",
            bg=BG_PANEL,
            fg=FG_TEXT,
            selectcolor=BG_INPUT,
            activebackground=BG_PANEL,
            activeforeground=FG_TEXT,
        ).pack(side=tk.LEFT, padx=(0, 12))

        tk.Radiobutton(
            ctrl,
            text="Parallel (All at once, ~15m)",
            variable=self.mode_var,
            value="parallel",
            bg=BG_PANEL,
            fg=FG_TEXT,
            selectcolor=BG_INPUT,
            activebackground=BG_PANEL,
            activeforeground=FG_TEXT,
        ).pack(side=tk.LEFT)

        self.stop_btn = tk.Button(
            ctrl,
            text="Stop",
            command=self._on_stop,
            bg=RED,
            fg="#ffffff",
            font=("Segoe UI", 9, "bold"),
            relief=tk.FLAT,
            padx=14,
            pady=5,
            state=tk.DISABLED,
            cursor="hand2",
        )
        self.stop_btn.pack(side=tk.RIGHT, padx=(6, 0))

        self.start_btn = tk.Button(
            ctrl,
            text="Start Selected",
            command=self._on_start,
            bg=GREEN,
            fg="#ffffff",
            font=("Segoe UI", 9, "bold"),
            relief=tk.FLAT,
            padx=14,
            pady=5,
            state=tk.DISABLED,
            cursor="hand2",
        )
        self.start_btn.pack(side=tk.RIGHT)

        # Logs Frame
        log_frame = tk.Frame(self.root, bg=BG_PANEL, padx=12, pady=8)
        log_frame.pack(fill=tk.BOTH, expand=False, padx=10, pady=(4, 10))

        tk.Label(
            log_frame, text="Live Logs:", bg=BG_PANEL, fg=FG_MUTED, font=("Segoe UI", 9, "bold")
        ).pack(anchor="w")

        self.log_box = scrolledtext.ScrolledText(
            log_frame,
            height=10,
            bg=BG_INPUT,
            fg=FG_TEXT,
            font=("Consolas", 9),
            relief=tk.FLAT,
            state=tk.DISABLED,
        )
        self.log_box.pack(fill=tk.BOTH, expand=True, pady=(4, 0))

    def _toggle_token(self) -> None:
        showing = self.show_token_var.get()
        self.show_token_var.set(not showing)
        self.token_entry.configure(show="" if not showing else "*")
        self.show_btn.configure(text="Hide" if not showing else "Show")

    def log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self.log_queue.put(f"[{ts}] {msg}")

    def _poll_queues(self) -> None:
        while not self.log_queue.empty():
            line = self.log_queue.get_nowait()
            self.log_box.configure(state=tk.NORMAL)
            self.log_box.insert(tk.END, line + "\n")
            self.log_box.see(tk.END)
            self.log_box.configure(state=tk.DISABLED)

        while not self.progress_queue.empty():
            qid, current, target = self.progress_queue.get_nowait()
            lbl = self.quest_status_labels.get(qid)
            if lbl:
                pct = min(current / max(target, 1.0) * 100.0, 100.0)
                lbl.configure(
                    text=f"{pct:.0f}% ({current:.0f}/{target:.0f}s)",
                    fg=GREEN if pct >= 100.0 else YELLOW,
                )

        self.root.after(150, self._poll_queues)

    def _set_all_checks(self, value: bool) -> None:
        for q in self.quests:
            best = qr.pick_best_task(q)
            if best and best.task_type in qr.SUPPORTED_TASKS and q.quest_id in self.quest_vars:
                self.quest_vars[q.quest_id].set(value)

    def _on_connect(self) -> None:
        token = self.token_var.get().strip()
        if not token:
            messagebox.showwarning("Token required", "Please paste your Discord token first.")
            return

        if self.save_token_var.get():
            (qr.get_app_dir() / "token.txt").write_text(token + "\n", encoding="utf-8")

        self.connect_btn.configure(state=tk.DISABLED)
        self.log("Connecting to Discord...")

        def worker() -> None:
            try:
                client = qr.DiscordClient(token)
                uid, uname = client.verify_account()
                raw = client.get_quests()
                suspended = raw.get("quest_access_suspended_until") or raw.get("questAccessSuspendedUntil")
                all_quests = qr.parse_quests(raw)

                completed_cnt = sum(1 for q in all_quests if q.completed or q.claimed)
                expired_cnt = sum(1 for q in all_quests if not (q.completed or q.claimed) and q.expired)
                active = [q for q in all_quests if not q.completed and not q.claimed and not q.expired]

                def ui_update() -> None:
                    self.client = client
                    self.quests = active
                    self.account_var.set(f"Connected: {uname} ({uid})")
                    self.summary_var.set(
                        f"Quests: {len(all_quests)} total | {completed_cnt} done | {expired_cnt} expired | {len(active)} active"
                    )
                    self._render_quests()
                    self.connect_btn.configure(state=tk.NORMAL)
                    self.start_btn.configure(state=tk.NORMAL if active else tk.DISABLED)
                    if suspended:
                        self.log(f"[WARNING] Account has quest suspension until: {suspended}")
                        messagebox.showwarning(
                            "Quest Suspension",
                            f"This account has an active quest restriction until:\n{suspended}",
                        )

                self.root.after(0, ui_update)
                self.log(f"Logged in as {uname} (id={uid}). Found {len(active)} active quests.")
            except Exception as exc:
                self.log(f"[ERROR] Connection failed: {exc}")
                self.root.after(0, lambda: self.connect_btn.configure(state=tk.NORMAL))

        threading.Thread(target=worker, daemon=True).start()

    def _render_quests(self) -> None:
        for child in self.quest_list_frame.winfo_children():
            child.destroy()
        self.quest_vars.clear()
        self.quest_status_labels.clear()

        if not self.quests:
            tk.Label(
                self.quest_list_frame,
                text="No active incomplete quests found.",
                bg=BG_DARK,
                fg=FG_MUTED,
                font=("Segoe UI", 10),
                pady=20,
            ).pack()
            return

        for q in self.quests:
            best = qr.pick_best_task(q)
            supported = bool(best and best.task_type in qr.SUPPORTED_TASKS)
            var = tk.BooleanVar(value=supported)
            self.quest_vars[q.quest_id] = var

            card = tk.Frame(self.quest_list_frame, bg=BG_CARD, padx=10, pady=8)
            card.pack(fill=tk.X, pady=3, padx=4)

            cb = tk.Checkbutton(
                card,
                variable=var,
                bg=BG_CARD,
                fg=FG_TEXT,
                selectcolor=BG_INPUT,
                activebackground=BG_CARD,
                state=tk.NORMAL if supported else tk.DISABLED,
            )
            cb.pack(side=tk.LEFT, padx=(0, 8))

            info = tk.Frame(card, bg=BG_CARD)
            info.pack(side=tk.LEFT, fill=tk.X, expand=True)

            tk.Label(
                info,
                text=q.name,
                bg=BG_CARD,
                fg=FG_TEXT if supported else FG_MUTED,
                font=("Segoe UI", 10, "bold"),
                anchor="w",
            ).pack(anchor="w")

            task_str = best.task_type if best else "NONE"
            enroll_str = "enrolled" if q.enrolled else "not enrolled"
            tk.Label(
                info,
                text=f"{q.app_name}  •  {task_str}  •  {enroll_str}",
                bg=BG_CARD,
                fg=FG_MUTED,
                font=("Segoe UI", 8),
                anchor="w",
            ).pack(anchor="w")

            prog_text = (
                f"{best.progress:.0f}/{best.target}s"
                if (best and supported)
                else "Unsupported"
            )
            prog_lbl = tk.Label(
                card,
                text=prog_text,
                bg=BG_CARD,
                fg=FG_TEXT if supported else RED,
                font=("Consolas", 9, "bold"),
            )
            prog_lbl.pack(side=tk.RIGHT, padx=(8, 0))
            self.quest_status_labels[q.quest_id] = prog_lbl

    def _on_start(self) -> None:
        if not self.client or self.is_running:
            return
        selected = [q for q in self.quests if self.quest_vars.get(q.quest_id, tk.BooleanVar()).get()]
        if not selected:
            messagebox.showinfo("Nothing selected", "Select at least one supported quest.")
            return

        self.is_running = True
        self.stop_event.clear()
        self.start_btn.configure(state=tk.DISABLED)
        self.connect_btn.configure(state=tk.DISABLED)
        self.stop_btn.configure(state=tk.NORMAL)

        parallel = self.mode_var.get() == "parallel"
        self.log(f"Starting {len(selected)} quest(s) in {'PARALLEL' if parallel else 'SEQUENTIAL'} mode...")

        def progress_cb(qid: str, cur: float, tgt: float) -> None:
            self.progress_queue.put((qid, cur, tgt))

        def run_one(q: qr.QuestInfo, stagger: float = 0.0) -> None:
            if stagger > 0 and self.stop_event.wait(stagger):
                return
            best = qr.pick_best_task(q)
            if not best or best.task_type not in qr.SUPPORTED_TASKS:
                return
            try:
                if not q.enrolled:
                    self.log(f"[{q.name}] Enrolling...")
                    self.client.enroll_quest(q.quest_id)
                    if self.stop_event.wait(random.uniform(1.0, 2.5)):
                        return
                if best.task_type in ("WATCH_VIDEO", "WATCH_VIDEO_ON_MOBILE"):
                    qr.run_video_quest(self.client, q, best, self.log, self.stop_event, progress_cb)
                elif best.task_type == "PLAY_ON_DESKTOP":
                    qr.run_play_quest(self.client, q, best, self.log, self.stop_event, progress_cb)
                elif best.task_type == "PLAY_ACTIVITY":
                    qr.run_activity_quest(self.client, q, best, self.log, self.stop_event, progress_cb)
            except Exception as exc:
                self.log(f"[ERROR] {q.name}: {exc}")

        def runner() -> None:
            if parallel:
                with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(selected))) as pool:
                    futs = [
                        pool.submit(run_one, q, idx * random.uniform(2.0, 4.0))
                        for idx, q in enumerate(selected)
                    ]
                    concurrent.futures.wait(futs)
            else:
                for q in selected:
                    if self.stop_event.is_set():
                        break
                    run_one(q)

            def finish() -> None:
                self.is_running = False
                self.start_btn.configure(state=tk.NORMAL)
                self.connect_btn.configure(state=tk.NORMAL)
                self.stop_btn.configure(state=tk.DISABLED)
                self.log("Finished! Check Discord Quests tab to claim rewards.")

            self.root.after(0, finish)

        threading.Thread(target=runner, daemon=True).start()

    def _on_stop(self) -> None:
        if self.is_running:
            self.stop_event.set()
            self.log("Stopping all running quests...")
            self.stop_btn.configure(state=tk.DISABLED)


def main() -> None:
    root = tk.Tk()
    QuestApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
