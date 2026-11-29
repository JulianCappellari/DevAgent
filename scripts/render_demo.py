"""Assemble a captioned walkthrough from the verified Edge captures."""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

SHOTS = [
    (
        "workspace-1440.png",
        17,
        "DevAgent · Revisión de código local",
        "Importá un repositorio o cargá la demo de asistencia para recorrer el flujo.",
    ),
    (
        "import-error-1440.png",
        16,
        "Importación rechazada",
        "Cuando falta la carpeta autorizada, DevAgent indica qué ajuste habilita la importación.",
    ),
    (
        "explorer-1440.png",
        20,
        "Código fijado al commit",
        "La búsqueda encuentra normalize. El explorador abre la coincidencia en su línea original.",
    ),
    (
        "review-1440.png",
        22,
        "Hallazgo con evidencia",
        "El análisis estático identifica la lista mutable de record y conserva la cita y el SHA.",
    ),
    (
        "patch-1440.png",
        22,
        "Diff aprobado y probado",
        "La corrección se aplica a la copia de la demo. Las tres pruebas terminan correctamente.",
    ),
    (
        "settings-1440.png",
        17,
        "Servicios de la estación",
        "La pantalla de configuración muestra el estado de Ollama, Git y Docker.",
    ),
    (
        "workspace-390.png",
        16,
        "Flujo disponible en pantallas angostas",
        "El informe descargable conserva el commit, los hallazgos y el resultado de las pruebas.",
    ),
]


def timestamp(seconds):
    hours, remaining = divmod(seconds, 3600)
    minutes, seconds = divmod(remaining, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}.00"


def captions(shots):
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1440
PlayResY: 980
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Title,Segoe UI,27,&H009DF9D9,&H00000000,&H00151310,&H00151310,-1,0,0,0,100,100,0,0,1,0,0,2,30,30,44,1
Style: Body,Segoe UI,22,&H00EFF3F1,&H00000000,&H00151310,&H00151310,0,0,0,0,100,100,0,0,1,0,0,2,30,30,15,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    offset = 0
    lines = []
    for _, duration, title, description in shots:
        for style, line in (("Title", title), ("Body", description)):
            lines.append(
                f"Dialogue: 0,{timestamp(offset)},{timestamp(offset + duration)},{style},,0,0,0,,{line}"
            )
        offset += duration
    return header + "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--captures", type=Path, default=Path("docs/visual-review"))
    parser.add_argument("--output", type=Path, default=Path("docs/DevAgent-demo.mp4"))
    args = parser.parse_args()
    target = args.output.resolve()
    with tempfile.TemporaryDirectory(prefix="devagent-demo-") as scratch:
        subtitle_path = Path(scratch) / "captions.ass"
        subtitle_path.write_text(captions(SHOTS), encoding="utf-8")
        command = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-filter_complex_threads",
            "1",
        ]
        filters = []
        for index, (file, duration, _, _) in enumerate(SHOTS):
            command.extend(
                [
                    "-loop",
                    "1",
                    "-framerate",
                    "12",
                    "-t",
                    str(duration),
                    "-i",
                    str((args.captures / file).resolve()),
                ]
            )
            filters.append(
                f"[{index}:v]scale=1440:900:force_original_aspect_ratio=decrease,"
                f"pad=1440:980:(ow-iw)/2:0:color=0x101315,setsar=1[v{index}]"
            )
        inputs = "".join(f"[v{i}]" for i in range(len(SHOTS)))
        filters.append(
            f"{inputs}concat=n={len(SHOTS)}:v=1:a=0,ass=captions.ass,format=yuv420p[v]"
        )
        command.extend(
            [
                "-filter_complex",
                ";".join(filters),
                "-map",
                "[v]",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-movflags",
                "+faststart",
                str(target),
            ]
        )
        subprocess.run(command, cwd=scratch, check=True)
    details = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=width,height,codec_name:format=duration,size",
            "-of",
            "json",
            str(target),
        ]
    )
    print(json.dumps(json.loads(details), indent=2))


if __name__ == "__main__":
    main()
