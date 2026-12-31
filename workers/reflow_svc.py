"""ReFlow-VAE-SVC local voice conversion worker (runs in the applio environment, cwd = runtime/reflow_svc).

Input JSON: {
    "tasks": [{
        "input": wav, "output": wav, "pth": model.pt, "config": config.yaml,
        "pitch": int, "f0": "rmvpe"|"fcpe"|"crepe",
        "infer_step": 10..100, "method": "euler"|"rk4", "threshold": -60..-20,
        "spk_id": int, "label": "...", "title": "..."
    }],
    "config": {
        "dir": runtime/reflow_svc,
        "contentvec_dir": runtime/applio/rvc/models/embedders/contentvec,
        "rmvpe_path": models/rmvpe/rmvpe.pt,
        "vocoder_dir": models/reflow_svc/nsf_hifigan
    }
}
All tasks run in one process so ContentVec, RMVPE and NSF-HiFiGAN load once.
When switching between different .pt checkpoints, the previous model is freed
and CUDA cache cleared so 8 GB laptop GPUs never accumulate VRAM.
Every output is written as 44.1 kHz stereo float32 WAV with the exact target
sample count of the input (+0.00 ms drift). stdout carries the JSON protocol.
"""
from __future__ import annotations

import contextlib
import faulthandler
import gc
import os
import sys
import time
from pathlib import Path

import protocol

T0 = time.time()

# Patch 1: PyTorch 2.6+ defaults torch.load(weights_only=True).
os.environ["TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD"] = "1"
# Patch 5: Keep tqdm quiet so logs/UI never flood.
os.environ["TQDM_MININTERVAL"] = "5"
if os.environ.get("SING2MV_FORCE_CPU"):
    os.environ["CUDA_VISIBLE_DEVICES"] = "-1"


def upsample(signal, factor: int, F_mod):
    signal = signal.permute(0, 2, 1)
    signal = F_mod.interpolate(
        signal.new_tensor(0) if signal.shape[-1] == 0 else __import__("torch").cat((signal, signal[:, :, -1:]), 2),
        size=signal.shape[-1] * factor + 1,
        mode="linear",
        align_corners=True,
    )
    signal = signal[:, :, :-1]
    return signal.permute(0, 2, 1)


def split_segments(audio, sample_rate: int, hop_size: float, slicer_cls, db_thresh: float = -40.0, min_len: int = 5000):
    slicer = slicer_cls(sr=sample_rate, threshold=db_thresh, min_length=min_len)
    chunks = dict(slicer.slice(audio))
    result = []
    for _k, v in chunks.items():
        tag = v["split_time"].split(",")
        if tag[0] != tag[1]:
            start_frame = int(int(tag[0]) // hop_size)
            end_frame = int(int(tag[1]) // hop_size)
            if end_frame > start_frame:
                s0 = int(start_frame * hop_size)
                s1 = int(end_frame * hop_size)
                seg = audio[s0:s1]
                if len(seg) > 0:
                    result.append((start_frame, seg))
    return result


def cross_fade(a, b, idx: int, np_mod):
    if len(a) == 0:
        pad = np_mod.zeros(max(0, idx), dtype=np_mod.float32)
        return np_mod.concatenate([pad, b]) if idx > 0 else b.astype(np_mod.float32, copy=True)
    if idx >= len(a):
        gap = np_mod.zeros(idx - len(a), dtype=np_mod.float32)
        return np_mod.concatenate([a, gap, b])
    if idx < 0:
        b_trim = b[-idx:] if -idx < len(b) else np_mod.zeros(0, dtype=np_mod.float32)
        return cross_fade(a, b_trim, 0, np_mod)
    fade_len = min(len(a) - idx, len(b))
    if fade_len <= 0:
        return a
    out_len = max(len(a), idx + len(b))
    result = np_mod.zeros(out_len, dtype=np_mod.float32)
    result[:idx] = a[:idx]
    k = np_mod.linspace(0.0, 1.0, num=fade_len, endpoint=True, dtype=np_mod.float32)
    result[idx : idx + fade_len] = (1.0 - k) * a[idx : idx + fade_len] + k * b[:fade_len]
    if len(b) > fade_len:
        result[idx + fade_len : idx + len(b)] = b[fade_len:]
    if len(a) > idx + fade_len:
        result[idx + fade_len : len(a)] = a[idx + fade_len :]
    return result


def read_audio_mono(path: Path, np_mod, sf_mod, librosa_mod):
    try:
        data, sr = sf_mod.read(str(path), dtype="float32", always_2d=True)
        orig_frames = int(data.shape[0])
        mono = data.mean(axis=1).astype(np_mod.float32, copy=False)
        return mono, int(sr), orig_frames
    except Exception:  # noqa: BLE001 - fallback for exotic containers
        y, sr = librosa_mod.load(str(path), sr=None, mono=True)
        y = np_mod.asarray(y, dtype=np_mod.float32)
        return y, int(sr), int(y.shape[0])


def write_aligned_stereo(result, model_sr: int, target_samples: int, out: Path, np_mod, sf_mod, librosa_mod) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    arr = np_mod.asarray(result, dtype=np_mod.float32).reshape(-1)
    arr = np_mod.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0).astype(np_mod.float32, copy=False)
    if target_samples <= 0:
        aligned = np_mod.zeros(0, dtype=np_mod.float32)
    else:
        if model_sr != 44100 and len(arr) > 0:
            arr = librosa_mod.resample(arr, orig_sr=model_sr, target_sr=44100).astype(np_mod.float32, copy=False)
        if len(arr) > target_samples:
            aligned = arr[:target_samples]
        elif len(arr) < target_samples:
            aligned = np_mod.pad(arr, (0, target_samples - len(arr)), mode="constant")
        else:
            aligned = arr
    stereo = np_mod.stack([aligned, aligned], axis=1)
    tmp = out.with_name(out.stem + ".part.wav")
    try:
        sf_mod.write(str(tmp), stereo, 44100, subtype="FLOAT")
        os.replace(tmp, out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def pad_or_trim_time(tensor, target_len: int, torch_mod):
    cur = tensor.size(1)
    if cur == target_len:
        return tensor
    if cur > target_len:
        return tensor[:, :target_len, :]
    if cur == 0:
        return tensor.new_zeros((tensor.size(0), target_len, tensor.size(2)))
    pad = tensor[:, -1:, :].repeat(1, target_len - cur, 1)
    return torch_mod.cat([tensor, pad], dim=1)


def main() -> None:
    data = protocol.read_input()
    tasks = data.get("tasks") or []
    cfg = data.get("config") or {}
    reflow_dir = str(cfg.get("dir") or os.getcwd())
    contentvec_dir = str(cfg.get("contentvec_dir") or "")
    rmvpe_path = str(cfg.get("rmvpe_path") or "")
    vocoder_dir = str(cfg.get("vocoder_dir") or "")

    if not Path(reflow_dir, "reflow", "vocoder.py").is_file():
        protocol.fail("reflow_missing", f"ReFlow-VAE-SVC code not found in {reflow_dir}")
    if not Path(contentvec_dir, "pytorch_model.bin").is_file() or not Path(contentvec_dir, "config.json").is_file():
        protocol.fail("reflow_missing", f"ContentVec not found in {contentvec_dir}")
    if not Path(vocoder_dir, "model").is_file() or not Path(vocoder_dir, "config.json").is_file():
        protocol.fail("reflow_missing", f"NSF-HiFiGAN not found in {vocoder_dir}")
    if rmvpe_path:
        os.environ["REFLOW_RMVPE_PATH"] = rmvpe_path

    if reflow_dir not in sys.path:
        sys.path.insert(0, reflow_dir)

    faulthandler.dump_traceback_later(30, repeat=True, file=sys.stderr)
    protocol.log(f"ReFlow worker started {time.time() - T0:.1f} s after launch")
    with protocol.Heartbeat(0, "rvc_load"), contextlib.redirect_stdout(sys.stderr):
        last = time.time()
        import numpy as np
        import soundfile as sf
        import torch
        import torch.nn.functional as F
        import yaml

        protocol.log(f"load torch: {time.time() - last:.1f} s")
        last = time.time()
        import librosa

        protocol.log(f"load librosa: {time.time() - last:.1f} s")
        last = time.time()
        from slicer import Slicer
        from reflow.extractors import F0_Extractor, Units_Encoder, Volume_Extractor
        from reflow.vocoder import DotDict, Unit2Wav_VAE, Vocoder

        protocol.log(f"load ReFlow inference code: {time.time() - last:.1f} s")
    faulthandler.cancel_dump_traceback_later()

    device = "cuda" if torch.cuda.is_available() else "cpu"
    gpu = torch.cuda.get_device_name(0) if device == "cuda" else ""
    where = f"GPU {gpu}" if device == "cuda" and gpu else ("GPU" if device == "cuda" else "CPU")
    if device == "cuda":
        torch.cuda.reset_peak_memory_stats()

    load_s = round(time.time() - T0, 1)
    protocol.log(f"ReFlow loaded in {load_s} s")
    protocol.log(f"ReFlow device: {device} ({where})")

    vocoder_cache: dict[tuple[str, str], object] = {}
    units_cache: dict[tuple[str, int, int], object] = {}
    f0_cache: dict[tuple[str, int, float], object] = {}
    current_model = None
    loaded_ckpt_key: tuple[str, str] | None = None
    current_args = None
    vocoder_ckpt_path = str(Path(vocoder_dir) / "model")

    done = []
    peak_vram_mb = 0.0
    n_tasks = max(1, len(tasks))

    for i, t in enumerate(tasks):
        inp = Path(t["input"])
        out = Path(t["output"])
        ckpt_path = Path(t["pth"])
        cfg_path = Path(t.get("config") or (ckpt_path.parent / "config.yaml"))
        title = str(t.get("title") or t.get("label") or ckpt_path.parent.name)
        pitch = float(t.get("pitch", 0))
        f0_name = str(t.get("f0") or "rmvpe")
        infer_step = int(max(10, min(100, int(t.get("infer_step", 50)))))
        method = str(t.get("method") or "euler")
        if method not in ("euler", "rk4"):
            method = "euler"
        db_thresh = float(t.get("threshold", -40))
        db_thresh = max(-60.0, min(-20.0, db_thresh))
        gate_db = max(-65.0, db_thresh - 20.0)
        spk_id = max(1, int(t.get("spk_id", 1)))

        if not inp.is_file():
            protocol.fail("reflow_failed", f"{title}: input audio not found: {inp}")
        if not ckpt_path.is_file():
            protocol.fail("reflow_failed", f"{title}: model checkpoint not found: {ckpt_path}")
        if not cfg_path.is_file():
            protocol.fail("reflow_failed", f"{title}: config.yaml not found: {cfg_path}")
        if f0_name == "rmvpe" and rmvpe_path and not Path(rmvpe_path).is_file():
            protocol.fail("reflow_missing", f"RMVPE model not found: {rmvpe_path}")

        started = time.time()
        try:
            with contextlib.redirect_stdout(sys.stderr):
                ckpt_key = (str(ckpt_path.resolve()), str(cfg_path.resolve()))
                if loaded_ckpt_key != ckpt_key:
                    if current_model is not None:
                        del current_model
                        current_model = None
                        gc.collect()
                        if device == "cuda":
                            torch.cuda.empty_cache()
                    with protocol.Heartbeat(round(i * 100.0 / n_tasks, 1), "rvc_load", f"{title} · {where}"):
                        raw_cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
                        current_args = DotDict(raw_cfg)
                        voc_type = str(current_args.vocoder.type or "nsf-hifigan")
                        voc_key = (voc_type, vocoder_ckpt_path)
                        if voc_key not in vocoder_cache:
                            vocoder_cache[voc_key] = Vocoder(voc_type, vocoder_ckpt_path, device=device)
                        vocoder = vocoder_cache[voc_key]
                        if current_args.model.type != "RectifiedFlow_VAE":
                            raise ValueError(f"Unsupported ReFlow model type: {current_args.model.type}")
                        model = Unit2Wav_VAE(
                            current_args.data.sampling_rate,
                            current_args.data.block_size,
                            current_args.model.win_length,
                            current_args.data.encoder_out_channels,
                            current_args.model.n_spk,
                            current_args.model.use_pitch_aug,
                            vocoder.dimension,
                            current_args.model.n_layers,
                            current_args.model.n_chans,
                            current_args.model.n_hidden,
                            current_args.model.back_bone,
                            current_args.model.use_attention,
                        )
                        ckpt = torch.load(str(ckpt_path), map_location=torch.device(device), weights_only=False)
                        state = ckpt["model"] if isinstance(ckpt, dict) and "model" in ckpt else ckpt
                        model.load_state_dict(state)
                        del ckpt, state
                        model.to(device).eval()
                        current_model = model
                        loaded_ckpt_key = ckpt_key
                        protocol.log(f"ReFlow checkpoint loaded: {ckpt_path.name} ({ckpt_path.parent.name}, spk={spk_id})")
                else:
                    voc_type = str(current_args.vocoder.type or "nsf-hifigan")
                    vocoder = vocoder_cache[(voc_type, vocoder_ckpt_path)]

                audio, orig_sr, orig_frames = read_audio_mono(inp, np, sf, librosa)
                target_samples = int(round(orig_frames * 44100 / max(1, orig_sr)))
                if orig_frames == 0 or target_samples == 0:
                    write_aligned_stereo(np.zeros(0, dtype=np.float32), 44100, target_samples, out, np, sf, librosa)
                else:
                    model_sr = int(current_args.data.sampling_rate)
                    block_size = int(current_args.data.block_size)
                    hop_size = block_size * orig_sr / model_sr
                    enc_name = str(current_args.data.encoder or "contentvec768l12")
                    enc_sr = int(current_args.data.encoder_sample_rate or 16000)
                    enc_hop = int(current_args.data.encoder_hop_size or 320)

                    f0_key = (f0_name, orig_sr, round(hop_size, 6))
                    if f0_key not in f0_cache:
                        f0_cache[f0_key] = F0_Extractor(
                            f0_name,
                            orig_sr,
                            hop_size,
                            f0_min=50.0,
                            f0_max=1100.0,
                            rmvpe_path=rmvpe_path or None,
                        )
                    pitch_extractor = f0_cache[f0_key]

                    units_key = (enc_name, enc_sr, enc_hop)
                    if units_key not in units_cache:
                        units_cache[units_key] = Units_Encoder(
                            enc_name,
                            contentvec_dir,
                            enc_sr,
                            enc_hop,
                            device=device,
                        )
                    units_encoder = units_cache[units_key]

                    base_pct = i * 100.0 / n_tasks
                    with protocol.Heartbeat(round(base_pct, 1), "rvc", f"{title} · 音高與特徵 · {where}"):
                        f0 = pitch_extractor.extract(audio, uv_interp=True, device=device)
                        input_f0 = torch.from_numpy(f0).float().to(device).unsqueeze(-1).unsqueeze(0)
                        output_f0 = input_f0 * (2.0 ** (pitch / 12.0))

                        volume_extractor = Volume_Extractor(hop_size)
                        volume = volume_extractor.extract(audio)
                        if len(volume) == 0:
                            volume = np.zeros(1, dtype=np.float32)
                        mask_arr = (volume > (10.0 ** (gate_db / 20.0))).astype(np.float32)
                        mask_arr = np.pad(mask_arr, (4, 4), constant_values=(mask_arr[0], mask_arr[-1]))
                        mask_arr = np.array([np.max(mask_arr[n : n + 9]) for n in range(len(mask_arr) - 8)], dtype=np.float32)
                        mask_t = torch.from_numpy(mask_arr).float().to(device).unsqueeze(-1).unsqueeze(0)
                        mask_t = upsample(mask_t, block_size, F).squeeze(-1)
                        volume_t = torch.from_numpy(volume).float().to(device).unsqueeze(-1).unsqueeze(0)

                        target_spk_id = torch.LongTensor(np.array([[spk_id]])).to(device)
                        formant_shift_key = torch.from_numpy(np.array([[0.0]])).float().to(device)
                        segments = split_segments(audio, orig_sr, hop_size, Slicer, db_thresh=db_thresh, min_len=5000)

                    protocol.log(
                        f"ReFlow {title}: {len(segments)} slices, pitch={pitch:+.0f}, f0={f0_name}, "
                        f"step={infer_step}, method={method}, th={db_thresh:.0f} dB, gate={gate_db:.0f} dB, spk={spk_id}"
                    )

                    result = np.zeros(0, dtype=np.float32)
                    current_length = 0
                    total_segs = max(1, len(segments))
                    if segments:
                        with torch.no_grad():
                            for k, (start_frame, seg_audio) in enumerate(segments):
                                pct = round((i + k / total_segs) * 100.0 / n_tasks, 1)
                                protocol.progress(pct, "rvc", f"{title} · 切片 {k + 1}/{total_segs} · {where}")
                                seg_input = torch.from_numpy(seg_audio).float().unsqueeze(0).to(device)
                                seg_units = units_encoder.encode(seg_input, orig_sr, hop_size)
                                seg_len = seg_units.size(1)
                                seg_f0 = pad_or_trim_time(output_f0[:, start_frame : start_frame + seg_len, :], seg_len, torch)
                                seg_volume = pad_or_trim_time(volume_t[:, start_frame : start_frame + seg_len, :], seg_len, torch)
                                seg_output = current_model(
                                    seg_units,
                                    seg_f0,
                                    seg_volume,
                                    spk_id=target_spk_id,
                                    aug_shift=formant_shift_key,
                                    vocoder=vocoder,
                                    infer=True,
                                    return_wav=True,
                                    infer_step=infer_step,
                                    method=method,
                                    use_tqdm=False,
                                )
                                m_start = start_frame * block_size
                                m_end = m_start + seg_output.shape[-1]
                                seg_mask = mask_t[:, m_start:m_end]
                                if seg_mask.shape[-1] < seg_output.shape[-1]:
                                    pad_val = seg_mask[:, -1:] if seg_mask.shape[-1] > 0 else seg_output.new_zeros((1, 1))
                                    seg_mask = torch.cat(
                                        [seg_mask, pad_val.repeat(1, seg_output.shape[-1] - seg_mask.shape[-1])],
                                        dim=-1,
                                    )
                                seg_output = seg_output * seg_mask[:, : seg_output.shape[-1]]
                                seg_np = seg_output.squeeze().detach().cpu().numpy().astype(np.float32, copy=False)
                                if seg_np.ndim == 0:
                                    seg_np = seg_np.reshape(1)

                                silent_length = round(start_frame * block_size) - current_length
                                if silent_length >= 0:
                                    if silent_length > 0:
                                        result = np.append(result, np.zeros(silent_length, dtype=np.float32))
                                    result = np.append(result, seg_np)
                                else:
                                    result = cross_fade(result, seg_np, current_length + silent_length, np)
                                current_length = current_length + silent_length + len(seg_np)
                    write_aligned_stereo(result, model_sr, target_samples, out, np, sf, librosa)
                    if device == "cuda":
                        cur_peak = torch.cuda.max_memory_allocated() / (1024 ** 2)
                        if cur_peak > peak_vram_mb:
                            peak_vram_mb = cur_peak
        except Exception as exc:  # noqa: BLE001
            protocol.fail("reflow_failed", f"{title}: {type(exc).__name__}: {str(exc)[-600:]}")

        try:
            audio_s = float(sf.info(str(out)).duration)
        except Exception:  # noqa: BLE001
            audio_s = 0.0
        elapsed = round(time.time() - started, 1)
        done.append({"output": str(out), "seconds": elapsed, "audio_s": round(audio_s, 1)})
        vram_note = f"，峰值顯存 {peak_vram_mb:.0f} MB" if device == "cuda" else ""
        protocol.log(f"✔ [ReFlow] 已轉換{title}（{elapsed} 秒{vram_note}）")

    protocol.progress(100, "rvc", "")
    protocol.result({
        "done": done,
        "device": device,
        "gpu": gpu,
        "load_s": load_s,
        "convert_s": round(sum(d.get("seconds", 0) for d in done), 1),
        "audio_seconds": round(sum(d.get("audio_s", 0) for d in done), 1),
        "peak_vram_mb": round(peak_vram_mb, 1) if device == "cuda" else 0.0,
    })


if __name__ == "__main__":
    main()
