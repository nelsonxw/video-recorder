"""
Scheduled screen/audio recorder to MP4.

Captures whatever is displayed on screen (e.g. a DVD being played) together
with a selected DirectShow audio source, and saves the result as an MP4.
Recording can be started/stopped manually or scheduled by start/stop times.

Requires FFmpeg to be installed and on PATH (or selected via the GUI).
On Windows, system audio loopback usually needs "Stereo Mix" enabled or a
virtual audio cable; otherwise choose a microphone / line-in device.
"""

import os
import re
import sys
import time
import threading
import subprocess
import shutil
from datetime import datetime, timedelta
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, filedialog


class ScheduledScreenRecorder:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Scheduled DVD/Screen Recorder")
        self.root.geometry("700x520")
        self.root.minsize(680, 480)

        # Shared state
        self.ffmpeg_path: str | None = None
        self.process: subprocess.Popen | None = None
        self.scheduler_thread: threading.Thread | None = None
        self.stop_event = threading.Event()
        self.lock = threading.Lock()

        self.build_ui()
        self.detect_ffmpeg()

    def build_ui(self):
        pad = {"padx": 8, "pady": 6}

        # FFmpeg path
        ttk.Label(self.root, text="FFmpeg executable:").grid(row=0, column=0, sticky="w", **pad)
        self.ffmpeg_var = tk.StringVar()
        ttk.Entry(self.root, textvariable=self.ffmpeg_var, width=55).grid(row=0, column=1, sticky="we", **pad)
        ttk.Button(self.root, text="Browse", command=self.browse_ffmpeg).grid(row=0, column=2, sticky="w", **pad)

        # Output file
        ttk.Label(self.root, text="Output MP4 file:").grid(row=1, column=0, sticky="w", **pad)
        self.output_var = tk.StringVar(value=str(Path.home() / "Videos" / f"recording_{datetime.now():%Y%m%d_%H%M%S}.mp4"))
        ttk.Entry(self.root, textvariable=self.output_var, width=55).grid(row=1, column=1, sticky="we", **pad)
        ttk.Button(self.root, text="Browse", command=self.browse_output).grid(row=1, column=2, sticky="w", **pad)

        # Start / stop times
        ttk.Label(self.root, text="Start time (YYYY-MM-DD HH:MM:SS):").grid(row=2, column=0, sticky="w", **pad)
        self.start_var = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        ttk.Entry(self.root, textvariable=self.start_var, width=30).grid(row=2, column=1, sticky="w", **pad)
        ttk.Button(self.root, text="Now", command=lambda: self.set_now(self.start_var)).grid(row=2, column=2, sticky="w", **pad)

        ttk.Label(self.root, text="Stop time (YYYY-MM-DD HH:MM:SS):").grid(row=3, column=0, sticky="w", **pad)
        self.stop_var = tk.StringVar(value=(datetime.now() + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S"))
        ttk.Entry(self.root, textvariable=self.stop_var, width=30).grid(row=3, column=1, sticky="w", **pad)
        ttk.Button(self.root, text="Now", command=lambda: self.set_now(self.stop_var)).grid(row=3, column=2, sticky="w", **pad)

        # Frame rate
        ttk.Label(self.root, text="Frame rate (fps):").grid(row=4, column=0, sticky="w", **pad)
        self.fps_var = tk.StringVar(value="30")
        ttk.Entry(self.root, textvariable=self.fps_var, width=10).grid(row=4, column=1, sticky="w", **pad)

        # Monitor selection
        ttk.Label(self.root, text="Monitor to record:").grid(row=5, column=0, sticky="w", **pad)
        self.monitor_var = tk.StringVar(value="desktop")
        self.monitor_combo = ttk.Combobox(self.root, textvariable=self.monitor_var, width=50, state="readonly")
        self.monitor_combo['values'] = ("desktop", "Laptop (Primary)", "External Monitor")
        self.monitor_combo.grid(row=5, column=1, sticky="we", **pad)
        ttk.Label(self.root, text="(desktop=all monitors, or select specific monitor)").grid(row=6, column=1, sticky="w", padx=8)

        # Audio device
        ttk.Label(self.root, text="Audio source:").grid(row=7, column=0, sticky="w", **pad)
        self.audio_var = tk.StringVar()
        self.audio_combo = ttk.Combobox(self.root, textvariable=self.audio_var, width=50, state="readonly")
        self.audio_combo.grid(row=7, column=1, sticky="we", **pad)
        ttk.Button(self.root, text="Refresh", command=self.refresh_audio_devices).grid(row=7, column=2, sticky="w", **pad)

        ttk.Label(self.root, text="(Select \"<no audio>\" to record video only)").grid(row=8, column=1, sticky="w", padx=8)

        # Action buttons
        btn_frame = ttk.Frame(self.root)
        btn_frame.grid(row=9, column=0, columnspan=3, pady=16)
        ttk.Button(btn_frame, text="Start Scheduled Recording", command=self.start_scheduled).pack(side="left", padx=6)
        ttk.Button(btn_frame, text="Record Now", command=self.record_now).pack(side="left", padx=6)
        ttk.Button(btn_frame, text="Stop Recording", command=self.stop_recording).pack(side="left", padx=6)

        # Status
        self.status_var = tk.StringVar(value="Ready")
        ttk.Label(self.root, textvariable=self.status_var, foreground="blue", wraplength=650).grid(row=10, column=0, columnspan=3, sticky="w", **pad)

        # Log
        ttk.Label(self.root, text="Log:").grid(row=11, column=0, sticky="nw", **pad)
        ttk.Button(self.root, text="Clear Log", command=self.clear_log).grid(row=11, column=2, sticky="e", **pad)
        self.log_box = tk.Text(self.root, height=10, state="disabled", wrap="word")
        self.log_box.grid(row=12, column=0, columnspan=3, sticky="nsew", **pad)

        self.root.columnconfigure(1, weight=1)
        self.root.rowconfigure(12, weight=1)

    def log(self, message: str):
        ts = datetime.now().strftime("%H:%M:%S")
        text = f"[{ts}] {message}\n"
        print(text, end="")
        # Keep all tkinter updates on the main thread.
        self.root.after(0, lambda: self._append_log(text))

    def _append_log(self, text: str):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text)
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def clear_log(self):
        self.log_box.configure(state="normal")
        self.log_box.delete(1.0, tk.END)
        self.log_box.configure(state="disabled")
        self.log("Log cleared.")

    def set_status(self, text: str):
        # Update the status label from the main UI thread.
        self.root.after(0, lambda: self.status_var.set(text))

    def set_now(self, var: tk.StringVar):
        var.set(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    def detect_ffmpeg(self):
        found = shutil.which("ffmpeg")
        if not found:
            # Look for a bundled/portable copy next to the script.
            local = Path(__file__).resolve().parent / "ffmpeg" / "bin" / "ffmpeg.exe"
            if local.exists():
                found = str(local)
        if found:
            self.ffmpeg_path = found
            self.ffmpeg_var.set(found)
            self.set_status(f"FFmpeg found: {found}")
            self.refresh_audio_devices()
        else:
            self.set_status("FFmpeg not found on PATH. Please browse to ffmpeg.exe.")

    def browse_ffmpeg(self):
        path = filedialog.askopenfilename(
            title="Select FFmpeg executable",
            filetypes=[("Executables", "ffmpeg.exe;*.exe"), ("All files", "*.*")]
        )
        if path:
            self.ffmpeg_path = path
            self.ffmpeg_var.set(path)
            self.set_status(f"FFmpeg selected: {path}")
            self.refresh_audio_devices()

    def browse_output(self):
        path = filedialog.asksaveasfilename(
            title="Select output MP4 file",
            defaultextension=".mp4",
            filetypes=[("MP4 files", "*.mp4"), ("All files", "*.*")],
            initialfile=Path(self.output_var.get()).name
        )
        if path:
            self.output_var.set(path)

    def refresh_audio_devices(self):
        if not self.ffmpeg_path or not Path(self.ffmpeg_path).exists():
            self.set_status("FFmpeg path missing; cannot list audio devices.")
            return

        self.set_status("Refreshing DirectShow audio devices...")
        threading.Thread(target=self._list_audio_devices, daemon=True).start()

    def _list_audio_devices(self):
        try:
            result = subprocess.run(
                [self.ffmpeg_path, "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=20,
            )
            output = result.stdout or ""
            devices = self._parse_audio_devices(output)
        except Exception as e:
            self.root.after(0, lambda: self._update_audio_list([], f"Failed to list devices: {e}"))
            return

        self.root.after(0, lambda: self._update_audio_list(devices, f"Found {len(devices)} audio device(s)"))

    def _parse_audio_devices(self, output: str) -> list[str]:
        """Parse FFmpeg dshow output for audio device friendly names."""
        devices = []
        for line in output.splitlines():
            # Look for lines with (audio) suffix
            if "(audio)" in line:
                # Extract the device name in quotes
                match = re.search(r'"([^"]+)"', line)
                if match:
                    devices.append(match.group(1))
        return devices

    def _update_audio_list(self, devices: list[str], status: str):
        items = ["<no audio>"] + devices
        self.audio_combo.configure(values=items)
        if self.audio_var.get() not in items:
            self.audio_var.set(items[0])
        self.set_status(status)

    def _parse_time(self, value: str) -> datetime:
        return datetime.strptime(value.strip(), "%Y-%m-%d %H:%M:%S")

    def _validate_inputs(self) -> tuple[datetime, datetime, dict] | None:
        if not self.ffmpeg_path or not Path(self.ffmpeg_path).exists():
            messagebox.showerror("FFmpeg missing", "Please select a valid ffmpeg.exe.")
            return None

        output = self.output_var.get().strip()
        if not output:
            messagebox.showerror("Output missing", "Please choose an output file.")
            return None

        try:
            fps = float(self.fps_var.get())
            if fps <= 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid FPS", "Frame rate must be a positive number.")
            return None

        try:
            start = self._parse_time(self.start_var.get())
            stop = self._parse_time(self.stop_var.get())
        except ValueError:
            messagebox.showerror("Invalid time", "Use format YYYY-MM-DD HH:MM:SS")
            return None

        if stop <= start:
            messagebox.showerror("Invalid range", "Stop time must be after start time.")
            return None

        return start, stop, {
            "ffmpeg_path": self.ffmpeg_path,
            "output": output,
            "fps": self.fps_var.get(),
            "audio": self.audio_var.get(),
            "monitor": self.monitor_var.get(),
        }

    def _build_command(self, config: dict) -> list[str]:
        fps = config["fps"]
        audio = config["audio"]
        monitor = config["monitor"]

        cmd = [config["ffmpeg_path"], "-y", "-nostats", "-f", "gdigrab", "-framerate", fps]

        # Handle monitor selection
        if monitor == "desktop":
            cmd += ["-i", "desktop"]
        elif "Laptop (Primary)" in monitor:
            cmd += ["-offset_x", "0", "-offset_y", "0", "-video_size", "1920x1080", "-i", "desktop"]
        elif "External Monitor" in monitor:
            # Capture external monitor using offset parameters
            cmd += ["-offset_x", "-3840", "-offset_y", "-503", "-i", "desktop"]
        else:
            cmd += ["-i", "desktop"]

        if audio and audio != "<no audio>":
            cmd += ["-f", "dshow", "-i", f"audio={audio}"]

        if audio and audio != "<no audio>":
            cmd += ["-c:v", "libx264", "-preset", "fast", "-crf", "23",
                    "-c:a", "aac", "-b:a", "192k", "-pix_fmt", "yuv420p"]
        else:
            cmd += ["-c:v", "libx264", "-preset", "fast", "-crf", "23",
                    "-pix_fmt", "yuv420p", "-an"]

        cmd += [config["output"]]
        return cmd

    def start_scheduled(self):
        result = self._validate_inputs()
        if not result:
            return
        start, stop, config = result

        self.stop_event.clear()
        self.scheduler_thread = threading.Thread(
            target=self._scheduled_worker, args=(start, stop, config), daemon=True
        )
        self.scheduler_thread.start()
        self.set_status(f"Scheduled: start at {start}, stop at {stop}")
        self.log(f"Scheduler started: {start} -> {stop}")

    def record_now(self):
        result = self._validate_inputs()
        if not result:
            return
        _, stop, config = result

        # Start immediately, use the requested stop time
        self.stop_event.clear()
        self.scheduler_thread = threading.Thread(
            target=self._scheduled_worker, args=(datetime.now(), stop, config), daemon=True
        )
        self.scheduler_thread.start()
        self.set_status(f"Recording now, scheduled to stop at {stop}")

    def _scheduled_worker(self, start: datetime, stop: datetime, config: dict):
        now = datetime.now()

        if start > now:
            wait_seconds = (start - now).total_seconds()
            self.log(f"Waiting {wait_seconds:.1f}s until scheduled start...")
            self.set_status(f"Waiting until {start}")
            if self.stop_event.wait(wait_seconds):
                self.log("Scheduler cancelled while waiting.")
                self.set_status("Cancelled")
                return

        # If stop time is already in the past, nothing to do
        if stop <= datetime.now():
            self.log("Stop time has already passed.")
            self.set_status("Stop time in the past")
            return

        self.start_recording(config)

        remaining = (stop - datetime.now()).total_seconds()
        if remaining > 0:
            self.log(f"Recording for {remaining:.1f}s...")
            self.set_status("Recording...")
            if self.stop_event.wait(remaining):
                # User or another path already stopped the recording
                return
        # Either timeout reached the stop time or stop time is now
        self.stop_recording()

    def start_recording(self, config: dict):
        output = config["output"]
        Path(output).parent.mkdir(parents=True, exist_ok=True)

        cmd = self._build_command(config)
        self.log(f"Running: {' '.join(cmd)}")

        with self.lock:
            if self.process and self.process.poll() is None:
                self.log("Already recording.")
                return

            try:
                # Use creationflags so we can target the process group on stop
                self.process = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
                )
            except Exception as e:
                self.root.after(0, lambda err=str(e): messagebox.showerror("Failed to start recording", err))
                self.set_status(f"Error: {e}")
                return

        # Start a small thread to tail FFmpeg output for logging
        threading.Thread(target=self._tail_ffmpeg, daemon=True).start()
        self.set_status(f"Recording to {output}")

    def _tail_ffmpeg(self):
        try:
            if self.process and self.process.stdout:
                for line in self.process.stdout:
                    line = line.strip()
                    if line:
                        self.log(f"[ffmpeg] {line}")
        except Exception:
            pass

    def stop_recording(self):
        with self.lock:
            proc = self.process
        if not proc:
            self.set_status("No active recording.")
            return

        self.set_status("Stopping recording...")
        try:
            # Graceful shutdown: send 'q' to stdin
            if proc.stdin:
                proc.stdin.write("q\n")
                proc.stdin.flush()
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.log("FFmpeg did not exit gracefully, forcing termination...")
                proc.terminate()
                proc.wait(timeout=10)
        except Exception as e:
            self.log(f"Error stopping FFmpeg: {e}")
        finally:
            with self.lock:
                self.process = None
            self.stop_event.set()
            self.set_status("Stopped. Output saved.")
            self.log("Recording stopped.")

    def on_close(self):
        if self.process:
            self.stop_recording()
        self.stop_event.set()
        self.root.destroy()


def main():
    root = tk.Tk()
    app = ScheduledScreenRecorder(root)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()


if __name__ == "__main__":
    main()
