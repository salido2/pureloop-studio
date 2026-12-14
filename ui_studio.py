"""
PureLoop Studio — Dark-Theme Compact Desktop UI (Tkinter)
"""

from __future__ import annotations

import os
import subprocess
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from pathlib import Path
from typing import Optional

from PIL import Image, ImageTk

from audio_engine import AudioDevice, AudioEngine
from editor_dialog import SegmentEditorDialog


# Color Palette (Modern Dark Studio)
BG_ROOT = "#0F1117"
BG_CARD = "#181B24"
BG_CARD_ALT = "#1F2430"
BG_INPUT = "#252B3B"
BORDER = "#2D3446"

TEXT_PRIMARY = "#F3F4F6"
TEXT_SECONDARY = "#9CA3AF"
TEXT_MUTED = "#6B7280"

ACCENT_BLUE = "#38BDF8"
ACCENT_RED = "#EF4444"
ACCENT_RED_HOVER = "#DC2626"
ACCENT_GREEN = "#22C55E"
ACCENT_AMBER = "#F59E0B"
ACCENT_PURPLE = "#818CF8"

FONT_MAIN = ("Malgun Gothic", 10)
FONT_BOLD = ("Malgun Gothic", 10, "bold")
FONT_TITLE = ("Malgun Gothic", 12, "bold")
FONT_SMALL = ("Malgun Gothic", 9)
FONT_MONO = ("Consolas", 10)
FONT_TIMER = ("Consolas", 26, "bold")


def _format_duration(seconds: float) -> str:
    total_cs = int(seconds * 100)
    cs = total_cs % 100
    total_sec = total_cs // 100
    s = total_sec % 60
    m = (total_sec // 60) % 60
    h = total_sec // 3600
    return f"{h:02d} : {m:02d} : {s:02d} . {cs:02d}"


def _format_short_duration(seconds: float) -> str:
    total_sec = max(0, int(round(seconds)))
    m, s = divmod(total_sec, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h:d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _format_size(size_bytes: int) -> str:
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


class StudioCheckbutton(tk.Frame):
    """Large, high-visibility 20x20 custom checkbox for dark studio UI."""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        variable: tk.BooleanVar,
        command=None,
        bg: str = BG_CARD,
        fg: str = TEXT_PRIMARY,
        font=FONT_MAIN,
    ) -> None:
        super().__init__(parent, bg=bg, cursor="hand2")
        self._var = variable
        self._cmd = command
        self._bg = bg

        self._box = tk.Canvas(
            self,
            width=20,
            height=20,
            bg=bg,
            highlightthickness=0,
            cursor="hand2",
        )
        self._box.pack(side="left", padx=(0, 8))

        self._lbl = tk.Label(
            self,
            text=text,
            font=font,
            bg=bg,
            fg=fg,
            cursor="hand2",
        )
        self._lbl.pack(side="left")

        for w in (self, self._box, self._lbl):
            w.bind("<Button-1>", self._toggle)

        self._var.trace_add("write", lambda *_: self._draw())
        self._draw()

    def _toggle(self, _event=None) -> None:
        self._var.set(not self._var.get())
        if self._cmd:
            self._cmd()

    def _draw(self) -> None:
        c = self._box
        c.delete("all")
        checked = self._var.get()
        if checked:
            c.create_rectangle(1, 1, 19, 19, fill=ACCENT_BLUE, outline=ACCENT_BLUE, width=2)
            c.create_line(5, 10, 9, 14, fill="#0B1120", width=2.4, capstyle="round")
            c.create_line(9, 14, 15, 6, fill="#0B1120", width=2.4, capstyle="round")
        else:
            c.create_rectangle(1, 1, 19, 19, fill=BG_INPUT, outline="#64748B", width=2)


class PureLoopStudioApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("PureLoop Studio — 무손실 시스템 사운드 녹음")
        self.root.geometry("600x920")
        self.root.minsize(590, 860)
        self.root.configure(bg=BG_ROOT)
        icon_path = Path(__file__).resolve().parent / "pureloop.ico"
        if icon_path.exists():
            try:
                self.root.iconbitmap(default=str(icon_path))
                ico_img = Image.open(icon_path).resize((64, 64), Image.LANCZOS)
                self._app_icon_photo = ImageTk.PhotoImage(ico_img)
                self.root.iconphoto(True, self._app_icon_photo)
            except Exception:
                pass

        self.engine = AudioEngine()
        self.devices: list[AudioDevice] = []
        self.selected_device: Optional[AudioDevice] = None
        self._closing: bool = False

        self._silence_var = tk.BooleanVar(value=self.engine.config.silence_auto_pause)
        self._auto_save_var = tk.BooleanVar(value=self.engine.config.auto_save_on_silence)
        self._min_90s_var = tk.BooleanVar(value=self.engine.config.min_track_90s)
        self._use_media_var = tk.BooleanVar(value=self.engine.config.use_media_title)
        self._discard_abort_var = tk.BooleanVar(value=self.engine.config.discard_on_abort)
        self._filename_var = tk.StringVar(value="")
        self._filename_var.trace_add("write", self._on_filename_changed)
        self._filename_placeholder = "자동 (Edge 제목)"
        self._device_var = tk.StringVar()

        self._setup_ttk_styles()
        self._build_ui()
        self._load_devices()
        self._refresh_recent_files()

        # Global shortcut inside window: Ctrl+Shift+R
        self.root.bind("<Control-Shift-R>", lambda e: self._toggle_record_shortcut())
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Start UI meter & timer loop (~30 FPS)
        self._tick()

    def _setup_ttk_styles(self) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "Studio.TCombobox",
            fieldbackground=BG_INPUT,
            background=BG_INPUT,
            foreground=TEXT_PRIMARY,
            bordercolor=BORDER,
            arrowcolor=TEXT_PRIMARY,
            padding=5,
        )
        style.map(
            "Studio.TCombobox",
            fieldbackground=[("readonly", BG_INPUT)],
            selectbackground=[("readonly", BG_INPUT)],
            selectforeground=[("readonly", TEXT_PRIMARY)],
        )

    # ------------------------------------------------------------------
    # UI Layout
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        # 1. Header Bar
        header = tk.Frame(self.root, bg=BG_ROOT, padx=16, pady=12)
        header.pack(fill="x")

        title_lbl = tk.Label(
            header,
            text="🎧  PureLoop Studio",
            font=FONT_TITLE,
            bg=BG_ROOT,
            fg=TEXT_PRIMARY,
        )
        title_lbl.pack(side="left")

        badge_lbl = tk.Label(
            header,
            text="LOSSLESS",
            font=("Consolas", 8, "bold"),
            bg="#1E3A5F",
            fg=ACCENT_BLUE,
            padx=6,
            pady=2,
        )
        badge_lbl.pack(side="left", padx=(8, 0))

        # Corner Menu / Settings + Mic (tucked in corner as requested)
        corner_frame = tk.Frame(header, bg=BG_ROOT)
        corner_frame.pack(side="right")

        self.mic_corner_btn = tk.Button(
            corner_frame,
            text="🎤",
            font=("Segoe UI Emoji", 10),
            bg=BG_CARD,
            fg=TEXT_MUTED,
            activebackground=BG_INPUT,
            activeforeground=TEXT_PRIMARY,
            relief="flat",
            bd=0,
            padx=8,
            pady=4,
            cursor="hand2",
            command=self._show_mic_future_notice,
        )
        self.mic_corner_btn.pack(side="left", padx=(0, 6))

        settings_btn = tk.Button(
            corner_frame,
            text="⚙ 설정",
            font=FONT_SMALL,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            activebackground=BG_INPUT,
            activeforeground=TEXT_PRIMARY,
            relief="flat",
            bd=0,
            padx=10,
            pady=4,
            cursor="hand2",
            command=self._open_settings_dialog,
        )
        settings_btn.pack(side="left")

        # 2. Source & Quick Options Card
        source_card = tk.Frame(
            self.root,
            bg=BG_CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
            padx=14,
            pady=12,
        )
        source_card.pack(fill="x", padx=16, pady=(0, 12))

        dev_row = tk.Frame(source_card, bg=BG_CARD)
        dev_row.pack(fill="x")

        tk.Label(
            dev_row,
            text="🔊 출력 장치",
            font=FONT_BOLD,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
        ).pack(side="left")

        refresh_btn = tk.Button(
            dev_row,
            text="↻",
            font=FONT_BOLD,
            bg=BG_INPUT,
            fg=TEXT_SECONDARY,
            activebackground=BORDER,
            activeforeground=TEXT_PRIMARY,
            relief="flat",
            bd=0,
            padx=8,
            pady=2,
            cursor="hand2",
            command=self._load_devices,
        )
        refresh_btn.pack(side="right", padx=(6, 0))

        self.device_combo = ttk.Combobox(
            dev_row,
            textvariable=self._device_var,
            state="readonly",
            style="Studio.TCombobox",
            font=FONT_SMALL,
        )
        self.device_combo.pack(side="right", fill="x", expand=True, padx=(10, 0))
        self.device_combo.bind("<<ComboboxSelected>>", self._on_device_changed)

        opt_row = tk.Frame(source_card, bg=BG_CARD)
        opt_row.pack(fill="x", pady=(10, 0))

        StudioCheckbutton(
            opt_row,
            text="🔇 무음 자동 일시정지 (소리 멈추면 대기)",
            variable=self._silence_var,
            command=self._on_silence_toggle,
        ).pack(side="left")

        # Row 2: Filename prefix (sequence) + Auto-save on silence / fade-out
        opt_row2 = tk.Frame(source_card, bg=BG_CARD)
        opt_row2.pack(fill="x", pady=(8, 0))

        tk.Label(
            opt_row2,
            text="파일명",
            font=FONT_MAIN,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
        ).pack(side="left", padx=(2, 6))

        self.filename_entry = tk.Entry(
            opt_row2,
            textvariable=self._filename_var,
            width=14,
            font=FONT_MAIN,
            bg=BG_INPUT,
            fg=TEXT_MUTED,
            insertbackground=TEXT_PRIMARY,
            relief="flat",
        )
        self.filename_entry.pack(side="left", ipady=2)
        self.filename_entry.bind("<FocusIn>", self._on_filename_focus_in)
        self.filename_entry.bind("<FocusOut>", self._on_filename_focus_out)
        self.filename_entry.bind("<KeyRelease>", self._on_filename_typed)
        self._sync_filename_placeholder()

        tk.Label(
            opt_row2,
            text="_1",
            font=("Consolas", 9),
            bg=BG_CARD,
            fg=TEXT_MUTED,
        ).pack(side="left", padx=(4, 12))

        StudioCheckbutton(
            opt_row2,
            text="자동 저장 (무음/페이드/AI 곡전환)",
            variable=self._auto_save_var,
            command=self._on_auto_save_toggle,
        ).pack(side="left")

        # Row 3: Use media title as filename + Min 1m30s split guard
        opt_row3 = tk.Frame(source_card, bg=BG_CARD)
        opt_row3.pack(fill="x", pady=(7, 0))

        StudioCheckbutton(
            opt_row3,
            text="재생 제목으로 저장",
            variable=self._use_media_var,
            command=self._on_use_media_toggle,
        ).pack(side="left", padx=(0, 14))

        StudioCheckbutton(
            opt_row3,
            text="최소 1분 30초 이상일 때만 곡 분리",
            variable=self._min_90s_var,
            command=self._on_min_90s_toggle,
        ).pack(side="left")

        # Row 4: Discard on abort
        opt_row4 = tk.Frame(source_card, bg=BG_CARD)
        opt_row4.pack(fill="x", pady=(7, 0))

        StudioCheckbutton(
            opt_row4,
            text="중단시 해당 곡 저장 안함",
            variable=self._discard_abort_var,
            command=self._on_discard_abort_toggle,
        ).pack(side="left")

        # 3. Live Studio Visualizer Card (Waveform + L/R Meters)
        viz_card = tk.Frame(
            self.root,
            bg=BG_CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
            padx=14,
            pady=10,
        )
        viz_card.pack(fill="x", padx=16, pady=(0, 10))

        self.wave_canvas = tk.Canvas(
            viz_card,
            height=78,
            bg="#11141C",
            highlightthickness=0,
        )
        self.wave_canvas.pack(fill="x", pady=(0, 8))

        # L / R Peak Meters
        self.meter_canvas = tk.Canvas(
            viz_card,
            height=46,
            bg=BG_CARD,
            highlightthickness=0,
        )
        self.meter_canvas.pack(fill="x")

        # 4. Transport & Timer Card
        transport_card = tk.Frame(
            self.root,
            bg=BG_CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
            padx=14,
            pady=14,
        )
        transport_card.pack(fill="x", padx=16, pady=(0, 12))

        self.timer_label = tk.Label(
            transport_card,
            text="00 : 00 : 00 . 00",
            font=FONT_TIMER,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
        )
        self.timer_label.pack()

        self.status_label = tk.Label(
            transport_card,
            text="● 대기 중 — FLAC 24-bit / 48kHz",
            font=FONT_SMALL,
            bg=BG_CARD,
            fg=ACCENT_BLUE,
        )
        self.status_label.pack(pady=(2, 2))

        self.media_label = tk.Label(
            transport_card,
            text="",
            font=("Malgun Gothic", 8),
            bg=BG_CARD,
            fg=TEXT_MUTED,
        )
        self.media_label.pack(pady=(0, 8))

        self.btn_frame = tk.Frame(transport_card, bg=BG_CARD)
        self.btn_frame.pack()
        self._render_transport_buttons()

        # 5. Recent Recordings Card
        recent_card = tk.Frame(
            self.root,
            bg=BG_CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
            padx=14,
            pady=12,
        )
        recent_card.pack(fill="both", expand=True, padx=16, pady=(0, 14))

        recent_hdr = tk.Frame(recent_card, bg=BG_CARD)
        recent_hdr.pack(fill="x", pady=(0, 8))

        tk.Label(
            recent_hdr,
            text="📁 최근 녹음 파일",
            font=FONT_BOLD,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
        ).pack(side="left")

        open_dir_btn = tk.Button(
            recent_hdr,
            text="폴더 열기",
            font=FONT_SMALL,
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            activebackground=BORDER,
            activeforeground=TEXT_PRIMARY,
            relief="flat",
            bd=0,
            padx=10,
            pady=3,
            cursor="hand2",
            command=self._open_output_folder,
        )
        open_dir_btn.pack(side="right")

        # Scrollable list container
        list_container = tk.Frame(recent_card, bg=BG_CARD_ALT)
        list_container.pack(fill="both", expand=True)

        self.recent_canvas = tk.Canvas(
            list_container,
            bg=BG_CARD_ALT,
            height=190,
            highlightthickness=0,
        )
        scrollbar = ttk.Scrollbar(
            list_container, orient="vertical", command=self.recent_canvas.yview
        )
        self.recent_inner = tk.Frame(self.recent_canvas, bg=BG_CARD_ALT)

        self.recent_inner.bind(
            "<Configure>",
            lambda e: self.recent_canvas.configure(
                scrollregion=self.recent_canvas.bbox("all")
            ),
        )
        self._recent_window_id = self.recent_canvas.create_window(
            (0, 0), window=self.recent_inner, anchor="nw"
        )
        self.recent_canvas.bind(
            "<Configure>",
            lambda e: self.recent_canvas.itemconfigure(
                self._recent_window_id, width=e.width
            ),
        )
        self.recent_canvas.configure(yscrollcommand=scrollbar.set)

        self.recent_canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.path_label = tk.Label(
            recent_card,
            text=str(self.engine.config.output_dir),
            font=("Consolas", 8),
            bg=BG_CARD,
            fg=TEXT_MUTED,
            anchor="w",
        )
        self.path_label.pack(fill="x", pady=(6, 0))

    # ------------------------------------------------------------------
    # Transport Buttons & State
    # ------------------------------------------------------------------
    def _render_transport_buttons(self) -> None:
        for w in self.btn_frame.winfo_children():
            w.destroy()

        media_title = self.engine.current_media_title
        if media_title:
            short_title = (media_title[:48] + "...") if len(media_title) > 50 else media_title
            self.media_label.config(text=f"🎵 감지된 재생 미디어: {short_title}")
        else:
            self.media_label.config(text="")

        state = self.engine.state
        if state == "IDLE":
            rec_btn = tk.Button(
                self.btn_frame,
                text="●  녹음 시작",
                font=FONT_BOLD,
                bg=ACCENT_RED,
                fg="#FFFFFF",
                activebackground=ACCENT_RED_HOVER,
                activeforeground="#FFFFFF",
                relief="flat",
                bd=0,
                padx=26,
                pady=9,
                cursor="hand2",
                command=self._start_recording,
            )
            rec_btn.pack(side="left")

        elif state == "RECORDING":
            pause_btn = tk.Button(
                self.btn_frame,
                text="⏸  일시정지",
                font=FONT_BOLD,
                bg=BG_INPUT,
                fg=TEXT_PRIMARY,
                activebackground=BORDER,
                activeforeground=TEXT_PRIMARY,
                relief="flat",
                bd=0,
                padx=18,
                pady=9,
                cursor="hand2",
                command=self._pause_recording,
            )
            pause_btn.pack(side="left", padx=(0, 8))

            stop_btn = tk.Button(
                self.btn_frame,
                text="💾  저장 완료",
                font=FONT_BOLD,
                bg=ACCENT_BLUE,
                fg="#0B1120",
                activebackground="#0EA5E9",
                activeforeground="#0B1120",
                relief="flat",
                bd=0,
                padx=16,
                pady=9,
                cursor="hand2",
                command=self._stop_recording,
            )
            stop_btn.pack(side="left", padx=(0, 8))

            abort_btn = tk.Button(
                self.btn_frame,
                text="⏹  중단",
                font=FONT_SMALL,
                bg=BG_INPUT,
                fg=TEXT_SECONDARY,
                activebackground=BORDER,
                activeforeground=ACCENT_RED,
                relief="flat",
                bd=0,
                padx=14,
                pady=9,
                cursor="hand2",
                command=self._abort_recording,
            )
            abort_btn.pack(side="left")

        elif state == "PAUSED":
            resume_btn = tk.Button(
                self.btn_frame,
                text="▶  재개",
                font=FONT_BOLD,
                bg=ACCENT_GREEN,
                fg="#052E16",
                activebackground="#16A34A",
                activeforeground="#052E16",
                relief="flat",
                bd=0,
                padx=16,
                pady=9,
                cursor="hand2",
                command=self._resume_recording,
            )
            resume_btn.pack(side="left", padx=(0, 8))

            stop_btn = tk.Button(
                self.btn_frame,
                text="⏹  정지 및 저장",
                font=FONT_BOLD,
                bg=ACCENT_BLUE,
                fg="#0B1120",
                activebackground="#0EA5E9",
                activeforeground="#0B1120",
                relief="flat",
                bd=0,
                padx=16,
                pady=9,
                cursor="hand2",
                command=self._stop_recording,
            )
            stop_btn.pack(side="left", padx=(0, 8))

            cancel_btn = tk.Button(
                self.btn_frame,
                text="🗑  취소",
                font=FONT_SMALL,
                bg=BG_INPUT,
                fg=TEXT_SECONDARY,
                activebackground=BORDER,
                activeforeground=ACCENT_RED,
                relief="flat",
                bd=0,
                padx=12,
                pady=9,
                cursor="hand2",
                command=self._cancel_recording,
            )
            cancel_btn.pack(side="left")

    def _quality_label(self) -> str:
        cfg = self.engine.config
        sr_khz = self.engine.active_samplerate / 1000.0
        sr_str = f"{sr_khz:g}kHz"
        if cfg.file_format == "FLAC":
            return f"FLAC 24-bit / {sr_str}"
        depth = "32-bit Float" if cfg.bit_depth == "FLOAT" else "24-bit"
        return f"WAV {depth} / {sr_str}"

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def _load_devices(self) -> None:
        self.devices = self.engine.get_loopback_devices()
        names = [d.name for d in self.devices]
        self.device_combo["values"] = names
        if self.devices:
            self.selected_device = self.devices[0]
            self._device_var.set(self.selected_device.name)
            try:
                self.engine.start_monitoring(self.selected_device)
            except Exception as exc:
                messagebox.showerror("장치 오류", f"오디오 장치를 열 수 없습니다:\n{exc}")
        else:
            self._device_var.set("사용 가능한 루프백 출력 장치 없음")

    def _on_device_changed(self, _event=None) -> None:
        if self.engine.state != "IDLE":
            messagebox.showinfo("알림", "녹음 중에는 출력 장치를 변경할 수 없습니다.")
            if self.selected_device:
                self._device_var.set(self.selected_device.name)
            return
        idx = self.device_combo.current()
        if 0 <= idx < len(self.devices):
            self.selected_device = self.devices[idx]
            try:
                self.engine.start_monitoring(self.selected_device)
            except Exception as exc:
                messagebox.showerror("장치 오류", f"오디오 장치를 열 수 없습니다:\n{exc}")

    def _on_silence_toggle(self) -> None:
        self.engine.config.silence_auto_pause = self._silence_var.get()

    def _on_auto_save_toggle(self) -> None:
        self.engine.config.auto_save_on_silence = self._auto_save_var.get()

    def _on_min_90s_toggle(self) -> None:
        self.engine.set_min_track_90s(self._min_90s_var.get())

    def _sync_filename_placeholder(self) -> None:
        val = self._filename_var.get()
        if not val and self._use_media_var.get():
            self._filename_var.set(self._filename_placeholder)
            self.filename_entry.config(fg=TEXT_MUTED)
        elif val == self._filename_placeholder:
            self.filename_entry.config(fg=TEXT_MUTED)
        else:
            self.filename_entry.config(fg=TEXT_PRIMARY)

    def _on_filename_focus_in(self, _event=None) -> None:
        if self._filename_var.get() == self._filename_placeholder:
            self._filename_var.set("")
            self.filename_entry.config(fg=TEXT_PRIMARY)

    def _on_filename_focus_out(self, _event=None) -> None:
        self._sync_filename_placeholder()

    def _on_use_media_toggle(self) -> None:
        enabled = self._use_media_var.get()
        self.engine.config.use_media_title = enabled
        if enabled:
            if self._filename_var.get() == self._filename_placeholder:
                return
            self._filename_var.set("")
            self._sync_filename_placeholder()
        else:
            if self._filename_var.get() == self._filename_placeholder:
                self._filename_var.set("")
            self.filename_entry.config(fg=TEXT_PRIMARY)

    def _on_filename_typed(self, _event=None) -> None:
        val = self._filename_var.get()
        if val and val != self._filename_placeholder and self._use_media_var.get():
            self._use_media_var.set(False)
            self.engine.config.use_media_title = False
            self.filename_entry.config(fg=TEXT_PRIMARY)

    def _on_discard_abort_toggle(self) -> None:
        self.engine.config.discard_on_abort = self._discard_abort_var.get()

    def _on_filename_changed(self, *_args) -> None:
        val = self._filename_var.get()
        if val == self._filename_placeholder:
            self.engine.config.filename_prefix = ""
        else:
            self.engine.config.filename_prefix = val

    def _abort_recording(self) -> None:
        if self.engine.config.discard_on_abort:
            self.engine.cancel_recording()
            self._render_transport_buttons()
            self.status_label.config(
                text="✖ 녹음 중단됨 (저장 안 함)",
                fg=TEXT_SECONDARY,
            )
        else:
            self._stop_recording()

    def _auto_save_silence_recording(self) -> None:
        self.engine.finalize_track_and_wait()
        self.status_label.config(
            text="🎵 무음 감지 — 현재 곡 저장 후 다음 곡 대기 중 (녹음 유지)",
            fg=ACCENT_AMBER,
        )

    def _start_recording(self) -> None:
        if not self.selected_device:
            messagebox.showwarning("장치 없음", "녹음할 출력 장치를 먼저 선택하세요.")
            return
        try:
            self.engine.stop_playback()
            self.engine.start_recording()
            self._render_transport_buttons()
        except Exception as exc:
            messagebox.showerror("녹음 오류", f"녹음을 시작할 수 없습니다:\n{exc}")

    def _pause_recording(self) -> None:
        self.engine.pause_recording()
        self._render_transport_buttons()

    def _resume_recording(self) -> None:
        self.engine.resume_recording()
        self._render_transport_buttons()

    def _stop_recording(self) -> None:
        saved_path = self.engine.stop_recording()
        self._render_transport_buttons()
        self._refresh_recent_files()
        if saved_path:
            self.status_label.config(
                text=f"✔ 저장 완료: {saved_path.name}",
                fg=ACCENT_GREEN,
            )

    def _cancel_recording(self) -> None:
        self.engine.cancel_recording()
        self._render_transport_buttons()

    def _toggle_record_shortcut(self) -> None:
        if self.engine.state == "IDLE":
            self._start_recording()
        else:
            self._stop_recording()

    def _open_output_folder(self) -> None:
        out_dir = self.engine.config.output_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(out_dir))
        except Exception:
            subprocess.Popen(["explorer", str(out_dir)])

    # ------------------------------------------------------------------
    # Recent Files, Playback & Quick Trim
    # ------------------------------------------------------------------
    def _refresh_recent_files(self) -> None:
        for w in self.recent_inner.winfo_children():
            w.destroy()

        out_dir = self.engine.config.output_dir
        self.path_label.config(text=str(out_dir))
        if not out_dir.exists():
            return

        files = [
            p
            for p in out_dir.iterdir()
            if p.is_file() and p.suffix.lower() in (".wav", ".flac")
        ]
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        files = files[:15]

        if not files:
            tk.Label(
                self.recent_inner,
                text="아직 저장된 녹음 파일이 없습니다.",
                font=FONT_SMALL,
                bg=BG_CARD_ALT,
                fg=TEXT_MUTED,
                pady=20,
            ).pack(fill="x")
            return

        for fpath in files:
            dur, size_b, _ = self.engine.get_file_info(fpath)
            row = tk.Frame(self.recent_inner, bg=BG_CARD_ALT, padx=8, pady=5, cursor="hand2")
            row.pack(fill="x", pady=1)

            is_this_playing = (
                self.engine.is_playing and self.engine.playing_path == fpath
            )
            play_btn = tk.Button(
                row,
                text="⏹" if is_this_playing else "▶",
                font=FONT_SMALL,
                bg=ACCENT_BLUE if is_this_playing else BG_INPUT,
                fg="#0B1120" if is_this_playing else TEXT_PRIMARY,
                relief="flat",
                bd=0,
                width=3,
                cursor="hand2",
                command=lambda p=fpath: self._toggle_play(p),
            )
            play_btn.pack(side="left", padx=(0, 8))

            name_lbl = tk.Label(
                row,
                text=fpath.name,
                font=FONT_MONO,
                bg=BG_CARD_ALT,
                fg=ACCENT_BLUE if is_this_playing else TEXT_PRIMARY,
                anchor="w",
                cursor="hand2",
            )
            name_lbl.pack(side="left", fill="x", expand=True)

            meta_lbl = tk.Label(
                row,
                text=f"{_format_short_duration(dur)} · {_format_size(size_b)}",
                font=FONT_SMALL,
                bg=BG_CARD_ALT,
                fg=TEXT_SECONDARY,
                padx=8,
                cursor="hand2",
            )
            meta_lbl.pack(side="left")

            for clickable in (row, name_lbl, meta_lbl):
                clickable.bind("<Button-1>", lambda _e, p=fpath: self._toggle_play(p))

            del_btn = tk.Button(
                row,
                text="삭제",
                font=FONT_SMALL,
                bg=BG_INPUT,
                fg=TEXT_SECONDARY,
                activebackground=BORDER,
                activeforeground=ACCENT_RED,
                relief="flat",
                bd=0,
                padx=7,
                cursor="hand2",
                command=lambda p=fpath: self._delete_file(p),
            )
            del_btn.pack(side="right", padx=(4, 0))

            rename_btn = tk.Button(
                row,
                text="이름",
                font=FONT_SMALL,
                bg=BG_INPUT,
                fg=TEXT_SECONDARY,
                activebackground=BORDER,
                activeforeground=TEXT_PRIMARY,
                relief="flat",
                bd=0,
                padx=7,
                cursor="hand2",
                command=lambda p=fpath: self._rename_file(p),
            )
            rename_btn.pack(side="right", padx=(4, 0))

            trim_btn = tk.Button(
                row,
                text="✂ 편집",
                font=FONT_SMALL,
                bg=BG_INPUT,
                fg=TEXT_SECONDARY,
                activebackground=BORDER,
                activeforeground=TEXT_PRIMARY,
                relief="flat",
                bd=0,
                padx=7,
                cursor="hand2",
                command=lambda p=fpath, d=dur: self._open_trim_dialog(p, d),
            )
            trim_btn.pack(side="right")

    def _rename_file(self, filepath: Path) -> None:
        new_stem = simpledialog.askstring(
            "파일 이름 변경",
            f"새 파일 이름을 입력하세요 (확장자 {filepath.suffix} 자동 유지):",
            initialvalue=filepath.stem,
            parent=self.root,
        )
        if not new_stem:
            return
        invalid = '<>:"/\\|?*'
        safe_stem = "".join("_" if ch in invalid else ch for ch in new_stem).strip()
        if not safe_stem:
            return
        target = filepath.with_name(f"{safe_stem}{filepath.suffix}")
        if target == filepath:
            return
        if target.exists():
            messagebox.showwarning("이름 중복", f"'{target.name}' 파일이 이미 존재합니다.")
            return
        if self.engine.is_playing and self.engine.playing_path == filepath:
            self.engine.stop_playback()
        try:
            filepath.rename(target)
            self._refresh_recent_files()
            self.status_label.config(
                text=f"✔ 이름 변경: {target.name}",
                fg=ACCENT_GREEN,
            )
        except Exception as exc:
            messagebox.showerror(
                "이름 변경 오류",
                f"파일 이름을 변경할 수 없습니다 (외부 플레이어에서 열려 있을 수 있습니다):\n{exc}",
            )

    def _delete_file(self, filepath: Path) -> None:
        if not messagebox.askyesno(
            "파일 삭제",
            f"'{filepath.name}' 파일을 삭제하시겠습니까?",
        ):
            return
        if self.engine.is_playing and self.engine.playing_path == filepath:
            self.engine.stop_playback()
        try:
            if filepath.exists():
                filepath.unlink()
            self._refresh_recent_files()
            self.status_label.config(
                text=f"🗑 삭제됨: {filepath.name}",
                fg=TEXT_SECONDARY,
            )
        except Exception as exc:
            messagebox.showerror("삭제 오류", f"파일을 삭제할 수 없습니다:\n{exc}")

    def _toggle_play(self, filepath: Path) -> None:
        if self.engine.is_playing and self.engine.playing_path == filepath:
            self.engine.stop_playback()
            self._refresh_recent_files()
        else:
            self.engine.play_file(
                filepath,
                on_finish=lambda: self.root.after(0, self._refresh_recent_files),
            )
            self._refresh_recent_files()

    def _open_trim_dialog(self, filepath: Path, duration: float) -> None:
        if duration <= 0.1:
            messagebox.showinfo("알림", "파일 길이가 너무 짧아 편집할 수 없습니다.")
            return
        self.engine.stop_playback()
        SegmentEditorDialog(
            self.root,
            self.engine,
            filepath,
            on_saved=self._refresh_recent_files,
        )

    # ------------------------------------------------------------------
    # Settings & Corner Mic Notice
    # ------------------------------------------------------------------
    def _show_mic_future_notice(self) -> None:
        messagebox.showinfo(
            "마이크 믹싱 (추후 지원)",
            "현재 PC 버전은 컴퓨터 내부 소리(WASAPI Loopback) 무손실 녹음에 집중되어 있습니다.\n"
            "마이크 동시 녹음 기능은 추후 업데이트를 위해 엔진에 예비 슬롯으로 보존되어 있습니다.",
        )

    def _open_settings_dialog(self) -> None:
        dlg = tk.Toplevel(self.root)
        dlg.title("스튜디오 설정")
        dlg.geometry("450x450")
        dlg.minsize(430, 430)
        dlg.configure(bg=BG_ROOT)
        dlg.transient(self.root)
        dlg.grab_set()

        cfg = self.engine.config
        fmt_var = tk.StringVar(value=cfg.file_format)
        depth_var = tk.StringVar(value=cfg.bit_depth)
        dir_var = tk.StringVar(value=str(cfg.output_dir))

        tk.Label(
            dlg, text="⚙ 오디오 및 저장 설정", font=FONT_TITLE, bg=BG_ROOT, fg=TEXT_PRIMARY
        ).pack(anchor="w", padx=18, pady=(14, 10))

        # Format
        fmt_box = tk.Frame(dlg, bg=BG_CARD, padx=12, pady=10)
        fmt_box.pack(fill="x", padx=18, pady=(0, 10))
        tk.Label(fmt_box, text="저장 파일 포맷", font=FONT_BOLD, bg=BG_CARD, fg=TEXT_PRIMARY).pack(
            anchor="w"
        )
        tk.Radiobutton(
            fmt_box,
            text="WAV — 무손실 원본 (최고 호환성 · 추천)",
            variable=fmt_var,
            value="WAV",
            font=FONT_SMALL,
            bg=BG_CARD,
            fg=TEXT_SECONDARY,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
        ).pack(anchor="w", pady=(4, 0))
        tk.Radiobutton(
            fmt_box,
            text="FLAC — 무손실 압축 (음질 100% 동일 · 용량 절약)",
            variable=fmt_var,
            value="FLAC",
            font=FONT_SMALL,
            bg=BG_CARD,
            fg=TEXT_SECONDARY,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
        ).pack(anchor="w")

        # Bit Depth
        depth_box = tk.Frame(dlg, bg=BG_CARD, padx=12, pady=10)
        depth_box.pack(fill="x", padx=18, pady=(0, 10))
        tk.Label(depth_box, text="WAV 비트 심도", font=FONT_BOLD, bg=BG_CARD, fg=TEXT_PRIMARY).pack(
            anchor="w"
        )
        rb_24 = tk.Radiobutton(
            depth_box,
            text="24-bit PCM (스튜디오 표준 최상 음질)",
            variable=depth_var,
            value="PCM_24",
            font=FONT_SMALL,
            bg=BG_CARD,
            fg=TEXT_SECONDARY,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
        )
        rb_24.pack(anchor="w", pady=(4, 0))
        rb_32 = tk.Radiobutton(
            depth_box,
            text="32-bit Float (고음량 피크 클리핑 방지 · 추천)",
            variable=depth_var,
            value="FLOAT",
            font=FONT_SMALL,
            bg=BG_CARD,
            fg=TEXT_SECONDARY,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
        )
        rb_32.pack(anchor="w")

        depth_note = tk.Label(
            depth_box,
            text="",
            font=("Malgun Gothic", 8),
            bg=BG_CARD,
            fg=ACCENT_AMBER,
        )
        depth_note.pack(anchor="w", pady=(2, 0))

        def sync_depth_state(*_args):
            is_wav = fmt_var.get() == "WAV"
            st = "normal" if is_wav else "disabled"
            rb_24.config(state=st)
            rb_32.config(state=st)
            if is_wav:
                depth_note.config(text="")
            else:
                depth_note.config(text="※ FLAC 규격은 최대 24-bit까지 지원 (32-bit는 WAV 선택 시 적용)")

        fmt_var.trace_add("write", sync_depth_state)
        sync_depth_state()

        # Output dir
        dir_box = tk.Frame(dlg, bg=BG_CARD, padx=12, pady=10)
        dir_box.pack(fill="x", padx=18, pady=(0, 10))
        tk.Label(dir_box, text="저장 폴더", font=FONT_BOLD, bg=BG_CARD, fg=TEXT_PRIMARY).pack(
            anchor="w"
        )
        dir_row = tk.Frame(dir_box, bg=BG_CARD)
        dir_row.pack(fill="x", pady=(4, 0))
        tk.Entry(
            dir_row,
            textvariable=dir_var,
            font=FONT_SMALL,
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            relief="flat",
        ).pack(side="left", fill="x", expand=True, ipady=3)

        def browse():
            chosen = filedialog.askdirectory(initialdir=dir_var.get())
            if chosen:
                dir_var.set(chosen)

        tk.Button(
            dir_row,
            text="변경",
            font=FONT_SMALL,
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            relief="flat",
            padx=10,
            command=browse,
        ).pack(side="right", padx=(6, 0))

        # Bottom row: corner mic note + Save button
        bottom = tk.Frame(dlg, bg=BG_ROOT)
        bottom.pack(fill="x", padx=18, pady=(6, 12))

        tk.Label(
            bottom,
            text="🎤 마이크 입력: 추후 지원 예정",
            font=("Malgun Gothic", 8),
            bg=BG_ROOT,
            fg=TEXT_MUTED,
        ).pack(side="left")

        def save_settings():
            cfg.file_format = fmt_var.get()
            cfg.bit_depth = depth_var.get()
            cfg.output_dir = Path(dir_var.get())
            cfg.output_dir.mkdir(parents=True, exist_ok=True)
            dlg.destroy()
            self._refresh_recent_files()

        tk.Button(
            bottom,
            text="적용",
            font=FONT_BOLD,
            bg=ACCENT_BLUE,
            fg="#0B1120",
            relief="flat",
            padx=18,
            pady=6,
            cursor="hand2",
            command=save_settings,
        ).pack(side="right")

    # ------------------------------------------------------------------
    # Real-time Visualization Loop
    # ------------------------------------------------------------------
    def _tick(self) -> None:
        if self._closing:
            return
        meter = self.engine.get_meter()
        self._draw_waveform(meter.waveform)
        self._draw_meters(meter.left_db, meter.right_db, meter.peak_db)

        for ev_kind, prev_name, new_name in self.engine.pop_events():
            if ev_kind == "SPLIT":
                self._refresh_recent_files()
                self.status_label.config(
                    text=f"🎵 곡 전환 감지: {prev_name} 저장 → {new_name}",
                    fg=ACCENT_GREEN,
                )
            elif ev_kind == "SAVED_WAIT":
                self._refresh_recent_files()
                self.status_label.config(
                    text=f"✔ 자동 저장: {prev_name} — 다음 곡 대기 중 (녹음 유지)",
                    fg=ACCENT_AMBER,
                )
            elif ev_kind == "NEXT_STARTED":
                self.status_label.config(
                    text=f"● 다음 곡 녹음 시작: {new_name}",
                    fg=ACCENT_RED,
                )

        media_title = self.engine.current_media_title
        if media_title:
            short_title = (media_title[:48] + "...") if len(media_title) > 50 else media_title
            self.media_label.config(text=f"🎵 감지된 재생 미디어: {short_title}")
        else:
            self.media_label.config(text="")

        state = self.engine.state
        if state == "RECORDING":
            if self.engine.should_auto_save_on_silence():
                self._auto_save_silence_recording()
            elif self.engine.is_waiting_next_song:
                self.timer_label.config(text="00 : 00 : 00 . 00")
                if not self.status_label.cget("text").startswith("✔ "):
                    self.status_label.config(
                        text="🎵 다음 곡 대기 중 (녹음 계속 유지)",
                        fg=ACCENT_AMBER,
                    )
            else:
                self.timer_label.config(text=_format_duration(self.engine.recorded_seconds))
                if self.engine.is_auto_paused:
                    self.status_label.config(
                        text=f"🔇 무음 감지 — 자동 대기 중 ({self._quality_label()})",
                        fg=ACCENT_AMBER,
                    )
                elif not (
                    self.status_label.cget("text").startswith("🎵 ")
                    or self.status_label.cget("text").startswith("● 다음 곡")
                ):
                    self.status_label.config(
                        text=f"● 녹음 중 — {self._quality_label()}",
                        fg=ACCENT_RED,
                    )
        elif state == "PAUSED":
            self.timer_label.config(text=_format_duration(self.engine.recorded_seconds))
            self.status_label.config(
                text=f"⏸ 일시정지됨 — {self._quality_label()}",
                fg=ACCENT_AMBER,
            )
        else:
            self.timer_label.config(text="00 : 00 : 00 . 00")
            cur_txt = self.status_label.cget("text")
            if not (cur_txt.startswith("✔ ") or cur_txt.startswith("✖ ") or cur_txt.startswith("🗑 ")):
                self.status_label.config(
                    text=f"● 대기 중 — {self._quality_label()}",
                    fg=ACCENT_BLUE,
                )

        if not self._closing:
            self.root.after(33, self._tick)

    def _draw_waveform(self, waveform: tuple[float, ...]) -> None:
        c = self.wave_canvas
        w = c.winfo_width()
        h = c.winfo_height()
        if w <= 10 or h <= 10:
            return
        c.delete("all")

        mid_y = h / 2.0
        c.create_line(0, mid_y, w, mid_y, fill="#1F2430", width=1)

        if not waveform:
            return

        color = ACCENT_BLUE
        if self.engine.state == "RECORDING":
            color = ACCENT_AMBER if self.engine.is_auto_paused else ACCENT_RED
        elif self.engine.state == "PAUSED":
            color = ACCENT_AMBER

        n = len(waveform)
        step = w / float(n)
        bar_w = max(2.0, step * 0.58)

        for i, amp in enumerate(waveform):
            x = i * step + step * 0.5
            bar_h = max(2.0, amp * (h * 0.86))
            c.create_rectangle(
                x - bar_w / 2,
                mid_y - bar_h / 2,
                x + bar_w / 2,
                mid_y + bar_h / 2,
                fill=color,
                outline="",
            )

    def _draw_meters(self, left_db: float, right_db: float, peak_db: float) -> None:
        c = self.meter_canvas
        w = c.winfo_width()
        if w <= 20:
            return
        c.delete("all")

        bar_x0 = 26
        bar_x1 = w - 95
        bar_w = max(40, bar_x1 - bar_x0)

        for row_idx, (label, db_val, y_top) in enumerate(
            [("L", left_db, 4), ("R", right_db, 26)]
        ):
            c.create_text(
                10,
                y_top + 7,
                text=label,
                fill=TEXT_SECONDARY,
                font=("Consolas", 9, "bold"),
            )
            # Track background
            c.create_rectangle(
                bar_x0, y_top, bar_x1, y_top + 13, fill="#11141C", outline=BORDER
            )

            norm = max(0.0, min(1.0, (db_val + 60.0) / 60.0))
            fill_w = norm * bar_w
            if fill_w > 1:
                if db_val >= -3.0:
                    fill_col = ACCENT_RED
                elif db_val >= -12.0:
                    fill_col = ACCENT_AMBER
                else:
                    fill_col = ACCENT_GREEN
                c.create_rectangle(
                    bar_x0, y_top, bar_x0 + fill_w, y_top + 13, fill=fill_col, outline=""
                )

            c.create_text(
                w - 46,
                y_top + 7,
                text=f"{db_val:5.1f} dB",
                fill=TEXT_SECONDARY,
                font=("Consolas", 8),
            )

    def _on_close(self) -> None:
        if self._closing:
            return
        if self.engine.state != "IDLE":
            choice = messagebox.askyesnocancel(
                "녹음 중 종료",
                "현재 녹음이 진행 중입니다. 저장 후 종료할까요?\n"
                "(아니오: 저장하지 않고 종료 / 취소: 계속 녹음)",
            )
            if choice is None:
                return
            self._closing = True
            self.root.withdraw()
            if choice:
                self.engine.stop_recording()
            else:
                self.engine.cancel_recording()
        else:
            self._closing = True
            self.root.withdraw()

        import threading
        t = threading.Thread(target=self.engine.close, daemon=True)
        t.start()
        t.join(timeout=1.5)

        try:
            self.root.quit()
            self.root.destroy()
        except Exception:
            pass
