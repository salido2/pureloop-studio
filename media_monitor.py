"""
PureLoop Studio — Windows SMTC (System Media Transport Controls) Monitor
Monitors Microsoft Edge (Suno / Web) media session via WinRT:
- Title / Artist
- PlaybackStatus (Playing / Paused / Stopped)
- Timeline Position & EndTime (detects new songs even when Title is identical!)
"""

from __future__ import annotations

import subprocess
import threading
from typing import Callable, Optional


_PS_LOOP_SCRIPT = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
Function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}
[Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType=WindowsRuntime] | Out-Null
$mgr = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
$lastOut = ""
while ($true) {
    try {
        $sessions = $mgr.GetSessions()
        $sess = $null
        foreach ($s in $sessions) {
            if ($s.SourceAppUserModelId -match "MSEdge|Edge") {
                $sess = $s
                break
            }
        }
        if (-not $sess) {
            $sess = $mgr.GetCurrentSession()
        }
        if ($sess) {
            $props = Await ($sess.TryGetMediaPropertiesAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties])
            $info = $sess.GetPlaybackInfo()
            $tl = $sess.GetTimelineProperties()
            $status = ""
            if ($info) { $status = $info.PlaybackStatus.ToString() }
            $pos = "0"
            $end = "0"
            if ($tl) {
                $pos = [math]::Round($tl.Position.TotalSeconds, 2).ToString([System.Globalization.CultureInfo]::InvariantCulture)
                $end = [math]::Round($tl.EndTime.TotalSeconds, 2).ToString([System.Globalization.CultureInfo]::InvariantCulture)
            }
            $title = ($props.Title -replace "[\r\n]+", " ").Trim()
            $title = ($title -replace "\s*[\|\-]\s*Suno(\s*\(v\d+.*\))?$", "").Trim()
            $artist = ($props.Artist -replace "[\r\n]+", " ").Trim()
            $line = "$status`t$title`t$artist`t$pos`t$end"
            if ($line -ne $lastOut) {
                Write-Output $line
                [Console]::Out.Flush()
                $lastOut = $line
            }
        } else {
            if ($lastOut -ne "NONE") {
                Write-Output "NONE`t`t`t0`t0"
                [Console]::Out.Flush()
                $lastOut = "NONE"
            }
        }
    } catch {
        # Ignore transient WinRT errors
    }
    Start-Sleep -Milliseconds 400
}
"""


class MediaSessionMonitor:
    """Monitors Windows SMTC for Edge track changes, restarts, and stops."""

    def __init__(
        self,
        on_track_changed: Optional[Callable[[str, str], None]] = None,
        on_track_stopped: Optional[Callable[[], None]] = None,
    ) -> None:
        self._on_track_changed = on_track_changed
        self._on_track_stopped = on_track_stopped
        self._proc: Optional[subprocess.Popen[str]] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._current_title: str = ""
        self._last_valid_title: str = ""
        self._current_artist: str = ""
        self._current_status: str = ""
        self._current_pos: float = 0.0
        self._current_end: float = 0.0

    @property
    def current_title(self) -> str:
        return self._current_title or self._last_valid_title

    @property
    def current_display(self) -> str:
        if not self._current_title:
            return ""
        if self._current_artist:
            return f"{self._current_title} — {self._current_artist}"
        return self._current_title

    @property
    def current_track_key(self) -> str:
        if not self._current_title:
            return ""
        return f"{self._current_title}|{self._current_artist}"

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.kill()
            except Exception:
                pass
            self._proc = None

    def _run(self) -> None:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self._proc = subprocess.Popen(
                [
                    "powershell",
                    "-NoLogo",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    _PS_LOOP_SCRIPT,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creationflags,
            )
            assert self._proc.stdout is not None
            prev_key = ""
            prev_status = ""
            prev_pos = 0.0
            prev_end = 0.0

            for raw_line in self._proc.stdout:
                if self._stop_event.is_set():
                    break
                line = raw_line.rstrip("\r\n")
                parts = line.split("\t")
                if len(parts) < 5:
                    continue

                status = parts[0].strip()
                title = parts[1].strip()
                artist = parts[2].strip()
                try:
                    pos = float(parts[3])
                except ValueError:
                    pos = 0.0
                try:
                    end = float(parts[4])
                except ValueError:
                    end = 0.0

                self._current_status = status
                self._current_title = title
                if title:
                    self._last_valid_title = title
                self._current_artist = artist
                self._current_pos = pos
                self._current_end = end

                key = f"{title}|{artist}" if title else ""

                # 1. Detect new song (title changed OR duration changed OR position jumped back to 0)
                title_changed = bool(key and prev_key and key != prev_key)
                duration_changed = bool(
                    key and prev_key and prev_end > 5.0 and end > 5.0 and abs(end - prev_end) > 1.5
                )
                pos_restarted = bool(
                    key and prev_key and prev_pos > 15.0 and 0.0 <= pos < 5.0 and status == "Playing"
                )

                if title_changed or duration_changed or pos_restarted:
                    if self._on_track_changed:
                        self._on_track_changed(title, artist)
                elif prev_status == "Playing" and status in ("Paused", "Stopped", "Closed", "NONE"):
                    if self._on_track_stopped:
                        self._on_track_stopped()

                if key:
                    prev_key = key
                prev_status = status
                prev_pos = pos
                prev_end = end
        except Exception:
            pass
