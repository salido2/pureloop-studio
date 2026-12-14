"""
PureLoop Studio — Lookahead Acoustic Track Change Detector
Combines:
1. True digital silence detection (< -58 dB for >= 0.45s / 2.0s)
2. Multi-second Lookahead Novelty Comparison (12s pre-dip vs 3.5s post-dip
   using 13-dim MFCC timbre + 12-dim Chroma harmony) to detect song changes
   inside continuous YouTube BGM compilations without mid-song false splits.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Optional

import numpy as np
from scipy.fft import dct


@dataclass
class DetectionEvent:
    kind: str           # "STOP_SILENCE" | "SPLIT_NEW_SONG"
    boundary_frame: int # Global frame index where the boundary occurred


class SmartTrackDetector:
    """
    Lookahead acoustic novelty tracker for automatic song splitting.
    Computes 13-dim MFCC + 12-dim Chroma per 0.25s analysis hop.
    """

    def __init__(
        self,
        samplerate: int = 48000,
        silence_threshold_db: float = -72.0,
        stop_silence_sec: float = 2.5,
        min_gap_sec: float = 1.20,
        min_track_sec: float = 90.0,
        lookahead_sec: float = 2.5,
        novelty_threshold: float = 0.24,
    ) -> None:
        self.sr = samplerate
        self.silence_threshold_db = silence_threshold_db
        self.stop_silence_sec = stop_silence_sec
        self.min_gap_sec = min_gap_sec
        self.min_track_sec = min_track_sec
        self.lookahead_blocks = max(6, int(round(lookahead_sec / 0.25)))
        self.novelty_threshold = novelty_threshold

        # Analysis hop: 0.25s
        self.hop_frames = max(1024, int(self.sr * 0.25))
        self._accum = np.empty((0, 2), dtype=np.float32)

        # Precompute Mel & Chroma frequency bin masks
        self._fft_size = 4096
        freqs = np.fft.rfftfreq(self._fft_size, d=1.0 / self.sr)
        self._mel_masks = self._build_mel_masks(freqs, n_bands=26)
        self._chroma_masks = self._build_chroma_masks(freqs)

        self.reset(0)

    def reset(self, start_frame: int = 0) -> None:
        self._track_start_frame = start_frame
        self._total_frames = start_frame
        self._has_audio = False

        self._silent_frames = 0
        self._gap_boundary_frame: Optional[int] = None
        self._in_true_gap = False

        # 20-second rolling history of (mfcc, chroma, rms_db)
        self._pre_history: deque[tuple[np.ndarray, np.ndarray, float]] = deque(maxlen=80)

        # Fade-out trough & recovery state
        self._in_fade_trough: bool = False
        self._trough_min_db: float = 0.0
        self._trough_frame: int = 0
        self._trough_recovery_streak: int = 0
        self._trough_ref_db: float = -20.0
        self._trough_pre_mfcc: Optional[np.ndarray] = None
        self._trough_pre_chroma: Optional[np.ndarray] = None

        # Lookahead candidate state after recovery
        self._cand_boundary_frame: Optional[int] = None
        self._cand_drop_db: float = 0.0
        self._cand_pre_mfcc: Optional[np.ndarray] = None
        self._cand_pre_chroma: Optional[np.ndarray] = None
        self._cand_post_feats: list[tuple[np.ndarray, np.ndarray]] = []
        self._cooldown_blocks = 0

    @staticmethod
    def _build_mel_masks(freqs: np.ndarray, n_bands: int = 26) -> np.ndarray:
        mel_min = 2595.0 * np.log10(1.0 + 40.0 / 700.0)
        mel_max = 2595.0 * np.log10(1.0 + min(16000.0, freqs[-1]) / 700.0)
        mels = np.linspace(mel_min, mel_max, n_bands + 2)
        hz = 700.0 * (10.0 ** (mels / 2595.0) - 1.0)

        masks = np.zeros((n_bands, len(freqs)), dtype=np.float32)
        for i in range(n_bands):
            lo, mid, hi = hz[i], hz[i + 1], hz[i + 2]
            up = (freqs >= lo) & (freqs <= mid)
            dn = (freqs > mid) & (freqs <= hi)
            if mid > lo:
                masks[i, up] = (freqs[up] - lo) / (mid - lo)
            if hi > mid:
                masks[i, dn] = (hi - freqs[dn]) / (hi - mid)
            s = masks[i].sum()
            if s > 0:
                masks[i] /= s
        return masks

    @staticmethod
    def _build_chroma_masks(freqs: np.ndarray) -> np.ndarray:
        masks = np.zeros((12, len(freqs)), dtype=np.float32)
        valid = (freqs >= 55.0) & (freqs <= 4200.0)
        midi = np.zeros_like(freqs)
        midi[valid] = 69.0 + 12.0 * np.log2(freqs[valid] / 440.0)
        pitch_class = np.round(midi).astype(int) % 12
        for c in range(12):
            idx = valid & (pitch_class == c)
            masks[c, idx] = 1.0
            s = masks[c].sum()
            if s > 0:
                masks[c] /= s
        return masks

    def _extract_features(self, mono: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        if len(mono) < self._fft_size:
            padded = np.zeros(self._fft_size, dtype=np.float32)
            padded[: len(mono)] = mono
            seg = padded
        else:
            seg = mono[-self._fft_size :]

        win = np.hanning(len(seg)).astype(np.float32)
        mag = np.abs(np.fft.rfft(seg * win))
        power = mag ** 2 + 1e-10

        log_mel = np.log(self._mel_masks @ power + 1e-8)
        mfcc = dct(log_mel, type=2, norm="ortho")[1:14]
        mfcc_norm = mfcc / (np.linalg.norm(mfcc) + 1e-8)

        chroma_e = np.sqrt(self._chroma_masks @ power)
        chroma_centered = chroma_e - np.mean(chroma_e)
        chroma_norm = chroma_centered / (np.linalg.norm(chroma_centered) + 1e-8)
        return mfcc_norm, chroma_norm

    @staticmethod
    def _cosine_distance(a: np.ndarray, b: np.ndarray) -> float:
        sim = float(np.dot(a, b) / ((np.linalg.norm(a) * np.linalg.norm(b)) + 1e-8))
        return max(0.0, min(2.0, 1.0 - sim))

    def process(self, stereo: np.ndarray) -> Optional[DetectionEvent]:
        if len(stereo) == 0:
            return None

        self._accum = np.vstack([self._accum, stereo])
        event: Optional[DetectionEvent] = None

        while len(self._accum) >= self.hop_frames:
            block = self._accum[: self.hop_frames]
            self._accum = self._accum[self.hop_frames :]
            block_end_frame = self._total_frames + len(block)

            mono = 0.5 * (block[:, 0] + block[:, 1])
            rms = float(np.sqrt(np.mean(mono ** 2)))
            rms_db = 20.0 * float(np.log10(max(rms, 1e-7)))
            is_silent = rms_db < self.silence_threshold_db

            track_elapsed_sec = (block_end_frame - self._track_start_frame) / float(self.sr)

            if is_silent:
                if self._has_audio:
                    if self._silent_frames == 0:
                        self._gap_boundary_frame = self._total_frames
                    self._silent_frames += len(block)

                    silent_sec = self._silent_frames / float(self.sr)
                    if silent_sec >= self.min_gap_sec:
                        self._in_true_gap = True

                    if silent_sec >= self.stop_silence_sec and event is None:
                        boundary = self._gap_boundary_frame or block_end_frame
                        event = DetectionEvent("STOP_SILENCE", boundary)
            else:
                self._has_audio = True
                mfcc, chroma = self._extract_features(mono)

                # 1. Resumed after true digital silence gap (>= 1.20s at < -72 dB)
                if self._in_true_gap:
                    boundary = self._gap_boundary_frame or self._total_frames
                    self._in_true_gap = False
                    self._silent_frames = 0
                    if track_elapsed_sec >= self.min_track_sec and event is None:
                        event = DetectionEvent("SPLIT_NEW_SONG", boundary)
                else:
                    self._silent_frames = 0
                    self._in_true_gap = False

                if self._cooldown_blocks > 0:
                    self._cooldown_blocks -= 1

                # 2. Fade-out trough -> volume recovery -> lookahead confirmation
                if self._cand_boundary_frame is not None:
                    self._cand_post_feats.append((mfcc, chroma))
                    if len(self._cand_post_feats) >= self.lookahead_blocks:
                        post_mfcc = np.mean([x[0] for x in self._cand_post_feats], axis=0)
                        post_chroma = np.mean([x[1] for x in self._cand_post_feats], axis=0)
                        d_mfcc = self._cosine_distance(self._cand_pre_mfcc, post_mfcc)
                        d_chroma = self._cosine_distance(self._cand_pre_chroma, post_chroma)
                        combined = 0.65 * d_mfcc + 0.35 * d_chroma

                        cand_elapsed = (self._cand_boundary_frame - self._track_start_frame) / float(self.sr)
                        # Split if elapsed >= min_track_sec AND (acoustic shift OR deep >=14 dB fade-out)
                        if (
                            cand_elapsed >= self.min_track_sec
                            and (combined >= self.novelty_threshold or self._cand_drop_db >= 14.0)
                            and event is None
                        ):
                            event = DetectionEvent("SPLIT_NEW_SONG", self._cand_boundary_frame)

                        self._cand_boundary_frame = None
                        self._cand_drop_db = 0.0
                        self._cand_pre_mfcc = None
                        self._cand_pre_chroma = None
                        self._cand_post_feats.clear()
                        self._cooldown_blocks = 24  # 6s cooldown
                elif self._in_fade_trough:
                    # Keep tracking down to the absolute quietest point of the fade-out
                    if rms_db <= self._trough_min_db:
                        self._trough_min_db = rms_db
                        self._trough_frame = block_end_frame
                        self._trough_recovery_streak = 0
                    # Require sustained recovery (+7.5 dB above trough for 0.5s) so reverb blips don't cut early
                    elif rms_db >= self._trough_min_db + 7.5:
                        self._trough_recovery_streak += 1
                        if self._trough_recovery_streak >= 2:
                            self._cand_boundary_frame = self._trough_frame
                            self._cand_drop_db = self._trough_ref_db - self._trough_min_db
                            self._cand_pre_mfcc = self._trough_pre_mfcc
                            self._cand_pre_chroma = self._trough_pre_chroma
                            self._cand_post_feats = [(mfcc, chroma)]
                            self._in_fade_trough = False
                            self._trough_recovery_streak = 0
                    else:
                        self._trough_recovery_streak = 0
                else:
                    # Detect start of fade-out: compare against 75th-percentile loudness of [-20s..-4s]
                    if (
                        len(self._pre_history) >= 32
                        and track_elapsed_sec >= self.min_track_sec
                        and self._cooldown_blocks == 0
                    ):
                        hist_list = list(self._pre_history)
                        ref_slice = hist_list[:-16] if len(hist_list) > 24 else hist_list
                        ref_db = float(np.percentile([x[2] for x in ref_slice], 75))
                        if (ref_db - rms_db) >= 11.0:
                            self._in_fade_trough = True
                            self._trough_min_db = rms_db
                            self._trough_frame = block_end_frame
                            self._trough_recovery_streak = 0
                            self._trough_ref_db = ref_db
                            self._trough_pre_mfcc = np.mean([x[0] for x in ref_slice], axis=0)
                            self._trough_pre_chroma = np.mean([x[1] for x in ref_slice], axis=0)

                self._pre_history.append((mfcc, chroma, rms_db))

            self._total_frames = block_end_frame
            if event is not None:
                return event

        return None
