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

        # DVD content timing
        ttk.Label(self.root, text="DVD content start time (MM:SS):").grid(row=2, column=0, sticky="w", **pad)
        self.content_start_var = tk.StringVar(value="00:00")
        ttk.Entry(self.root, textvariable=self.content_start_var, width=15).grid(row=2, column=1, sticky="w", **pad)

        ttk.Label(self.root, text="DVD content end time (MM:SS):").grid(row=3, column=0, sticky="w", **pad)
        self.content_end_var = tk.StringVar(value="05:00")
        ttk.Entry(self.root, textvariable=self.content_end_var, width=15).grid(row=3, column=1, sticky="w", **pad)
        
        ttk.Label(self.root, text="(recording duration will be calculated automatically)").grid(row=4, column=1, sticky="w", padx=8)

        # Frame rate
        ttk.Label(self.root, text="Frame rate (fps):").grid(row=5, column=0, sticky="w", **pad)
        self.fps_var = tk.StringVar(value="30")
        ttk.Entry(self.root, textvariable=self.fps_var, width=10).grid(row=5, column=1, sticky="w", **pad)

        # Monitor selection
        ttk.Label(self.root, text="Monitor to record:").grid(row=6, column=0, sticky="w", **pad)
        self.monitor_var = tk.StringVar(value="desktop")
        self.monitor_combo = ttk.Combobox(self.root, textvariable=self.monitor_var, width=50, state="readonly")
        self.monitor_combo['values'] = ("desktop", "Laptop (Primary)", "External Monitor")
        self.monitor_combo.grid(row=6, column=1, sticky="we", **pad)
        ttk.Label(self.root, text="(desktop=all monitors, or select specific monitor)").grid(row=7, column=1, sticky="w", padx=8)

        # Audio device
        ttk.Label(self.root, text="Audio source:").grid(row=8, column=0, sticky="w", **pad)
        self.audio_var = tk.StringVar()
        self.audio_combo = ttk.Combobox(self.root, textvariable=self.audio_var, width=50, state="readonly")
        self.audio_combo.grid(row=8, column=1, sticky="we", **pad)
        ttk.Button(self.root, text="Refresh", command=self.refresh_audio_devices).grid(row=8, column=2, sticky="w", **pad)

        ttk.Label(self.root, text="(Select \"<no audio>\" to record video only)").grid(row=9, column=1, sticky="w", padx=8)

        # Action buttons
        btn_frame = ttk.Frame(self.root)
        btn_frame.grid(row=10, column=0, columnspan=3, pady=16)
        ttk.Button(btn_frame, text="Start Recording", command=self.record_now).pack(side="left", padx=6)
        ttk.Button(btn_frame, text="Stop Recording", command=self.stop_recording).pack(side="left", padx=6)

        # Status
        self.status_var = tk.StringVar(value="Ready")
        ttk.Label(self.root, textvariable=self.status_var, foreground="blue", wraplength=650).grid(row=11, column=0, columnspan=3, sticky="w", **pad)

        # Log
        ttk.Label(self.root, text="Log:").grid(row=12, column=0, sticky="nw", **pad)
        ttk.Button(self.root, text="Clear Log", command=self.clear_log).grid(row=12, column=2, sticky="e", **pad)
        self.log_box = tk.Text(self.root, height=10, state="disabled", wrap="word")
        self.log_box.grid(row=13, column=0, columnspan=3, sticky="nsew", **pad)

        self.root.columnconfigure(1, weight=1)
        self.root.rowconfigure(13, weight=1)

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

    def _parse_timestamp(self, value: str) -> int:
        """Parse MM:SS timestamp and return total seconds."""
        parts = value.strip().split(":")
        if len(parts) != 2:
            raise ValueError("Invalid format")
        minutes = int(parts[0])
        seconds = int(parts[1])
        if minutes < 0 or seconds < 0 or seconds >= 60:
            raise ValueError("Invalid values")
        return minutes * 60 + seconds

    def _validate_inputs(self) -> dict | None:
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
            start_seconds = self._parse_timestamp(self.content_start_var.get())
            end_seconds = self._parse_timestamp(self.content_end_var.get())
            if end_seconds <= start_seconds:
                raise ValueError("End time must be after start time")
            duration_seconds = end_seconds - start_seconds
        except ValueError as e:
            messagebox.showerror("Invalid timestamp", f"Use MM:SS format (e.g., 05:30). {str(e)}")
            return None

        return {
            "ffmpeg_path": self.ffmpeg_path,
            "output": output,
            "fps": self.fps_var.get(),
            "audio": self.audio_var.get(),
            "monitor": self.monitor_var.get(),
            "duration_seconds": duration_seconds,
            "content_start": self.content_start_var.get(),
            "content_end": self.content_end_var.get(),
        }

    def _build_command(self, config: dict) -> list[str]:
        fps = config["fps"]
        audio = config["audio"]
        monitor = config["monitor"]

        cmd = [config["ffmpeg_path"], "-y", "-nostats", "-rtbufsize", "100M", "-f", "gdigrab", "-framerate", fps]

        # Handle monitor selection
        crop_filter = None
        if monitor == "desktop":
            cmd += ["-i", "desktop"]
        elif "Laptop (Primary)" in monitor:
            cmd += ["-offset_x", "0", "-offset_y", "0", "-video_size", "1920x1080", "-i", "desktop"]
        elif "External Monitor" in monitor:
            # Capture external monitor: detect monitor layout dynamically using WMI
            try:
                import subprocess
                import json
                
                # Use WMI to query monitor information (more reliable than GetSystemMetrics)
                wmi_query = """
                Get-WmiObject -Namespace "root\\wmi" -Class WmiMonitorBasicDisplayParams | 
                ForEach-Object {
                    @{
                        Name = $_.InstanceName
                        Active = $_.Active
                    }
                } | ConvertTo-Json
                """
                
                # Also query display configuration using WMI
                display_query = """
                $monitors = @()
                Get-WmiObject -Class Win32_DesktopMonitor | ForEach-Object {
                    $monitors += @{
                        Name = $_.Name
                        ScreenWidth = $_.ScreenWidth
                        ScreenHeight = $_.ScreenHeight
                    }
                }
                
                # Get monitor positions from registry
                $regPath = "HKLM:\\SYSTEM\\CurrentControlSet\\Enum\\DISPLAY"
                $positions = @{}
                Get-ChildItem $regPath -Recurse | Where-Object { $_.PSChildName -match "^0_' } | ForEach-Object {
                    $name = $_.PSChildName
                    $positions[$name] = @{
                        Name = $name
                    }
                }
                
                # Get virtual desktop info
                $virtualDesktop = @{
                    Width = [System.Windows.Forms.SystemInformation]::VirtualScreen.Width
                    Height = [System.Windows.Forms.SystemInformation]::VirtualScreen.Height
                    Left = [System.Windows.Forms.SystemInformation]::VirtualScreen.Left
                    Top = [System.Windows.Forms.SystemInformation]::VirtualScreen.Top
                }
                
                # Get primary monitor
                $primaryMonitor = @{
                    Width = [System.Windows.Forms.SystemInformation]::PrimaryMonitorSize.Width
                    Height = [System.Windows.Forms.SystemInformation]::PrimaryMonitorSize.Height
                }
                
                @{
                    VirtualDesktop = $virtualDesktop
                    PrimaryMonitor = $primaryMonitor
                    Monitors = $monitors
                } | ConvertTo-Json
                """
                
                ps_result = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", display_query],
                    capture_output=True,
                    text=True,
                    timeout=10
                )
                
                if ps_result.returncode == 0 and ps_result.stdout.strip():
                    try:
                        data = json.loads(ps_result.stdout)
                        virt_width = data['VirtualDesktop']['Width']
                        virt_height = data['VirtualDesktop']['Height']
                        virt_left = data['VirtualDesktop']['Left']
                        virt_top = data['VirtualDesktop']['Top']
                        primary_width = data['PrimaryMonitor']['Width']
                        primary_height = data['PrimaryMonitor']['Height']
                        
                        self.log(f"WMI Virtual desktop: pos=({virt_left},{virt_top}) size={virt_width}x{virt_height}")
                        self.log(f"WMI Primary monitor: {primary_width}x{primary_height}")
                        
                        # Calculate external monitor dimensions
                        if virt_width > primary_width:
                            external_width = virt_width - primary_width
                            external_height = virt_height
                            
                            # Determine position (left or right)
                            if virt_left < 0:
                                # External on left
                                external_left = 0
                                external_top = 0
                                self.log(f"Detected: External on LEFT")
                            else:
                                # External on right
                                external_left = primary_width
                                external_top = 0
                                self.log(f"Detected: External on RIGHT")
                        else:
                            # Fallback
                            external_left = 0
                            external_top = 0
                            external_width = virt_width
                            external_height = virt_height
                            self.log(f"Could not determine layout, using full virtual desktop")
                        
                        self.log(f"Capturing external monitor: pos=({external_left},{external_top}) size={external_width}x{external_height}")
                        
                        cmd += ["-i", "desktop"]
                        crop_filter = f"crop={external_width}:{external_height}:{external_left}:{external_top}"
                        self.log(f"Crop filter: {crop_filter}")
                    except json.JSONDecodeError as je:
                        self.log(f"Failed to parse WMI JSON: {je}")
                        raise
                else:
                    self.log(f"WMI query failed, trying fallback")
                    raise Exception("WMI query failed")
                    
            except Exception as e:
                # Fallback: use hardcoded values based on gdigrab output
                self.log(f"WMI detection failed: {e}. Using hardcoded values.")
                try:
                    # Fallback to hardcoded values for known setup
                    external_left = 0
                    external_top = 0
                    external_width = 3840
                    external_height = 2160
                    
                    self.log(f"Fallback: Capturing external monitor at ({external_left},{external_top}) size={external_width}x{external_height}")
                    
                    cmd += ["-i", "desktop"]
                    crop_filter = f"crop={external_width}:{external_height}:{external_left}:{external_top}"
                    self.log(f"Crop filter: {crop_filter}")
                except Exception as fallback_e:
                    self.log(f"Fallback also failed: {fallback_e}. Capturing full desktop.")
                    cmd += ["-i", "desktop"]
        else:
            cmd += ["-i", "desktop"]

        if audio and audio != "<no audio>":
            cmd += ["-f", "dshow", "-i", f"audio={audio}"]

        if crop_filter:
            cmd += ["-vf", crop_filter]

        if audio and audio != "<no audio>":
            # Use faster preset and lower quality to keep up with audio
            # Add -async to resample audio to match video speed if needed
            cmd += ["-async", "1", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
                    "-c:a", "aac", "-b:a", "192k", "-pix_fmt", "yuv420p"]
        else:
            cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
                    "-pix_fmt", "yuv420p", "-an"]

        cmd += [config["output"]]
        return cmd

    def record_now(self):
        result = self._validate_inputs()
        if not result:
            return
        config = result

        self.stop_event.clear()
        self.scheduler_thread = threading.Thread(
            target=self._recording_worker, args=(config,), daemon=True
        )
        self.scheduler_thread.start()
        duration = config["duration_seconds"]
        self.set_status(f"Recording for {duration} seconds...")
        self.log(f"Recording started (duration: {duration}s)")

    def _recording_worker(self, config: dict):
        duration = config["duration_seconds"]
        
        self.start_recording(config)

        self.log(f"Recording for {duration}s...")
        self.set_status("Recording...")
        if self.stop_event.wait(duration):
            # User stopped the recording early
            return
        # Duration reached, stop recording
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
