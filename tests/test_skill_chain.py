"""Exercise the skill's plan using the installed FFmpeg and the real media CLI."""

import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
FFMPEG = ROOT / "Tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
FFPROBE = FFMPEG.with_name("ffprobe.exe")
TREE = ROOT / "Skill" / "action_tree.py"

pytestmark = pytest.mark.skipif(not FFMPEG.is_file() or not FFPROBE.is_file(), reason="FFmpeg is not installed")


def call(*args):
    result = subprocess.run(args, cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace")
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def plan(source, target, *steps):
    file = target.with_suffix(".json")
    file.write_text(json.dumps({
        "schema": "audion-media-tools-chain/v1",
        "source": str(source), "target": str(target), "steps": steps,
    }), encoding="utf-8")
    call(sys.executable, "-B", "-X", "utf8", TREE, "run", "--plan", file)
    (result,) = target.glob("*/chain-result.json")
    report = json.loads(result.read_text(encoding="utf-8"))
    assert report["outcome"] == "done"
    return report["steps"]


def streams(path):
    return json.loads(call(FFPROBE, "-v", "error", "-show_streams", "-of", "json", path))["streams"]


@pytest.fixture
def clip(tmp_path):
    source = tmp_path / "first" / "фрагмент.mp4"
    source.parent.mkdir()
    call(FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=red:s=96x64:r=12:d=5",
         "-f", "lavfi", "-i", "sine=frequency=800:sample_rate=48000:duration=5",
         "-c:v", "libx264", "-preset", "ultrafast", "-g", "12", "-sc_threshold", "0", "-c:a", "aac", source)
    return source


def test_split_passes_every_part_of_each_source_to_extraction(tmp_path, clip):
    duplicate = tmp_path / "second" / clip.name
    duplicate.parent.mkdir()
    shutil.copyfile(clip, duplicate)
    cut, audio = plan(tmp_path, tmp_path / "result",
                      {"action": "cut/split", "parameters": {"trim_split_mode": "duration", "trim_split_duration": "00:00:03"}},
                      {"action": "audio/extract", "parameters": {"audio_profile": "copy_auto"}})
    assert len(cut["runs"]) == 2
    assert len(cut["outputs"]) == len(audio["outputs"]) == 4
    assert all(Path(path).is_relative_to(audio["input"]) for path in cut["outputs"])
    for path in audio["outputs"]:
        assert [stream["codec_type"] for stream in streams(path)] == ["audio"]


def test_lut_can_encode_h264_422_in_mp4(tmp_path, clip):
    lut = tmp_path / "invert.cube"
    rows = (f"{1 - r} {1 - g} {1 - b}" for b in range(2) for g in range(2) for r in range(2))
    lut.write_text("LUT_3D_SIZE 2\n" + "\n".join(rows) + "\n", encoding="utf-8")
    (step,) = plan(clip, tmp_path / "color", {"action": "color/grading_run", "parameters": {
        "lut_file": str(lut), "grading_profile": "lut_x264", "target_codecs": ["x264"],
        "output_container": "mp4", "pix_fmt": "yuv422p",
    }})
    (output,) = step["outputs"]
    assert Path(output).suffix == ".mp4"
    video = next(stream for stream in streams(output) if stream["codec_type"] == "video")
    assert (video["codec_name"], video["pix_fmt"]) == ("h264", "yuv422p")
    frame = subprocess.check_output([FFMPEG, "-v", "error", "-i", output, "-frames:v", "1",
                                     "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
    red, green, blue = frame[:3]
    assert red < 35 and green > 200 and blue > 200
