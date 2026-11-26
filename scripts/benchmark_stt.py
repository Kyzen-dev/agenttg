"""STT quality gate: Cilla (wav2vec2) vs faster-whisper turbo int8 on real voice samples.

Usage (from repo root):
    uv pip install faster-whisper jiwer soundfile
    # نمونه‌ها: data/stt-samples/*.ogg|wav (+ مرجع اختیاری: همنام با .txt)
    uv run python scripts/benchmark_stt.py --samples data/stt-samples --engines cilla fw
    # Cilla server must be running for the 'cilla' engine (CILLA_API_BASE env or default)

Output: docs/stt-benchmark.json + printed table (RTF = process_seconds / audio_seconds).
The better engine (lower RTF and CER) becomes the default in Cilla's stt.py.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

import httpx


def rtf(process_s: float, audio_s: float) -> float:
    return round(process_s / audio_s, 3) if audio_s else 0.0


def audio_seconds(path: Path) -> float:
    import soundfile as sf

    info = sf.info(str(path))
    return info.frames / info.samplerate


async def run_cilla(path: Path, base_url: str) -> tuple[str, float]:
    start = time.perf_counter()
    async with httpx.AsyncClient(timeout=300) as client:
        with open(path, "rb") as fh:
            resp = await client.post(f"{base_url}/api/stt", files={"file": (path.name, fh)})
        resp.raise_for_status()
        text = resp.json()["text"]
    return text, time.perf_counter() - start


def run_faster_whisper(path: Path, model_size: str = "large-v3-turbo") -> tuple[str, float]:
    from faster_whisper import WhisperModel

    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    start = time.perf_counter()
    segments, _ = model.transcribe(str(path), language="fa")
    text = " ".join(s.text for s in segments).strip()
    return text, time.perf_counter() - start


def cer(reference: str, hypothesis: str) -> float | None:
    if not reference:
        return None
    import jiwer

    return round(jiwer.cer(reference, hypothesis), 4)


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", type=Path, required=True)
    parser.add_argument("--engines", nargs="+", default=["cilla", "fw"])
    parser.add_argument("--cilla-base", default="http://127.0.0.1:8000")
    parser.add_argument("--fw-model", default="large-v3-turbo")
    args = parser.parse_args()

    files = sorted(p for p in args.samples.iterdir() if p.suffix.lower() in (".ogg", ".wav", ".mp3"))
    if not files:
        raise SystemExit(f"هیچ نمونه‌ای در {args.samples} نیست")
    rows = []
    for path in files:
        audio_s = audio_seconds(path)
        reference = path.with_suffix(".txt").read_text(encoding="utf-8").strip() if path.with_suffix(".txt").exists() else ""
        for engine in args.engines:
            try:
                if engine == "cilla":
                    text, elapsed = await run_cilla(path, args.cilla_base)
                else:
                    text, elapsed = await asyncio.to_thread(run_faster_whisper, path, args.fw_model)
                rows.append({
                    "file": path.name,
                    "engine": engine,
                    "audio_s": round(audio_s, 2),
                    "process_s": round(elapsed, 2),
                    "rtf": rtf(elapsed, audio_s),
                    "cer": cer(reference, text),
                    "text": text,
                })
                print(f"{path.name} [{engine}] RTF={rows[-1]['rtf']} CER={rows[-1]['cer']}")
            except Exception as exc:
                rows.append({"file": path.name, "engine": engine, "error": str(exc)})
                print(f"{path.name} [{engine}] ERROR: {exc}")

    out = Path("docs/stt-benchmark.json")
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nگزارش در {out} ذخیره شد. موتور با RTF و CER کمتر انتخاب شود.")


if __name__ == "__main__":
    asyncio.run(main())
