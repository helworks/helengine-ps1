"""Check the PS1 probe's captured one-second tone bursts against the rendered sync indicator."""
import argparse
import json
import math
import statistics
import subprocess
from pathlib import Path


def raw(path, *args):
    """Decode only the supplied game-window movie. No screen or audio device is opened."""
    return subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), *args, "-"])


def edges(values, threshold, frequency):
    """Return rising edges separated by at least half a second."""
    result = []
    for i, value in enumerate(values):
        if value >= threshold and (not result or i / frequency - result[-1] > .5):
            result.append(i / frequency)
    return result


def check(path, capture_fps=30):
    """Analyze the central nine pulses of the 256x192 chart in the 640x480 DuckStation window."""
    light = raw(path, "-an", "-vf", f"fps={capture_fps},crop=8:8:513:75,scale=1:1,format=gray", "-f", "rawvideo")
    pcm = memoryview(raw(path, "-vn", "-ar", "44100", "-ac", "1", "-f", "s16le")).cast("h")
    energy = [math.sqrt(sum(v*v for v in pcm[i:i+441]) / 441) for i in range(0, len(pcm)-440, 441)]
    audio = [t for t in edges(energy, 1500, 100) if .5 < t < 9.5]
    video = [t for t in edges(light, 170, capture_fps) if .5 < t < 9.5]
    if len(audio) != 9 or len(video) != 9:
        raise ValueError(f"Expected nine visible and audible flashes, got audio={audio}, video={video}")
    differences = [round((v-a)*1000, 1) for a, v in zip(audio, video)]
    print(json.dumps(dict(audioSeconds=audio, videoSeconds=video, videoMinusAudioMs=differences,
                          medianMs=statistics.median(differences), peakRms=max(energy)), indent=2))
    if max(abs(x) for x in differences) > 100:
        raise ValueError("Recorded pulse mismatch exceeds one 15 Hz frame plus one capture interval")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--capture-fps", type=int, choices=(30, 60), default=30)
    options = parser.parse_args()
    check(options.capture, options.capture_fps)
