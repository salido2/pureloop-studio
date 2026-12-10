"""
PureLoop Studio — WASAPI Loopback Lossless Audio Engine
Captures Windows system output directly via PyAudioWPatch (WASAPI Loopback)
and writes lossless WAV (24-bit PCM / 32-bit Float) or FLAC via soundfile.
"""

from __future__ import annotations

import os
import queue
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import pyaudiowpatch as pyaudio
import soundfile as sf

from media_monitor import MediaSessionMonitor
from track_detector import SmartTrackDetector


@dataclass
class AudioDevice:
    index: int
    name: str
    channels: int
    default_samplerate: int
    is_default: bool = False
    is_loopback: bool = True


@dataclass
class RecordingConfig:
    output_dir: Path
    file_format: str = "FLAC"      # "FLAC" (default) | "WAV"
    bit_depth: str = "FLOAT"       # "FLOAT" (32-bit Float) | "PCM_24"
    target_samplerate: int = 48000 # 48000 | 96000 (0 = native device rate)
    filename_prefix: str = "Track"
    silence_auto_pause: bool = False
    auto_save_on_silence: bool = True
    discard_on_abort: bool = True
    silence_threshold_db: float = -72.0
    silence_hold_sec: float = 2.5
    mic_enabled: bool = False      # Reserved for future mic mixing
    mic_device_index: Optional[int] = None


@dataclass
class MeterSnapshot:
    left_db: float = -60.0
    right_db: float = -60.0
    peak_db: float = -60.0
    waveform: tuple[float, ...] = ()
    is_silent: bool = True


def _linear_to_db(val: float, floor_db: float = -90.0) -> float:
    if val <= 1e-7:
        return floor_db
    db = 20.0 * float(np.log10(val))
    return max(floor_db, min(0.0, db))


class AudioEngine:
    """Manages WASAPI loopback monitoring, lossless recording, and playback."""

    def __init__(self) -> None:
        self._pa = pyaudio.PyAudio()
        self._stream: Optional[pyaudio.Stream] = None
        self._mic_stream: Optional[pyaudio.Stream] = None
        self._current_device: Optional[AudioDevice] = None

        self._state: str = "IDLE"  # "IDLE" | "RECORDING" | "PAUSED"
        self._auto_paused_by_silence: bool = False
        self._waiting_for_next_song: bool = False
        self._silence_started_at: Optional[float] = None
        self._has_captured_audio: bool = False
        self._on_auto_save_silence: Optional[Callable[[], None]] = None

        self._config = RecordingConfig(
            output_dir=Path(__file__).resolve().parent / "음악"
        )
        self._config.output_dir.mkdir(parents=True, exist_ok=True)

        # Recording writer state
        self._write_queue: queue.Queue[Optional[np.ndarray]] = queue.Queue()
        self._event_queue: queue.Queue[tuple[str, str, str]] = queue.Queue()
        self._writer_thread: Optional[threading.Thread] = None
        self._sf_file: Optional[sf.SoundFile] = None
        self._current_filepath: Optional[Path] = None
        self._recorded_frames: int = 0
        self._native_samplerate: int = 48000
        self._channels: int = 2
        self._detector: Optional[SmartTrackDetector] = None
        self._lock = threading.Lock()
        self._media_monitor = MediaSessionMonitor(
            on_track_changed=self._on_smtc_track_changed
        )
        self._media_monitor.start()

        # Live metering state
        self._meter = MeterSnapshot()
        self._last_audio_time: float = 0.0
        self._waveform_ring: list[float] = [0.0] * 64

        # Playback state
        self._play_thread: Optional[threading.Thread] = None
        self._play_stop_event = threading.Event()
        self._is_playing: bool = False
        self._playing_path: Optional[Path] = None

    # ------------------------------------------------------------------
    # Device enumeration
    # ------------------------------------------------------------------
    def get_loopback_devices(self) -> list[AudioDevice]:
        devices: list[AudioDevice] = []
        try:
            wasapi_info = self._pa.get_host_api_info_by_type(pyaudio.paWASAPI)
            default_out_idx = wasapi_info.get("defaultOutputDevice", -1)
            default_out_name = ""
            if default_out_idx >= 0:
                default_out_name = self._pa.get_device_info_by_index(default_out_idx).get("name", "")

            for dev in self._pa.get_loopback_device_info_generator():
                name = dev["name"]
                is_default = bool(default_out_name and default_out_name in name)
                devices.append(
                    AudioDevice(
                        index=int(dev["index"]),
                        name=name,
                        channels=max(1, int(dev["maxInputChannels"])),
                        default_samplerate=int(dev["defaultSampleRate"]),
                        is_default=is_default,
                        is_loopback=True,
                    )
                )
        except Exception:
            pass

        # Put default device first
        devices.sort(key=lambda d: (not d.is_default, d.name))
        return devices

    def get_input_devices(self) -> list[AudioDevice]:
        """Enumerates standard microphone devices (reserved for future mixing)."""
        devices: list[AudioDevice] = []
        try:
            wasapi_info = self._pa.get_host_api_info_by_type(pyaudio.paWASAPI)
            wasapi_idx = wasapi_info["index"]
            default_in_idx = wasapi_info.get("defaultInputDevice", -1)

            for i in range(self._pa.get_device_count()):
                dev = self._pa.get_device_info_by_index(i)
                if (
                    dev.get("hostApi") == wasapi_idx
                    and int(dev.get("maxInputChannels", 0)) > 0
                    and not dev.get("isLoopbackDevice", False)
                ):
                    devices.append(
                        AudioDevice(
                            index=int(dev["index"]),
                            name=dev["name"],
                            channels=int(dev["maxInputChannels"]),
                            default_samplerate=int(dev["defaultSampleRate"]),
                            is_default=(int(dev["index"]) == default_in_idx),
                            is_loopback=False,
                        )
                    )
        except Exception:
            pass
        return devices

    # ------------------------------------------------------------------
    # Config & properties
    # ------------------------------------------------------------------
    def set_auto_save_callback(self, callback: Optional[Callable[[], None]]) -> None:
        self._on_auto_save_silence = callback

    def next_sequence_filepath(self, ext: str) -> Path:
        prefix = (self._config.filename_prefix or "").strip()
        if not prefix:
            prefix = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            return self._config.output_dir / f"{prefix}.{ext}"

        # Sanitize filename characters for Windows
        invalid = '<>:"/\\|?*'
        safe_prefix = "".join("_" if ch in invalid else ch for ch in prefix).strip()
        if not safe_prefix:
            safe_prefix = "Track"

        seq = 1
        while True:
            candidate = self._config.output_dir / f"{safe_prefix}_{seq:03d}.{ext}"
            if not candidate.exists():
                return candidate
            seq += 1

    @property
    def state(self) -> str:
        return self._state

    @property
    def is_auto_paused(self) -> bool:
        return self._auto_paused_by_silence

    @property
    def is_waiting_next_song(self) -> bool:
        return self._waiting_for_next_song

    @property
    def current_media_title(self) -> str:
        return self._media_monitor.current_display

    def _on_smtc_track_changed(self, _title: str, _artist: str) -> None:
        if (
            self._state == "RECORDING"
            and not self._waiting_for_next_song
            and self._config.auto_save_on_silence
            and self._has_captured_audio
        ):
            self._write_queue.put("SMTC_SPLIT")

    @property
    def config(self) -> RecordingConfig:
        return self._config

    @property
    def recorded_seconds(self) -> float:
        if self._native_samplerate <= 0:
            return 0.0
        return self._recorded_frames / float(self._native_samplerate)

    @property
    def active_samplerate(self) -> int:
        return self._native_samplerate

    @property
    def is_playing(self) -> bool:
        return self._is_playing

    @property
    def playing_path(self) -> Optional[Path]:
        return self._playing_path

    def get_meter(self) -> MeterSnapshot:
        # Decay meter smoothly when WASAPI loopback yields no frames (complete silence)
        if time.monotonic() - self._last_audio_time > 0.12:
            self._waveform_ring = self._waveform_ring[1:] + [0.0]
            return MeterSnapshot(
                left_db=-60.0,
                right_db=-60.0,
                peak_db=-60.0,
                waveform=tuple(self._waveform_ring),
                is_silent=True,
            )
        return self._meter

    # ------------------------------------------------------------------
    # Stream monitoring
    # ------------------------------------------------------------------
    def start_monitoring(self, device: AudioDevice) -> None:
        self.stop_monitoring()
        self._current_device = device
        self._native_samplerate = device.default_samplerate
        self._channels = min(2, max(1, device.channels))

        def callback(in_data, frame_count, time_info, status):
            samples = np.frombuffer(in_data, dtype=np.float32)
            if self._channels >= 2:
                stereo = samples.reshape(-1, self._channels)[:, :2]
            else:
                mono = samples.reshape(-1, 1)
                stereo = np.repeat(mono, 2, axis=1)

            left_peak = float(np.max(np.abs(stereo[:, 0]))) if len(stereo) else 0.0
            right_peak = float(np.max(np.abs(stereo[:, 1]))) if len(stereo) else 0.0
            overall_peak = max(left_peak, right_peak)

            left_db = _linear_to_db(left_peak)
            right_db = _linear_to_db(right_peak)
            peak_db = _linear_to_db(overall_peak)

            rms = float(np.sqrt(np.mean(stereo ** 2))) if len(stereo) else 0.0
            rms_db = _linear_to_db(rms)
            is_silent = rms_db < self._config.silence_threshold_db

            self._waveform_ring = self._waveform_ring[1:] + [min(1.0, overall_peak)]
            self._meter = MeterSnapshot(
                left_db=left_db,
                right_db=right_db,
                peak_db=peak_db,
                waveform=tuple(self._waveform_ring),
                is_silent=is_silent,
            )
            self._last_audio_time = time.monotonic()

            if self._state == "RECORDING":
                now = time.monotonic()
                if self._waiting_for_next_song:
                    if not is_silent:
                        self._waiting_for_next_song = False
                        self._has_captured_audio = True
                        self._silence_started_at = None
                        self._write_queue.put(stereo.copy())
                else:
                    if is_silent:
                        if self._silence_started_at is None:
                            self._silence_started_at = now
                    else:
                        self._has_captured_audio = True
                        self._silence_started_at = None

                    should_write = True
                    if (
                        self._config.silence_auto_pause
                        and is_silent
                        and self._silence_started_at is not None
                        and (now - self._silence_started_at >= self._config.silence_hold_sec)
                    ):
                        self._auto_paused_by_silence = True
                        should_write = False
                    else:
                        self._auto_paused_by_silence = False

                    if should_write:
                        self._write_queue.put(stereo.copy())

            return (None, pyaudio.paContinue)

        self._stream = self._pa.open(
            format=pyaudio.paFloat32,
            channels=self._channels,
            rate=self._native_samplerate,
            input=True,
            input_device_index=device.index,
            frames_per_buffer=1024,
            stream_callback=callback,
        )
        self._stream.start_stream()

    def stop_monitoring(self) -> None:
        if self._stream is not None:
            try:
                if self._stream.is_active():
                    self._stream.stop_stream()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    # ------------------------------------------------------------------
    # Recording lifecycle
    # ------------------------------------------------------------------
    def pop_events(self) -> list[tuple[str, str, str]]:
        events: list[tuple[str, str, str]] = []
        while True:
            try:
                events.append(self._event_queue.get_nowait())
            except queue.Empty:
                break
        return events

    def _open_soundfile(self, filepath: Path) -> sf.SoundFile:
        ext = "flac" if self._config.file_format.upper() == "FLAC" else "wav"
        subtype = "PCM_24" if ext == "flac" else self._config.bit_depth
        return sf.SoundFile(
            str(filepath),
            mode="w",
            samplerate=self._native_samplerate,
            channels=2,
            subtype=subtype,
            format=ext.upper(),
        )

    def start_recording(self) -> Path:
        if self._stream is None and self._current_device is not None:
            self.start_monitoring(self._current_device)

        self._config.output_dir.mkdir(parents=True, exist_ok=True)
        ext = "flac" if self._config.file_format.upper() == "FLAC" else "wav"
        filepath = self.next_sequence_filepath(ext)

        with self._lock:
            self._recorded_frames = 0
            self._has_captured_audio = False
            self._auto_paused_by_silence = False
            self._waiting_for_next_song = False
            self._silence_started_at = None
            self._write_queue = queue.Queue()
            self.pop_events()
            self._detector = SmartTrackDetector(
                samplerate=self._native_samplerate,
                silence_threshold_db=self._config.silence_threshold_db,
                stop_silence_sec=self._config.silence_hold_sec,
            )
            self._current_filepath = filepath
            self._sf_file = self._open_soundfile(filepath)
            self._writer_thread = threading.Thread(
                target=self._writer_loop, daemon=True
            )
            self._writer_thread.start()
            self._state = "RECORDING"

        return filepath

    def should_auto_save_on_silence(self) -> bool:
        if (
            self._state != "RECORDING"
            or self._waiting_for_next_song
            or not self._config.auto_save_on_silence
            or not self._has_captured_audio
        ):
            return False
        now = time.monotonic()
        if now - self._last_audio_time >= self._config.silence_hold_sec:
            return True
        if (
            self._silence_started_at is not None
            and now - self._silence_started_at >= self._config.silence_hold_sec
        ):
            return True
        return False

    def finalize_track_and_wait(self) -> None:
        """Saves the finished song on silence and keeps recording active for the next song."""
        if self._state != "RECORDING" or self._waiting_for_next_song:
            return
        self._waiting_for_next_song = True
        self._has_captured_audio = False
        self._silence_started_at = None
        self._auto_paused_by_silence = False
        self._write_queue.put("FLUSH_AND_WAIT")

    def pause_recording(self) -> None:
        if self._state == "RECORDING":
            self._state = "PAUSED"

    def resume_recording(self) -> None:
        if self._state == "PAUSED":
            self._silence_started_at = None
            self._auto_paused_by_silence = False
            self._state = "RECORDING"

    def stop_recording(self) -> Optional[Path]:
        if self._state == "IDLE":
            return None

        self._state = "IDLE"
        self._auto_paused_by_silence = False
        self._waiting_for_next_song = False
        self._write_queue.put(None)

        if self._writer_thread is not None:
            self._writer_thread.join(timeout=3.0)
            self._writer_thread = None

        with self._lock:
            if self._sf_file is not None:
                self._sf_file.close()
                self._sf_file = None
            saved = self._current_filepath
            self._current_filepath = None

        return saved

    def cancel_recording(self) -> None:
        saved = self.stop_recording()
        if saved and saved.exists():
            try:
                saved.unlink()
            except Exception:
                pass

    def _writer_loop(self) -> None:
        delay_frames = int(self._native_samplerate * 5.0)
        pending_buf = np.empty((0, 2), dtype=np.float32)
        buf_start_frame = 0

        while True:
            chunk = self._write_queue.get()
            if chunk is None:
                if len(pending_buf) > 0 and self._sf_file is not None:
                    self._sf_file.write(pending_buf)
                    self._recorded_frames += len(pending_buf)
                break

            if isinstance(chunk, str) and chunk == "SMTC_SPLIT":
                with self._lock:
                    if self._sf_file is not None:
                        if len(pending_buf) > 0:
                            self._sf_file.write(pending_buf)
                        self._sf_file.close()
                        prev_name = self._current_filepath.name if self._current_filepath else ""
                        ext = "flac" if self._config.file_format.upper() == "FLAC" else "wav"
                        new_path = self.next_sequence_filepath(ext)
                        self._current_filepath = new_path
                        self._sf_file = self._open_soundfile(new_path)
                        pending_buf = np.empty((0, 2), dtype=np.float32)
                        buf_start_frame = 0
                        self._recorded_frames = 0
                        if self._detector is not None:
                            self._detector.reset(0)
                        self._event_queue.put(("SPLIT", prev_name, new_path.name))
                continue

            if isinstance(chunk, str) and chunk == "FLUSH_AND_WAIT":
                with self._lock:
                    if self._sf_file is not None:
                        # Trim trailing ~1.5s silence from the end of the finished track
                        trim_tail = int(self._native_samplerate * 1.5)
                        keep_len = max(0, len(pending_buf) - trim_tail)
                        if keep_len > 0:
                            self._sf_file.write(pending_buf[:keep_len])
                        self._sf_file.close()
                        self._sf_file = None
                        saved_name = self._current_filepath.name if self._current_filepath else ""
                        self._current_filepath = None
                        pending_buf = np.empty((0, 2), dtype=np.float32)
                        buf_start_frame = 0
                        self._recorded_frames = 0
                        if self._detector is not None:
                            self._detector.reset(0)
                        if saved_name:
                            self._event_queue.put(("SAVED_WAIT", saved_name, ""))
                continue

            # Open next file automatically if we were waiting for the next song
            if self._sf_file is None:
                with self._lock:
                    ext = "flac" if self._config.file_format.upper() == "FLAC" else "wav"
                    new_path = self.next_sequence_filepath(ext)
                    self._current_filepath = new_path
                    self._sf_file = self._open_soundfile(new_path)
                    pending_buf = np.empty((0, 2), dtype=np.float32)
                    buf_start_frame = 0
                    self._recorded_frames = 0
                    if self._detector is not None:
                        self._detector.reset(0)
                    self._event_queue.put(("NEXT_STARTED", "", new_path.name))

            pending_buf = np.vstack([pending_buf, chunk])

            if self._config.auto_save_on_silence and self._detector is not None:
                ev = self._detector.process(chunk)
                if ev is not None and ev.kind == "SPLIT_NEW_SONG":
                    split_idx = max(0, min(len(pending_buf), ev.boundary_frame - buf_start_frame))
                    with self._lock:
                        if self._sf_file is not None:
                            if split_idx > 0:
                                self._sf_file.write(pending_buf[:split_idx])
                            self._sf_file.close()
                            prev_name = self._current_filepath.name if self._current_filepath else ""
                            ext = "flac" if self._config.file_format.upper() == "FLAC" else "wav"
                            new_path = self.next_sequence_filepath(ext)
                            self._current_filepath = new_path
                            self._sf_file = self._open_soundfile(new_path)
                            pending_buf = pending_buf[split_idx:]
                            buf_start_frame += split_idx
                            self._recorded_frames = len(pending_buf)
                            self._detector.reset(buf_start_frame + len(pending_buf))
                            self._event_queue.put(("SPLIT", prev_name, new_path.name))

            # Flush older frames beyond the 2.5s lookback window
            if len(pending_buf) > delay_frames:
                flush_len = len(pending_buf) - delay_frames
                if self._sf_file is not None:
                    self._sf_file.write(pending_buf[:flush_len])
                    self._recorded_frames += flush_len
                pending_buf = pending_buf[flush_len:]
                buf_start_frame += flush_len

    # ------------------------------------------------------------------
    # Playback & Quick Trim
    # ------------------------------------------------------------------
    def play_file(
        self,
        filepath: Path,
        on_finish: Optional[Callable[[], None]] = None,
    ) -> None:
        self.stop_playback()
        self._play_stop_event.clear()
        self._is_playing = True
        self._playing_path = filepath

        def worker():
            out_stream = None
            try:
                data, sr = sf.read(str(filepath), dtype="float32", always_2d=True)
                channels = data.shape[1]
                out_stream = self._pa.open(
                    format=pyaudio.paFloat32,
                    channels=channels,
                    rate=sr,
                    output=True,
                )
                chunk_size = 2048
                idx = 0
                while idx < len(data) and not self._play_stop_event.is_set():
                    block = data[idx : idx + chunk_size]
                    out_stream.write(block.tobytes())
                    idx += chunk_size
            except Exception:
                pass
            finally:
                if out_stream is not None:
                    try:
                        out_stream.stop_stream()
                        out_stream.close()
                    except Exception:
                        pass
                self._is_playing = False
                self._playing_path = None
                if on_finish:
                    on_finish()

        self._play_thread = threading.Thread(target=worker, daemon=True)
        self._play_thread.start()

    def play_array(
        self,
        data: np.ndarray,
        samplerate: int,
        on_finish: Optional[Callable[[], None]] = None,
    ) -> None:
        self.stop_playback()
        self._play_stop_event.clear()
        self._is_playing = True
        self._playing_path = None

        def worker():
            out_stream = None
            try:
                audio = np.ascontiguousarray(data, dtype=np.float32)
                if audio.ndim == 1:
                    audio = audio[:, None]
                channels = audio.shape[1]
                out_stream = self._pa.open(
                    format=pyaudio.paFloat32,
                    channels=channels,
                    rate=int(samplerate),
                    output=True,
                )
                chunk_size = 2048
                idx = 0
                while idx < len(audio) and not self._play_stop_event.is_set():
                    block = audio[idx : idx + chunk_size]
                    out_stream.write(block.tobytes())
                    idx += chunk_size
            except Exception:
                pass
            finally:
                if out_stream is not None:
                    try:
                        out_stream.stop_stream()
                        out_stream.close()
                    except Exception:
                        pass
                self._is_playing = False
                self._playing_path = None
                if on_finish:
                    on_finish()

        self._play_thread = threading.Thread(target=worker, daemon=True)
        self._play_thread.start()

    def stop_playback(self) -> None:
        self._play_stop_event.set()
        if self._play_thread is not None:
            self._play_thread.join(timeout=1.5)
            self._play_thread = None
        self._is_playing = False
        self._playing_path = None

    @staticmethod
    def get_file_info(filepath: Path) -> tuple[float, int, str]:
        """Returns (duration_sec, size_bytes, format_label)."""
        size_bytes = filepath.stat().st_size if filepath.exists() else 0
        try:
            info = sf.info(str(filepath))
            return info.duration, size_bytes, f"{info.format} {info.subtype}"
        except Exception:
            return 0.0, size_bytes, filepath.suffix.upper().lstrip(".")

    @staticmethod
    def load_audio(filepath: Path) -> tuple[np.ndarray, int, str, str]:
        """Loads audio as float32 (N, C) along with (samplerate, format, subtype)."""
        info = sf.info(str(filepath))
        data, sr = sf.read(str(filepath), dtype="float32", always_2d=True)
        return data, int(sr), info.format, info.subtype

    @staticmethod
    def save_audio(
        filepath: Path,
        data: np.ndarray,
        samplerate: int,
        fmt: str,
        subtype: str,
    ) -> Path:
        sf.write(
            str(filepath),
            data,
            int(samplerate),
            subtype=subtype,
            format=fmt,
        )
        return filepath

    @staticmethod
    def remove_segment(
        data: np.ndarray,
        start_idx: int,
        end_idx: int,
        crossfade_samples: int = 240,
    ) -> np.ndarray:
        """Removes [start_idx:end_idx] and splices left + right with a micro-crossfade."""
        n = len(data)
        s = max(0, min(n, start_idx))
        e = max(s, min(n, end_idx))
        if s == 0:
            return data[e:].copy()
        if e == n:
            return data[:s].copy()

        left = data[:s]
        right = data[e:]
        cf = min(crossfade_samples, len(left) // 4, len(right) // 4)
        if cf > 4:
            fade_out = np.linspace(1.0, 0.0, cf, dtype=np.float32)[:, None]
            fade_in = np.linspace(0.0, 1.0, cf, dtype=np.float32)[:, None]
            mid = left[-cf:] * fade_out + right[:cf] * fade_in
            return np.vstack([left[:-cf], mid, right[cf:]])
        return np.vstack([left, right])

    @staticmethod
    def append_audio(
        base_data: np.ndarray,
        base_sr: int,
        extra_filepath: Path,
        crossfade_samples: int = 480,
    ) -> np.ndarray:
        """Loads another audio file, matches channels/sample rate, and appends it."""
        extra, extra_sr = sf.read(str(extra_filepath), dtype="float32", always_2d=True)
        target_ch = base_data.shape[1]
        if extra.shape[1] != target_ch:
            if extra.shape[1] == 1 and target_ch == 2:
                extra = np.repeat(extra, 2, axis=1)
            elif extra.shape[1] > target_ch:
                extra = extra[:, :target_ch]

        if extra_sr != base_sr:
            import soxr
            extra = soxr.resample(extra, extra_sr, base_sr)

        cf = min(crossfade_samples, len(base_data) // 4, len(extra) // 4)
        if cf > 4:
            fade_out = np.linspace(1.0, 0.0, cf, dtype=np.float32)[:, None]
            fade_in = np.linspace(0.0, 1.0, cf, dtype=np.float32)[:, None]
            mid = base_data[-cf:] * fade_out + extra[:cf] * fade_in
            return np.vstack([base_data[:-cf], mid, extra[cf:]])
        return np.vstack([base_data, extra])

    @staticmethod
    def trim_file(filepath: Path, start_sec: float, end_sec: float) -> Path:
        """Trims audio file to [start_sec, end_sec] and saves as *_trimmed.ext."""
        info = sf.info(str(filepath))
        data, sr = sf.read(str(filepath), dtype="float32", always_2d=True)
        start_idx = max(0, min(len(data), int(start_sec * sr)))
        end_idx = max(start_idx + 1, min(len(data), int(end_sec * sr)))
        trimmed = data[start_idx:end_idx]

        out_path = filepath.with_name(f"{filepath.stem}_trimmed{filepath.suffix}")
        sf.write(
            str(out_path),
            trimmed,
            sr,
            subtype=info.subtype,
            format=info.format,
        )
        return out_path

    def close(self) -> None:
        self._media_monitor.stop()
        self.stop_playback()
        if self._state != "IDLE":
            self.stop_recording()
        self.stop_monitoring()
        self._pa.terminate()
