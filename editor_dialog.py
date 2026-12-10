"""
PureLoop Studio — Visual Segment Editor Dialog
Supports:
- Visual waveform display with click/drag range selection
- Preview playback (selected range or full track)
- Keep selected range (trim front/back)
- Cut selected range & splice remaining audio (with micro-crossfade)
- Append/join other WAV/FLAC files
- Undo stack & lossless Save (New file / Overwrite)
"""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from audio_engine import AudioEngine

BG_ROOT = "#0F1117"
BG_CARD = "#181B24"
BG_INPUT = "#252B3B"
BORDER = "#2D3446"

TEXT_PRIMARY = "#F3F4F6"
TEXT_SECONDARY = "#9CA3AF"
TEXT_MUTED = "#6B7280"

ACCENT_BLUE = "#38BDF8"
ACCENT_RED = "#EF4444"
ACCENT_GREEN = "#22C55E"
ACCENT_AMBER = "#F59E0B"

FONT_MAIN = ("Malgun Gothic", 10)
FONT_BOLD = ("Malgun Gothic", 10, "bold")
FONT_TITLE = ("Malgun Gothic", 11, "bold")
FONT_SMALL = ("Malgun Gothic", 9)
FONT_MONO = ("Consolas", 9)


def _fmt_sec(sec: float) -> str:
    sec = max(0.0, sec)
    m = int(sec // 60)
    s = sec - m * 60
    return f"{m:02d}:{s:04.1f}"


class SegmentEditorDialog:
    def __init__(
        self,
        parent: tk.Tk,
        engine: AudioEngine,
        filepath: Path,
        on_saved: Optional[Callable[[], None]] = None,
    ) -> None:
        self.parent = parent
        self.engine = engine
        self.filepath = filepath
        self.on_saved = on_saved

        self.data, self.sr, self.fmt, self.subtype = self.engine.load_audio(filepath)
        self._undo_stack: list[np.ndarray] = []
        self._drag_anchor_sec: Optional[float] = None

        self.dlg = tk.Toplevel(parent)
        self.dlg.title(f"구간 편집 — {filepath.name}")
        self.dlg.geometry("620x520")
        self.dlg.minsize(580, 480)
        self.dlg.configure(bg=BG_ROOT)
        self.dlg.transient(parent)
        self.dlg.grab_set()
        self.dlg.protocol("WM_DELETE_WINDOW", self._on_close)

        self.start_var = tk.DoubleVar(value=0.0)
        self.end_var = tk.DoubleVar(value=round(self.duration_sec, 2))

        self._build_ui()
        self._refresh_view()

    @property
    def duration_sec(self) -> float:
        if self.sr <= 0:
            return 0.0
        return len(self.data) / float(self.sr)

    # ------------------------------------------------------------------
    # UI Build
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        # Header
        hdr = tk.Frame(self.dlg, bg=BG_ROOT, padx=16, pady=12)
        hdr.pack(fill="x")

        tk.Label(
            hdr,
            text=f"✂ 구간 편집기 — {self.filepath.name}",
            font=FONT_TITLE,
            bg=BG_ROOT,
            fg=TEXT_PRIMARY,
        ).pack(side="left")

        self.total_lbl = tk.Label(
            hdr,
            text="",
            font=FONT_MONO,
            bg=BG_ROOT,
            fg=ACCENT_BLUE,
        )
        self.total_lbl.pack(side="right")

        # Waveform Card
        wave_card = tk.Frame(
            self.dlg,
            bg=BG_CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
            padx=12,
            pady=10,
        )
        wave_card.pack(fill="x", padx=16, pady=(0, 10))

        tk.Label(
            wave_card,
            text="파형 위를 마우스로 드래그하거나 아래 슬라이더로 구간(A ~ B)을 선택하세요.",
            font=("Malgun Gothic", 8),
            bg=BG_CARD,
            fg=TEXT_MUTED,
        ).pack(anchor="w", pady=(0, 6))

        self.wave_canvas = tk.Canvas(
            wave_card,
            height=120,
            bg="#11141C",
            highlightthickness=0,
            cursor="crosshair",
        )
        self.wave_canvas.pack(fill="x")
        self.wave_canvas.bind("<Configure>", lambda _e: self._draw_waveform())
        self.wave_canvas.bind("<Button-1>", self._on_wave_press)
        self.wave_canvas.bind("<B1-Motion>", self._on_wave_drag)

        # Range info & sliders
        range_card = tk.Frame(
            self.dlg,
            bg=BG_CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
            padx=12,
            pady=10,
        )
        range_card.pack(fill="x", padx=16, pady=(0, 10))

        self.range_lbl = tk.Label(
            range_card,
            text="",
            font=FONT_MONO,
            bg=BG_CARD,
            fg=ACCENT_AMBER,
        )
        self.range_lbl.pack(anchor="w", pady=(0, 6))

        s_row = tk.Frame(range_card, bg=BG_CARD)
        s_row.pack(fill="x")
        tk.Label(s_row, text="시작(A)", font=FONT_SMALL, bg=BG_CARD, fg=TEXT_SECONDARY, width=7).pack(
            side="left"
        )
        self.start_scale = tk.Scale(
            s_row,
            from_=0.0,
            to=max(0.1, round(self.duration_sec, 2)),
            resolution=0.1,
            orient="horizontal",
            variable=self.start_var,
            command=self._on_slider_changed,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            highlightthickness=0,
            troughcolor=BG_INPUT,
            showvalue=False,
        )
        self.start_scale.pack(side="left", fill="x", expand=True)

        e_row = tk.Frame(range_card, bg=BG_CARD)
        e_row.pack(fill="x", pady=(4, 0))
        tk.Label(e_row, text="끝(B)", font=FONT_SMALL, bg=BG_CARD, fg=TEXT_SECONDARY, width=7).pack(
            side="left"
        )
        self.end_scale = tk.Scale(
            e_row,
            from_=0.0,
            to=max(0.1, round(self.duration_sec, 2)),
            resolution=0.1,
            orient="horizontal",
            variable=self.end_var,
            command=self._on_slider_changed,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            highlightthickness=0,
            troughcolor=BG_INPUT,
            showvalue=False,
        )
        self.end_scale.pack(side="left", fill="x", expand=True)

        # Preview Bar
        prev_row = tk.Frame(self.dlg, bg=BG_ROOT, padx=16)
        prev_row.pack(fill="x", pady=(0, 10))

        tk.Button(
            prev_row,
            text="▶ 선택 구간 듣기",
            font=FONT_SMALL,
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            relief="flat",
            padx=12,
            pady=6,
            cursor="hand2",
            command=self._play_selection,
        ).pack(side="left", padx=(0, 6))

        tk.Button(
            prev_row,
            text="▶ 전체 듣기",
            font=FONT_SMALL,
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            relief="flat",
            padx=12,
            pady=6,
            cursor="hand2",
            command=self._play_full,
        ).pack(side="left", padx=(0, 6))

        tk.Button(
            prev_row,
            text="⏹ 정지",
            font=FONT_SMALL,
            bg=BG_INPUT,
            fg=TEXT_SECONDARY,
            relief="flat",
            padx=12,
            pady=6,
            cursor="hand2",
            command=self.engine.stop_playback,
        ).pack(side="left")

        self.undo_btn = tk.Button(
            prev_row,
            text="↩ 실행 취소",
            font=FONT_SMALL,
            bg=BG_INPUT,
            fg=TEXT_SECONDARY,
            relief="flat",
            padx=12,
            pady=6,
            cursor="hand2",
            command=self._undo,
        )
        self.undo_btn.pack(side="right")

        # Edit Actions Card
        edit_card = tk.Frame(
            self.dlg,
            bg=BG_CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
            padx=12,
            pady=10,
        )
        edit_card.pack(fill="x", padx=16, pady=(0, 12))

        tk.Label(
            edit_card,
            text="구간 편집 작업",
            font=FONT_BOLD,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
        ).pack(anchor="w", pady=(0, 8))

        act_row = tk.Frame(edit_card, bg=BG_CARD)
        act_row.pack(fill="x")

        tk.Button(
            act_row,
            text="✂ 선택 구간만 남기기",
            font=FONT_SMALL,
            bg=BG_INPUT,
            fg=ACCENT_BLUE,
            relief="flat",
            padx=12,
            pady=7,
            cursor="hand2",
            command=self._keep_selection,
        ).pack(side="left", padx=(0, 8))

        tk.Button(
            act_row,
            text="🗑 선택 구간 잘라내고 이어붙이기",
            font=FONT_SMALL,
            bg=BG_INPUT,
            fg=ACCENT_AMBER,
            relief="flat",
            padx=12,
            pady=7,
            cursor="hand2",
            command=self._cut_and_splice,
        ).pack(side="left", padx=(0, 8))

        tk.Button(
            act_row,
            text="➕ 다른 파일 이어붙이기",
            font=FONT_SMALL,
            bg=BG_INPUT,
            fg=ACCENT_GREEN,
            relief="flat",
            padx=12,
            pady=7,
            cursor="hand2",
            command=self._append_file,
        ).pack(side="left")

        # Save Footer
        save_row = tk.Frame(self.dlg, bg=BG_ROOT, padx=16)
        save_row.pack(fill="x", pady=(0, 14))

        tk.Button(
            save_row,
            text="원본 덮어쓰기",
            font=FONT_SMALL,
            bg=BG_INPUT,
            fg=TEXT_SECONDARY,
            activeforeground=ACCENT_RED,
            relief="flat",
            padx=14,
            pady=8,
            cursor="hand2",
            command=self._save_overwrite,
        ).pack(side="left")

        tk.Button(
            save_row,
            text="💾 새 파일로 저장",
            font=FONT_BOLD,
            bg=ACCENT_BLUE,
            fg="#0B1120",
            relief="flat",
            padx=20,
            pady=8,
            cursor="hand2",
            command=self._save_as_new,
        ).pack(side="right")

    # ------------------------------------------------------------------
    # Waveform & Selection
    # ------------------------------------------------------------------
    def _on_wave_press(self, event: tk.Event) -> None:
        w = max(1, self.wave_canvas.winfo_width())
        t = max(0.0, min(self.duration_sec, (event.x / float(w)) * self.duration_sec))
        self._drag_anchor_sec = t
        self.start_var.set(round(t, 2))
        self.end_var.set(round(min(self.duration_sec, t + 0.2), 2))
        self._update_labels()
        self._draw_waveform()

    def _on_wave_drag(self, event: tk.Event) -> None:
        if self._drag_anchor_sec is None:
            return
        w = max(1, self.wave_canvas.winfo_width())
        t = max(0.0, min(self.duration_sec, (event.x / float(w)) * self.duration_sec))
        a = min(self._drag_anchor_sec, t)
        b = max(self._drag_anchor_sec, t)
        if b - a < 0.1:
            b = min(self.duration_sec, a + 0.1)
        self.start_var.set(round(a, 2))
        self.end_var.set(round(b, 2))
        self._update_labels()
        self._draw_waveform()

    def _on_slider_changed(self, _val: str) -> None:
        s = self.start_var.get()
        e = self.end_var.get()
        if s > e - 0.1:
            e = min(self.duration_sec, s + 0.1)
            self.end_var.set(round(e, 2))
        self._update_labels()
        self._draw_waveform()

    def _refresh_view(self) -> None:
        dur = max(0.1, round(self.duration_sec, 2))
        self.start_scale.config(to=dur)
        self.end_scale.config(to=dur)
        self.start_var.set(0.0)
        self.end_var.set(dur)
        self._update_labels()
        self._draw_waveform()

    def _update_labels(self) -> None:
        dur = self.duration_sec
        s = max(0.0, min(dur, self.start_var.get()))
        e = max(s, min(dur, self.end_var.get()))
        self.total_lbl.config(text=f"총 길이: {_fmt_sec(dur)}")
        self.range_lbl.config(
            text=f"선택 구간: {_fmt_sec(s)} ~ {_fmt_sec(e)}  (선택 길이: {e - s:.1f}초)"
        )
        self.undo_btn.config(
            state="normal" if self._undo_stack else "disabled",
            fg=TEXT_PRIMARY if self._undo_stack else TEXT_MUTED,
        )

    def _draw_waveform(self) -> None:
        c = self.wave_canvas
        w = c.winfo_width()
        h = c.winfo_height()
        if w <= 10 or h <= 10:
            return
        c.delete("all")

        mid_y = h / 2.0
        c.create_line(0, mid_y, w, mid_y, fill="#1F2430", width=1)

        dur = self.duration_sec
        if len(self.data) == 0 or dur <= 0:
            return

        # Selection highlight band
        s = max(0.0, min(dur, self.start_var.get()))
        e = max(s, min(dur, self.end_var.get()))
        x_a = (s / dur) * w
        x_b = (e / dur) * w
        c.create_rectangle(x_a, 0, x_b, h, fill="#1E293B", outline="")

        # Downsample waveform into 160 bars
        n_bars = 160
        mono = np.mean(np.abs(self.data), axis=1)
        step = max(1, len(mono) // n_bars)
        peaks = [
            float(np.max(mono[i * step : (i + 1) * step]))
            for i in range(n_bars)
            if i * step < len(mono)
        ]
        max_peak = max(peaks) if peaks else 1.0
        if max_peak < 1e-6:
            max_peak = 1.0

        bar_step = w / float(len(peaks))
        bar_w = max(1.5, bar_step * 0.65)
        for i, pk in enumerate(peaks):
            cx = i * bar_step + bar_step * 0.5
            norm = pk / max_peak
            bh = max(2.0, norm * (h * 0.84))
            in_sel = x_a <= cx <= x_b
            col = ACCENT_BLUE if in_sel else "#475569"
            c.create_rectangle(
                cx - bar_w / 2,
                mid_y - bh / 2,
                cx + bar_w / 2,
                mid_y + bh / 2,
                fill=col,
                outline="",
            )

        # Markers A and B
        c.create_line(x_a, 0, x_a, h, fill=ACCENT_AMBER, width=2)
        c.create_line(x_b, 0, x_b, h, fill=ACCENT_AMBER, width=2)

    # ------------------------------------------------------------------
    # Playback & Edit Operations
    # ------------------------------------------------------------------
    def _play_selection(self) -> None:
        s_idx = int(self.start_var.get() * self.sr)
        e_idx = int(self.end_var.get() * self.sr)
        if e_idx <= s_idx + 10:
            return
        self.engine.play_array(self.data[s_idx:e_idx], self.sr)

    def _play_full(self) -> None:
        if len(self.data) > 0:
            self.engine.play_array(self.data, self.sr)

    def _push_undo(self) -> None:
        self._undo_stack.append(self.data.copy())
        if len(self._undo_stack) > 10:
            self._undo_stack.pop(0)

    def _undo(self) -> None:
        if not self._undo_stack:
            return
        self.engine.stop_playback()
        self.data = self._undo_stack.pop()
        self._refresh_view()

    def _keep_selection(self) -> None:
        s_idx = max(0, int(self.start_var.get() * self.sr))
        e_idx = min(len(self.data), int(self.end_var.get() * self.sr))
        if e_idx <= s_idx + int(self.sr * 0.1):
            messagebox.showwarning("구간 오류", "남길 구간이 너무 짧습니다.", parent=self.dlg)
            return
        self.engine.stop_playback()
        self._push_undo()
        self.data = self.data[s_idx:e_idx].copy()
        self._refresh_view()

    def _cut_and_splice(self) -> None:
        s_idx = max(0, int(self.start_var.get() * self.sr))
        e_idx = min(len(self.data), int(self.end_var.get() * self.sr))
        if e_idx <= s_idx + int(self.sr * 0.05):
            messagebox.showwarning("구간 오류", "잘라낼 구간을 먼저 선택하세요.", parent=self.dlg)
            return
        if s_idx == 0 and e_idx >= len(self.data):
            messagebox.showwarning("구간 오류", "전체 구간을 모두 삭제할 수는 없습니다.", parent=self.dlg)
            return
        self.engine.stop_playback()
        self._push_undo()
        self.data = self.engine.remove_segment(self.data, s_idx, e_idx)
        self._refresh_view()

    def _append_file(self) -> None:
        chosen = filedialog.askopenfilenames(
            parent=self.dlg,
            title="이어붙일 오디오 파일 선택",
            initialdir=str(self.filepath.parent),
            filetypes=[("무손실 오디오", "*.flac *.wav"), ("모든 파일", "*.*")],
        )
        if not chosen:
            return
        self.engine.stop_playback()
        self._push_undo()
        try:
            for path_str in chosen:
                self.data = self.engine.append_audio(self.data, self.sr, Path(path_str))
            self._refresh_view()
        except Exception as exc:
            self._undo()
            messagebox.showerror("이어붙이기 오류", str(exc), parent=self.dlg)

    # ------------------------------------------------------------------
    # Save & Close
    # ------------------------------------------------------------------
    def _save_as_new(self) -> None:
        default_name = f"{self.filepath.stem}_edited{self.filepath.suffix}"
        out_str = filedialog.asksaveasfilename(
            parent=self.dlg,
            title="편집된 파일 저장",
            initialdir=str(self.filepath.parent),
            initialfile=default_name,
            defaultextension=self.filepath.suffix,
            filetypes=[("오디오 파일", f"*{self.filepath.suffix}"), ("모든 파일", "*.*")],
        )
        if not out_str:
            return
        try:
            self.engine.stop_playback()
            out_path = self.engine.save_audio(
                Path(out_str), self.data, self.sr, self.fmt, self.subtype
            )
            if self.on_saved:
                self.on_saved()
            messagebox.showinfo("저장 완료", f"저장되었습니다:\n{out_path.name}", parent=self.dlg)
            self._on_close()
        except Exception as exc:
            messagebox.showerror("저장 오류", str(exc), parent=self.dlg)

    def _save_overwrite(self) -> None:
        if not messagebox.askyesno(
            "원본 덮어쓰기",
            f"'{self.filepath.name}' 원본 파일을 편집된 내용으로 덮어쓸까요?",
            parent=self.dlg,
        ):
            return
        try:
            self.engine.stop_playback()
            self.engine.save_audio(
                self.filepath, self.data, self.sr, self.fmt, self.subtype
            )
            if self.on_saved:
                self.on_saved()
            messagebox.showinfo("저장 완료", f"덮어쓰기 완료:\n{self.filepath.name}", parent=self.dlg)
            self._on_close()
        except Exception as exc:
            messagebox.showerror("저장 오류", str(exc), parent=self.dlg)

    def _on_close(self) -> None:
        self.engine.stop_playback()
        self.dlg.destroy()
