"""Dual-engine AI cover tests: ReFlow-VAE-SVC alongside existing RVC models."""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))


def fake_reflow_model(folder: Path, name: str, ckpt: str = "model_4000.pt", spk_id: int = 1,
                      with_meta: bool = True) -> Path:
    d = folder / name
    d.mkdir(parents=True, exist_ok=True)
    (d / ckpt).write_bytes(b"rf-ckpt" * 20)
    (d / "config.yaml").write_text(
        "data:\n  sampling_rate: 44100\n  block_size: 512\n  encoder: contentvec768l12\n"
        "model:\n  type: RectifiedFlow_VAE\n  n_spk: 133\n"
        "vocoder:\n  type: nsf-hifigan\n",
        encoding="utf-8",
    )
    if with_meta:
        (d / "reflow.json").write_text(
            json.dumps({
                "engine": "reflow_svc",
                "display_name": f"{name} Display",
                "default_ckpt": ckpt,
                "config": "config.yaml",
                "spk_id": spk_id,
                "default_f0": "rmvpe",
                "default_infer_step": 50,
                "default_method": "euler",
                "default_threshold": -40,
                "recommended_pitch_note": "女歌 -12 / 男歌 0",
            }, ensure_ascii=False),
            encoding="utf-8",
        )
    (d / f"模型說明_{name}.txt").write_text("ReFlow 測試模型", encoding="utf-8")
    return d


def fake_rvc_model(folder: Path, name: str) -> Path:
    d = folder / name
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}_100e.pth").write_bytes(b"rvc-pth" * 20)
    (d / f"{name}.index").write_bytes(b"rvc-idx")
    return d


def test_list_and_resolve_dual_engine(tmp_path):
    from app import cover

    voices = tmp_path / "voices"
    fake_rvc_model(voices, "Rvc_A")
    fake_reflow_model(voices, "Rf_Meta", ckpt="model_4000.pt", spk_id=1, with_meta=True)
    fake_reflow_model(voices, "Rf_NoMeta", ckpt="model_2000.pt", spk_id=1, with_meta=False)
    # Also put an older checkpoint to ensure highest step is picked when reflow.json is absent.
    (voices / "Rf_NoMeta" / "model_1000.pt").write_bytes(b"old")

    models = {m["name"]: m for m in cover.list_models(voices)}
    assert models["Rvc_A"]["engine"] == "rvc"
    assert models["Rf_Meta"]["engine"] == "reflow_svc"
    assert models["Rf_Meta"]["pth"] == "model_4000.pt"
    assert models["Rf_Meta"]["spk_id"] == 1
    assert models["Rf_Meta"]["default_infer_step"] == 50
    assert models["Rf_Meta"]["default_method"] == "euler"
    assert models["Rf_Meta"]["default_threshold"] == -40
    assert models["Rf_Meta"]["display_name"] == "Rf_Meta Display"
    assert models["Rf_NoMeta"]["engine"] == "reflow_svc"
    assert models["Rf_NoMeta"]["pth"] == "model_2000.pt"
    assert models["Rf_NoMeta"]["spk_id"] == 1

    res_rvc = cover.resolve_model(voices, "Rvc_A")
    res_rf = cover.resolve_model(voices, "Rf_Meta")
    assert res_rvc["engine"] == "rvc" and res_rvc["pth"].endswith("Rvc_A_100e.pth")
    assert res_rf["engine"] == "reflow_svc" and res_rf["pth"].endswith("model_4000.pt")
    assert res_rf["config"].endswith("config.yaml") and res_rf["spk_id"] == 1


def test_many_rvc_and_reflow_models_coexist(tmp_path):
    from app import cover

    voices = tmp_path / "voices"
    for i in range(1, 9):
        fake_rvc_model(voices, f"Rvc_{i}")
    fake_reflow_model(voices, "Reflow_A", ckpt="model_2000.pt", spk_id=1)
    fake_reflow_model(voices, "Reflow_B", ckpt="model_4000.pt", spk_id=1)
    models = {m["name"]: m for m in cover.list_models(voices)}
    rvc_names = [n for n, m in models.items() if m["engine"] == "rvc"]
    assert len(rvc_names) == 8
    for name, expected_ckpt in (("Reflow_A", "model_2000.pt"), ("Reflow_B", "model_4000.pt")):
        assert name in models
        m = models[name]
        assert m["engine"] == "reflow_svc"
        assert m["spk_id"] == 1
        assert m["config"] == "config.yaml"
        assert m["pth"] == expected_ckpt


def test_rvc_hash_invariance_and_reflow_plan(tmp_path):
    from app import cover

    song_dir = tmp_path / "song"
    (song_dir / "source").mkdir(parents=True)
    song = {"source": {"audio": "source/audio.wav", "source_hash": "abc"}}

    def resolve(name: str) -> dict:
        if name.startswith("Rf"):
            return {
                "name": name,
                "engine": "reflow_svc",
                "pth": f"/m/{name}/model_4000.pt",
                "index": "",
                "config": f"/m/{name}/config.yaml",
                "spk_id": 1,
                "sig": f"{name}|100|1#config.yaml|10|1",
                "embedder": "contentvec768l12",
            }
        return {"name": name, "engine": "rvc", "pth": f"/m/{name}.pth", "index": "", "sig": name}

    # Exact pre-change RVC hash check (note: _num clamps 0.0 to int 0 in existing cover.py)
    p_rvc = cover.clean_params({"model": "Voice_A", "pitch": 2, "key": 3})
    pl_rvc = cover.plan(song_dir, song, p_rvc, resolve)
    main_rvc = pl_rvc["rvc_tasks"][0]
    expected_rvc_sig = {
        "protect": 0.33, "index_rate": 0.75, "f0": "rmvpe", "envelope": 0, "autotune": False, "clean": False,
    }
    expected_hash = hashlib.sha1(
        json.dumps(["rvc", pl_rvc["tracks"]["lead"], "Voice_A", 5, expected_rvc_sig], sort_keys=True, ensure_ascii=True).encode()
    ).hexdigest()[:16]
    assert main_rvc["engine"] == "rvc"
    assert main_rvc["output"] == f"cover/rvc/{expected_hash}.wav"

    # ReFlow parameter clamping + independent cache hash
    p_rf = cover.clean_params({
        "model": "Rf_4000", "pitch": -12,
        "rvc": {"f0": "fcpe", "infer_step": 999, "method": "invalid", "threshold": -99},
    })
    assert p_rf["rvc"]["infer_step"] == 100
    assert p_rf["rvc"]["method"] == "euler"
    assert p_rf["rvc"]["threshold"] == -60

    pl_rf1 = cover.plan(song_dir, song, cover.clean_params({
        "model": "Rf_4000", "pitch": -12, "rvc": {"infer_step": 50, "method": "euler", "threshold": -40},
    }), resolve)
    pl_rf2 = cover.plan(song_dir, song, cover.clean_params({
        "model": "Rf_4000", "pitch": -12, "rvc": {"infer_step": 30, "method": "rk4", "threshold": -35},
    }), resolve)
    assert pl_rf1["rvc_tasks"][0]["engine"] == "reflow_svc"
    assert pl_rf1["rvc_tasks"][0]["spk_id"] == 1
    assert pl_rf1["rvc_tasks"][0]["output"] != pl_rf2["rvc_tasks"][0]["output"]

    # Mixed RVC + ReFlow in one song (main = ReFlow, section mask = RVC)
    p_mix = cover.clean_params({
        "model": "Rf_4000", "pitch": -12,
        "masks": [{"start": 1, "end": 3, "mode": "rvc", "rvc": {"model": "Voice_A", "pitch": 0}}],
    })
    pl_mix = cover.plan(song_dir, song, p_mix, resolve)
    assert sorted(t["engine"] for t in pl_mix["rvc_tasks"]) == ["reflow_svc", "rvc"]


def test_cover_run_splits_rvc_and_reflow(tmp_path, monkeypatch):
    workers_dir = str(REPO / "workers")
    if workers_dir not in sys.path:
        sys.path.insert(0, workers_dir)
    import cover_run
    import protocol

    song_dir = tmp_path / "song"
    (song_dir / "cover" / "rvc").mkdir(parents=True)
    inp = song_dir / "in.wav"
    inp.write_bytes(b"wav")
    pth_rvc = tmp_path / "rvc.pth"
    pth_rf = tmp_path / "model_4000.pt"
    pth_rvc.write_bytes(b"a")
    pth_rf.write_bytes(b"b")

    calls: list[tuple] = []
    free_calls: list[int] = []
    captured: dict = {}

    def fake_run_applio(tasks, applio, report):
        calls.append(("rvc", len(tasks), report.lo, report.hi))
        return {"device": "cuda", "gpu": "RTX 4060", "audio_seconds": 10.0, "load_s": 2.0, "convert_s": 3.0}

    def fake_run_reflow(tasks, reflow, report):
        calls.append(("reflow_svc", len(tasks), report.lo, report.hi))
        return {
            "device": "cuda", "gpu": "RTX 4060", "audio_seconds": 12.0,
            "load_s": 4.0, "convert_s": 5.0, "peak_vram_mb": 2400.5,
        }

    def fake_mix(*_args, **_kwargs):
        return {"duration": 12.0, "instrument_used": False}

    monkeypatch.setattr(cover_run, "run_applio", fake_run_applio)
    monkeypatch.setattr(cover_run, "run_reflow", fake_run_reflow)
    monkeypatch.setattr(cover_run, "free_gpu", lambda: free_calls.append(1))
    monkeypatch.setattr(protocol, "read_input", lambda: {
        "song_dir": str(song_dir),
        "plan": {
            "recipe": {"model": "demucs", "second_pass": False, "lead": False},
            "tracks": {"mix": "in.wav", "vocals": "in.wav", "instrumental": "in.wav"},
            "voice": "in.wav", "key": 0,
            "skipped": [], "layers": [], "seg_jobs": [], "key_jobs": [], "cut_jobs": [],
            "rvc_tasks": [
                {"engine": "rvc", "input": "in.wav", "output": "cover/rvc/a.wav", "pth": str(pth_rvc)},
                {"engine": "reflow_svc", "input": "in.wav", "output": "cover/rvc/b.wav", "pth": str(pth_rf)},
            ],
            "vocal": {"path": "cover/rvc/b.wav"}, "bgm": "in.wav", "backings": [],
            "orig_vocal": "in.wav", "masks": [], "vol_segments": [],
            "mix": {"vocal_vol": 1.0, "bgm_vol": 1.0, "inst_vol": 0.0, "instrument": "none",
                    "octave_shift": 99, "reverb_wet": 0.1},
            "midi": None, "files": ["cover/rvc/a.wav", "cover/rvc/b.wav"], "need_gpu": True,
        },
        "params": {"model": "Rf"}, "version": {"id": "v0123456789", "number": 1, "label": "Rf"},
        "render": {"id": "r1", "replace": False, "title": "t"},
        "applio": {}, "reflow": {}, "soundfonts": "",
    })
    monkeypatch.setattr(protocol, "result", lambda data: captured.update(data))
    fake_mix_mod = type("FakeMix", (), {
        "mix_master_audio": staticmethod(fake_mix),
        "instrument_available": staticmethod(lambda *a, **k: False),
    })
    monkeypatch.setitem(sys.modules, "cover_mix", fake_mix_mod)
    monkeypatch.setattr(cover_run, "write_render", lambda sdir, render, mp3, extra: {"id": render["id"], "title": "t"})

    cover_run.main()
    assert calls == [("rvc", 1, 45.0, 65.0), ("reflow_svc", 1, 65.0, 85.0)]
    assert len(free_calls) == 2
    st = captured["stats"]
    assert st["vc_engines"] == ["rvc", "reflow_svc"]
    assert st["rvc_audio_s"] == 22.0
    assert st["rvc_load_s"] == 6.0
    assert st["rvc_convert_s"] == 8.0
    assert st["reflow_peak_vram_mb"] == 2400.5


def test_api_reflow_import_upload_and_gating(client, root, tmp_path):
    st = client.get("/api/cover/status").json()
    assert "reflow" in st and "ready" in st["reflow"] and "missing" in st["reflow"]

    # Mixed parent folder import (one RVC + one ReFlow)
    parent = tmp_path / "models_src"
    fake_rvc_model(parent, "Mix_Rvc")
    fake_reflow_model(parent, "Mix_Rf", ckpt="model_4000.pt")
    imp = client.post("/api/cover/models/import", json={"path": str(parent)}).json()
    assert sorted(imp["imported"]) == ["Mix_Rf", "Mix_Rvc"]
    by_name = {m["name"]: m for m in imp["models"]}
    assert by_name["Mix_Rf"]["engine"] == "reflow_svc"
    assert by_name["Mix_Rvc"]["engine"] == "rvc"

    # Single .pt file import
    single_src = tmp_path / "Single_Rf"
    fake_reflow_model(single_src, "One", ckpt="model_2000.pt")
    imp1 = client.post("/api/cover/models/import", json={"path": str(single_src / "One" / "model_2000.pt"), "name": "Single_One"}).json()
    assert imp1["imported"] == ["Single_One"]

    # Upload .pt without config.yaml -> rejected
    bad = client.post("/api/cover/models/upload", data={"name": "Bad_Rf"},
                      files={"pth": ("model_4000.pt", b"x" * 64)})
    assert bad.status_code == 400 and bad.json()["error"] == "no_config_file"

    # Upload .pt with config.yaml -> accepted
    cfg_bytes = b"model:\n  type: RectifiedFlow_VAE\ndata:\n  sampling_rate: 44100\n"
    ok = client.post("/api/cover/models/upload", data={"name": "Up_Rf"},
                     files={"pth": ("model_4000.pt", b"x" * 64), "config": ("config.yaml", cfg_bytes)})
    assert ok.status_code == 200 and ok.json()["name"] == "Up_Rf"
    assert (root / "models" / "voices" / "Up_Rf" / "config.yaml").is_file()

    # Readiness gating: missing ReFlow engine blocks ReFlow cover with reflow_missing (not applio_missing)
    song = client.post("/api/songs", json={"title": "GateSong"}).json()
    sid = song["song_id"]
    sdir = root / "library" / "songs" / sid
    (sdir / "source").mkdir(parents=True, exist_ok=True)
    (sdir / "source" / "audio.wav").write_bytes(b"RIFF")
    (sdir / "source" / "source.json").write_text(
        json.dumps({"audio": "source/audio.wav", "source_hash": "h1", "duration": 10.0}, ensure_ascii=False),
        encoding="utf-8",
    )

    resp = client.post(f"/api/cover/songs/{sid}/run", json={"params": {"model": "Mix_Rf", "vocal_mode": "full"}})
    assert resp.status_code == 409 and resp.json()["error"] == "reflow_missing"
    resp_rvc = client.post(f"/api/cover/songs/{sid}/run", json={"params": {"model": "Mix_Rvc", "vocal_mode": "full"}})
    assert resp_rvc.status_code == 409 and resp_rvc.json()["error"] == "applio_missing"


def test_onedrive_reflow_paths(tmp_path, monkeypatch):
    from app.paths import DEFAULT_LOCAL_DIR_NAME, Paths

    od = tmp_path / "OneDrive"
    app_root = od / "SING2MV"
    for var in ("OneDriveConsumer", "OneDriveCommercial", "SING2MV_LOCAL_DIR"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("OneDrive", str(od))
    p = Paths(app_root)
    assert p.reflow_svc == tmp_path / DEFAULT_LOCAL_DIR_NAME / "runtime" / "reflow_svc"
    assert p.reflow_models == tmp_path / DEFAULT_LOCAL_DIR_NAME / "models" / "reflow_svc"
    assert p.voices == app_root / "models" / "voices"


def test_api_level_and_i18n_parity():
    from app import API_LEVEL

    main_js = (REPO / "web" / "js" / "main.js").read_text(encoding="utf-8")
    m = re.search(r"const WEB_API_LEVEL\s*=\s*(\d+)", main_js)
    assert m and int(m.group(1)) == API_LEVEL

    zh = (REPO / "web" / "js" / "i18n.zh-TW.js").read_text(encoding="utf-8")
    en = (REPO / "web" / "js" / "i18n.en.js").read_text(encoding="utf-8")
    keys = (
        "cover.engine.rvc", "cover.engine.reflow_svc",
        "cover.reflow_tune", "cover.reflow_step", "cover.reflow_step_hint",
        "cover.reflow_method", "cover.reflow_method.euler", "cover.reflow_method.rk4",
        "cover.reflow_threshold", "cover.reflow_threshold_hint",
        "cover.reflow_missing", "cover.upload_config", "cover.train_reflow_note",
        "err.reflow_missing", "err.reflow_failed", "err.no_config_file",
    )
    for k in keys:
        assert f'"{k}"' in zh, f"Missing zh-TW key: {k}"
        assert f'"{k}"' in en, f"Missing en key: {k}"


def test_manifest_reflow_svc_schema():
    m = json.loads((REPO / "installer" / "manifest.json").read_text(encoding="utf-8"))
    rf = m["reflow_svc"]
    assert re.fullmatch(r"[0-9a-f]{40}", rf["commit"])
    assert rf["url"].endswith(f"{rf['commit']}.zip")
    assert isinstance(rf["size"], int) and rf["size"] > 0
    assert re.fullmatch(r"[0-9a-f]{64}", rf["sha256"])
    assert rf["munch_version"] == "4.0.0"
    voc = rf["vocoder"]
    assert voc["name"] == "nsf_hifigan_20221211"
    assert "CC BY-NC-SA 4.0" in voc["license"] and "MIT" not in voc["license"]
    assert voc["license_url"] == "https://creativecommons.org/licenses/by-nc-sa/4.0/"
    assert voc["homepage"] == "https://openvpi.github.io/vocoders/"
    assert isinstance(voc["size"], int) and voc["size"] > 0
    assert re.fullmatch(r"[0-9a-f]{64}", voc["sha256"])
    for fname in ("config.json", "model", "NOTICE.txt", "NOTICE.zh-CN.txt"):
        fmeta = voc["files"][fname]
        assert isinstance(fmeta["size"], int) and fmeta["size"] > 0
        assert re.fullmatch(r"[0-9a-f]{64}", fmeta["sha256"])


def test_install_patch_reflow_svc_idempotent_and_steps_order(tmp_path):
    import py_compile
    from installer import install

    # Synthetic upstream layout matching pinned ReFlow-VAE-SVC commit
    (tmp_path / "reflow").mkdir()
    (tmp_path / "encoder" / "rmvpe").mkdir(parents=True)
    (tmp_path / "nsf_hifigan").mkdir()

    (tmp_path / "reflow" / "extractors.py").write_text(
        "import os\nimport torch\nimport pyworld as pw\nimport parselmouth\n"
        "import torchcrepe\nimport resampy\nfrom fairseq import checkpoint_utils\n"
        "from transformers import HubertModel, Wav2Vec2FeatureExtractor\n"
        "F0_KERNEL = {}\n"
        "class F0_Extractor:\n"
        "    def __init__(self, f0_extractor, sample_rate = 44100, hop_size = 512, f0_min = 65, f0_max = 800):\n"
        "        if 'rmvpe' not in F0_KERNEL :\n"
        "                from encoder.rmvpe import RMVPE\n"
        "                F0_KERNEL['rmvpe'] = RMVPE('pretrain/rmvpe/model.pt', hop_length=160)\n"
        "            self.rmvpe = F0_KERNEL['rmvpe']\n"
        "class Audio2ContentVec768L12():\n"
        "    def __init__(self, path):\n        pass\n"
        "class OtherClass:\n    pass\n",
        encoding="utf-8",
    )
    (tmp_path / "encoder" / "rmvpe" / "inference.py").write_text(
        "def load(model, model_path):\n"
        "        ckpt = torch.load(model_path)\n"
        "        model.load_state_dict(ckpt['model'], strict=False)\n",
        encoding="utf-8",
    )
    (tmp_path / "reflow" / "vocoder.py").write_text(
        "def load_model_vocoder(\n        model_path,\n        device='cpu'):\n"
        '    with open(config_file, "r") as config:\n        pass\n'
        "    vocoder = Vocoder(args.vocoder.type, args.vocoder.ckpt, device=device)\n"
        "    ckpt = torch.load(model_path, map_location=torch.device(device))\n"
        "    x = self.reflow_model(infer=infer, x_start=x, x_end=gt_spec, cond=cond, infer_step=infer_step, method='euler', use_tqdm=True)\n"
        "    y = self.reflow_model(infer=infer, method='euler', use_tqdm=True)\n"
        "    z = self.reflow_model(infer=infer, method='euler', use_tqdm=True)\n",
        encoding="utf-8",
    )
    (tmp_path / "nsf_hifigan" / "models.py").write_text(
        "def load(model_path, config_file, device):\n"
        "    cp_dict = torch.load(model_path, map_location=device)\n"
        "    with open(config_file) as f:\n        return f.read()\n",
        encoding="utf-8",
    )

    install.patch_reflow_svc(tmp_path)
    rels = (
        "reflow/extractors.py",
        "encoder/rmvpe/inference.py",
        "reflow/vocoder.py",
        "nsf_hifigan/models.py",
    )
    after_first = {r: (tmp_path / r).read_text(encoding="utf-8") for r in rels}
    install.patch_reflow_svc(tmp_path)
    after_second = {r: (tmp_path / r).read_text(encoding="utf-8") for r in rels}
    assert after_first == after_second

    assert "HubertModelWithFinalProj" in after_first["reflow/extractors.py"]
    assert "local_files_only=True" in after_first["reflow/extractors.py"]
    assert "REFLOW_RMVPE_PATH" in after_first["reflow/extractors.py"]
    assert "weights_only=False" in after_first["encoder/rmvpe/inference.py"]
    assert "vocoder_ckpt=None" in after_first["reflow/vocoder.py"]
    assert "method='euler', use_tqdm=True" not in after_first["reflow/vocoder.py"]
    assert "method=method, use_tqdm=use_tqdm" in after_first["reflow/vocoder.py"]
    assert after_first["reflow/vocoder.py"].count("method=method, use_tqdm=False") == 2
    assert 'encoding="utf-8"' in after_first["nsf_hifigan/models.py"]
    for r in ("encoder/rmvpe/inference.py", "reflow/vocoder.py", "nsf_hifigan/models.py"):
        py_compile.compile(str(tmp_path / r), doraise=True)

    step_names = [n for n, _, _ in install.STEPS]
    assert (
        step_names.index("applio_embedders")
        < step_names.index("reflow_svc")
        < step_names.index("bytecode")
        < step_names.index("selfcheck")
    )


def test_colab_notebook_valid_and_generic():
    import ast

    nb_path = REPO / "tools" / "colab" / "ReFlow_VAE_SVC_Train.ipynb"
    raw = nb_path.read_text(encoding="utf-8")
    nb = json.loads(raw)
    assert nb["nbformat"] == 4
    assert len(nb["cells"]) == 6
    code_count = 0
    for i, cell in enumerate(nb["cells"]):
        if cell["cell_type"] == "code":
            code_count += 1
            ast.parse("".join(cell["source"]), filename=f"cell_{i}.py")
    assert code_count == 5
    all_src = "\n".join("".join(c["source"]) for c in nb["cells"])
    assert "0550d0efd84027e4547f698b49c58f19c52ab984" in all_src
    assert "contentvec768l12_wavenet_768x30_attention.zip" in all_src
    assert "dst_a.parent.mkdir(parents=True, exist_ok=True)" in all_src
    assert 'MODEL_NAME = "My_Voice_ReFlow"' in all_src
    assert "/content/drive/MyDrive/SING2MV_ReFlow" in all_src
    low = all_src.lower()
    for forbidden in ("@gmail.com", "d:\\", "e:\\", "seed-vc", "seed_vc", "c:\\users\\"):
        assert forbidden not in low, f"Non-generic path or token in notebook: {forbidden}"


def test_docs_mention_reflow_and_colab():
    for rel in ("README.md", "README.zh-TW.md", "web/manual/manual.en.html", "web/manual/manual.zh-TW.html"):
        txt = (REPO / rel).read_text(encoding="utf-8")
        assert "ReFlow" in txt, rel
        assert "ReFlow_VAE_SVC_Train.ipynb" in txt, rel
    tp = (REPO / "THIRD_PARTY.md").read_text(encoding="utf-8")
    assert "ReFlow-VAE-SVC" in tp and "NSF-HiFiGAN" in tp and "munch" in tp
    assert "creativecommons.org/licenses/by-nc-sa/4.0/" in tp
    assert "OpenVPI Team" in tp and "花儿不哭" in tp
    nsf_row = next(ln for ln in tp.splitlines() if ln.startswith("| NSF-HiFiGAN"))
    assert "CC BY-NC-SA 4.0" in nsf_row and "MIT" not in nsf_row
