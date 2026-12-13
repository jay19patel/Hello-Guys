"""The final file: Remotion's silent H.264 video + voice-over + music ducked under the voice + optional SFX, loudness
normalised (EBU R128) once, video stream copied (no second encode), +faststart for streaming."""

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from app.modules.creative_studio.kinetic.schema import Timeline



@dataclass(frozen=True)
class AudioCfg:
    lufs: float = -14  # social platforms normalise to about -14 LUFS
    true_peak: float = -1.5
    music_db: float = -20  # music bed level before ducking
    duck: bool = True  # music dips under the voice (sidechain compression)
    sfx_db: float = -10


STEREO = "aformat=sample_rates=48000:channel_layouts=stereo"
# a sound plays only when its file is in the job's sfx folder (remotion/public/sfx plus the built-in whoosh and click)
SFX_FOR = {"sticker": "pop", "card": "whoosh", "button_state": "click", "typing": "typing"}


def sfx_cues(t: Timeline, sfx_dir: Path) -> list[tuple[Path, float]]:
    """A sound per pop, whoosh, click and typing burst, from the files in assets/sfx (missing ones skipped). Variants
    named pop-2.wav, pop-3.wav, ... take turns with pop.wav, so a repeated sound does not repeat exactly. A file named
    for a sticker (money.wav) plays instead of the pop when that sticker comes in, and one named for a presenter's
    expression (shocked.wav) when the presenter makes that face."""
    used: dict[str, int] = defaultdict(int)

    def cue(name: str, at: float) -> bool:
        files = [f for ext in (".wav", ".mp3") for f in [sfx_dir / f"{name}{ext}", *sorted(sfx_dir.glob(f"{name}-*{ext}"))]
                 if f.exists()]
        if files:
            cues.append((files[used[name] % len(files)], at))
            used[name] += 1
        return bool(files)

    cues: list[tuple[Path, float]] = []
    for s in t.scenes:
        if s.transition_in != "cut":
            cue("whoosh", s.start)
        for e in s.elements:
            own = e.props.name if e.type == "sticker" else e.props.expression if e.type == "character" else None
            if own and cue(own, e.start):
                continue
            if name := SFX_FOR.get(e.type):
                cue(name, e.start)
    return cues


def mux_cmd(
    video: Path,
    voice: Path,
    out: Path,
    duration: float,
    cfg: AudioCfg,
    music: Path | None = None,
    sfx: list[tuple[Path, float]] | None = None,
) -> list[str]:
    """`duration` is the video's length: the voice is padded with silence to it, so an outro after the voice stays."""
    inputs = ["-i", str(video), "-i", str(voice)]
    duck = bool(music and cfg.duck)
    graph = [f"[1:a]{STEREO},apad=whole_dur={duration:.3f}{',asplit=2' if duck else ''}[vo]{'[key]' if duck else ''}"]
    mix = ["[vo]"]
    n = 2
    if music:
        inputs += ["-stream_loop", "-1", "-i", str(music)]
        graph.append(f"[{n}:a]{STEREO},atrim=0:{duration:.3f},volume={cfg.music_db}dB[bed]")
        if duck:
            graph.append("[bed][key]sidechaincompress=threshold=0.03:ratio=8:attack=15:release=350[music]")
            mix.append("[music]")
        else:
            mix.append("[bed]")
        n += 1
    by_file: dict[Path, list[float]] = defaultdict(list)
    for f, at in sfx or []:
        by_file[f].append(at)
    for f, times in sorted(by_file.items()):
        inputs += ["-i", str(f)]
        labels = [f"s{n}_{k}" for k in range(len(times))]
        graph.append(f"[{n}:a]{STEREO},volume={cfg.sfx_db}dB,asplit={len(times)}" + "".join(f"[{x}]" for x in labels))
        for x, at in zip(labels, times, strict=True):
            ms = max(0, round(at * 1000))
            graph.append(f"[{x}]adelay={ms}|{ms}[{x}d]")
            mix.append(f"[{x}d]")
        n += 1
    graph.append(
        f"{''.join(mix)}amix=inputs={len(mix)}:duration=first:normalize=0,"
        f"loudnorm=I={cfg.lufs}:TP={cfg.true_peak}:LRA=11,aresample=48000,{STEREO}[a]"
    )
    return [*inputs, "-filter_complex", ";".join(graph), "-map", "0:v", "-map", "[a]",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
            "-shortest", str(out)]  # fmt: skip
