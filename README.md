# Scheduled Screen/DVD Recorder

A tiny Windows GUI app that records whatever is on screen (for example, a DVD being played) to a local MP4 file, with optional sound, at a scheduled start/stop time.

## Features

- Schedule a recording with explicit start and stop times.
- Record immediately and stop automatically at the chosen stop time.
- Captures the whole desktop with FFmpeg (`gdigrab`).
- Captures audio from a selected DirectShow device (e.g. `Stereo Mix` or a virtual audio cable).
- Saves the result as an MP4 with H.264 video and AAC audio.

## Requirements

- Windows
- Python 3.10+
- [FFmpeg](https://ffmpeg.org/download.html) (`ffmpeg.exe` must be on PATH or selected via the GUI)
  - Install quickly with winget: `winget install Gyan.FFmpeg`
  - Or with Chocolatey: `choco install ffmpeg`
  - Or download a static build from ffmpeg.org and place the `bin` folder on your PATH.
- Audio: For recording system/speaker sound, enable **Stereo Mix** in Windows sound settings or use a virtual audio cable such as [VB-CABLE](https://vb-audio.com/Cable/). Otherwise select a microphone / line-in device.

## Usage

```powershell
python main.py
```

1. If FFmpeg is not automatically detected, click **Browse** and select `ffmpeg.exe`.
2. Choose the output MP4 file.
3. Enter start and stop times in `YYYY-MM-DD HH:MM:SS` format.
4. (Optional) click **Refresh** next to **Audio source** and pick a device, or use `<no audio>`.
5. Click **Start Scheduled Recording** to wait until the start time, or **Record Now** to start immediately and stop at the stop time.
6. Click **Stop Recording** at any time to end early.

## Notes

- Play your DVD before the scheduled start time and make it fullscreen if you want the recording to contain only the video.
- The app records the screen, not the raw DVD files. This avoids DRM/encryption issues.
- If `<no audio>` is selected, the MP4 will contain video only.
