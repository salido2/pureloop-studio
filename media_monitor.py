"""
PureLoop Studio — Windows SMTC (System Media Transport Controls) Monitor
Reads the currently playing media title/artist from Windows OS
(YouTube in Chrome/Edge, Spotify, Music Players, etc.) using a single
persistent hidden PowerShell WinRT process.
"""

from __future__ import annotations

import subprocess
import threading
import time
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
        $sess = $mgr.GetCurrentSession()
        if ($sess) {
            $props = Await ($sess.TryGetMediaPropertiesAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties])
            $info = $sess.GetPlaybackInfo()
            $status = ""
            if ($info) { $status = $info.PlaybackStatus.ToString() }
            $title = ($props.Title -replace "[\r\n]+", " ").Trim()
            $artist = ($props.Artist -replace "[\r\n]+", " ").Trim()
            $line = "$status`t$title`t$artist"
            if ($line -ne $lastOut) {
                Write-Output $line
                [Console]::Out.Flush()
                $lastOut = $line
            }
        } else {
            if ($lastOut -ne "NONE") {
                Write-Output "NONE`t`t"
                [Console]::Out.Flush()
                $lastOut = "NONE"
            }
        }
    } catch {
        # Ignore transient WinRT errors
    }
    Start-Sleep -Milliseconds 700
}
"""


class MediaSessionMonitor:
    """Monitors Windows SMTC for track/video title changes."""

    def __init__(
        self,
        on_track_changed: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self._on_track_changed = on_track_changed
        self._proc: Optional[subprocess.Popen[str]] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._current_title: str = ""
        self._current_artist: str = ""
        self._current_status: str = ""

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
            for raw_line in self._proc.stdout:
                if self._stop_event.is_set():
                    break
                line = raw_line.rstrip("\r\n")
                parts = line.split("\t")
                if len(parts) < 3:
                    continue
                status, title, artist = parts[0], parts[1].strip(), parts[2].strip()
                self._current_status = status
                self._current_title = title
                self._current_artist = artist
                key = f"{title}|{artist}" if title else ""

                if key and prev_key and key != prev_key:
                    if self._on_track_changed:
                        self._on_track_changed(title, artist)
                if key:
                    prev_key = key
        except Exception:
            pass
