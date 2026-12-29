"""Tests for MV Studio YouTube description (.txt) editor and director.json integration."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from app.mvstudio import core, director
from test_mv_photos import project

ROOT = Path(__file__).resolve().parents[1]
MV_HTML = ROOT / "web" / "mv" / "index.html"
MV_I18N = ROOT / "web" / "mv" / "i18n.en.json"
SPEC_MD = ROOT / "DIRECTOR_JSON_SPEC.md"

SAMPLE_YT = (
    "《雨蝶》｜Nilson 翻唱\r\n"
    "\r\n"
    "原唱　李翊君\r\n"
    "作詞　瓊瑤、許常德\r\n"
    "作曲　張宇\r\n"
    "編曲　涂惠源\r\n"
    "\r\n"
    "【歌詞】\r\n"
    "愛到心破碎也別去怪誰\r\n"
    "\r\n"
    "#雨蝶 #Nilson #AI翻唱"
)


def test_director_json_youtube_description_import_persist_export_and_preserve(client, root):
    _, slug, pdir = project(client, root, secs=10)
    plan = {
        "schema": director.DIRECTOR_SCHEMA,
        "title": "Test Song",
        "mode": "prompt",
        "youtube_description": SAMPLE_YT,
        "shots": [
            {"scene": 1, "start": 0.0, "end": 5.0, "type": "lyric", "text": "愛到心破碎也別去怪誰", "prompt": "city rain"},
            {"scene": 2, "start": 5.0, "end": 10.0, "type": "outro", "text": "", "prompt": "harbor dusk"},
        ],
    }
    res = client.post("/api/mv/director/import", json={"slug": slug, "plan": plan})
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["youtube_description_applied"] is True
    expected = SAMPLE_YT.replace("\r\n", "\n").strip()
    assert data["project"]["youtube_description"] == expected
    # Hashtag with AI must NOT be stripped by sanitize_no_ai
    assert "#AI翻唱" in data["project"]["youtube_description"]

    # Synced UTF-8 file exists under output/
    out_path = Path(core.youtube_txt_path(data["project"]))
    assert out_path.is_file()
    assert out_path.read_text(encoding="utf-8") == expected

    # Persists across GET /api/mv/project/{slug} and board switching
    loaded = client.get(f"/api/mv/project/{slug}").json()["project"]
    assert loaded["youtube_description"] == expected
    switched = core.load_project_dict(slug)
    director.switch_board(switched, "simple")
    assert switched["youtube_description"] == expected

    # Exported back in director template
    tpl = director.build_director_template(loaded)
    assert tpl["youtube_description"] == expected

    # Re-import without youtube_description preserves existing text
    plan_no_yt = {
        "schema": director.DIRECTOR_SCHEMA,
        "title": "Test Song",
        "mode": "prompt",
        "shots": plan["shots"],
    }
    res2 = client.post("/api/mv/director/import", json={"slug": slug, "plan": plan_no_yt})
    assert res2.status_code == 200, res2.text
    assert res2.json()["youtube_description_applied"] is False
    assert res2.json()["project"]["youtube_description"] == expected

    # Invalid non-string youtube_description is rejected
    bad_plan = dict(plan_no_yt, youtube_description=["not", "a", "string"])
    res_bad = client.post("/api/mv/director/import", json={"slug": slug, "plan": bad_plan})
    assert res_bad.status_code == 400 and "youtube_description" in res_bad.json()["detail"]


def test_youtube_txt_api_get_post_draft_download_and_clear(client, root):
    _, slug, _ = project(client, root, secs=10)
    proj = core.load_project_dict(slug)
    proj.update(
        title="雨蝶",
        original_singer="李翊君",
        lyricist="瓊瑤、許常德",
        composer="張宇",
        arranger="涂惠源",
        cover_singer="Nilson",
        studio="PM Studio",
        timeline=[
            {"scene": 1, "start": 0.0, "end": 4.0, "type": "intro", "text": "～ 前奏 ～"},
            {"scene": 2, "start": 4.0, "end": 10.0, "type": "lyric", "text": "愛到心破碎也別去怪誰"},
        ],
    )
    core.save_project_dict(proj)

    r_get = client.get(f"/api/mv/project/{slug}/youtube_txt")
    assert r_get.status_code == 200, r_get.text
    g = r_get.json()
    assert g["text"] == "" and g["exists"] is False
    assert g["suggested_filename"].endswith("_YT說明.txt")
    assert "《雨蝶》｜Nilson 翻唱" in g["draft"]
    assert "編曲　涂惠源" in g["draft"]
    assert "愛到心破碎也別去怪誰" in g["draft"]
    assert "#雨蝶" in g["draft"]

    # Reject non-string text
    assert client.post(f"/api/mv/project/{slug}/youtube_txt", json={"text": 123}).status_code == 400

    # Save text -> persists in project.json and writes output/<title>_YT說明.txt
    r_save = client.post(f"/api/mv/project/{slug}/youtube_txt", json={"text": SAMPLE_YT})
    assert r_save.status_code == 200, r_save.text
    s = r_save.json()
    expected = SAMPLE_YT.replace("\r\n", "\n").strip()
    assert s["exists"] is True and s["text"] == expected
    out_file = Path(s["file"])
    assert out_file.is_file() and out_file.read_text(encoding="utf-8") == expected

    # Download endpoint returns UTF-8 plain text attachment
    r_dl = client.get(f"/api/mv/project/{slug}/youtube_txt", params={"download": 1})
    assert r_dl.status_code == 200
    assert r_dl.headers["content-type"].startswith("text/plain")
    assert "attachment" in r_dl.headers["content-disposition"]
    assert r_dl.content.decode("utf-8") == expected

    # Clearing removes the txt file cleanly
    r_clr = client.post(f"/api/mv/project/{slug}/youtube_txt", json={"text": "   "})
    assert r_clr.status_code == 200
    assert r_clr.json()["exists"] is False and r_clr.json()["text"] == ""
    assert not out_file.exists()


def test_rule_spec_and_mv_ui_youtube_txt_contract():
    spec = SPEC_MD.read_text(encoding="utf-8")
    assert "### 1.3 `youtube_description` Field (Optional)" in spec
    assert '"youtube_description":' in spec
    example_json = json.loads(re.findall(r"```json\s*(.*?)```", spec, re.S)[-1])
    assert isinstance(example_json.get("youtube_description"), str) and example_json["youtube_description"]

    html = MV_HTML.read_text(encoding="utf-8")
    for elem_id in (
        "btnYoutubeTxt", "ytTxtDialog", "ytTxtStatePill", "btnYtPaste",
        "btnYtCopy", "btnYtLoadFile", "btnYtDraft", "inpYtTxt",
        "ytTxtCount", "ytTxtPathHint", "btnYtDownload", "btnYtSave", "btnYtClose",
    ):
        assert f'id="{elem_id}"' in html, f"Missing #{elem_id}"

    # Native <dialog> must not carry role="dialog" or aria-modal
    m_dlg = re.search(r'<dialog\b[^>]*id="ytTxtDialog"[^>]*>', html)
    assert m_dlg is not None
    assert "role=" not in m_dlg.group(0) and "aria-modal=" not in m_dlg.group(0)

    en = json.loads(MV_I18N.read_text(encoding="utf-8"))
    for key in (
        "📝 YT 說明檔 (.txt)",
        "📝 YT 專用說明檔 (.txt)",
        "💾 儲存 YT 說明檔",
        "✨ 依專案產生草稿",
        "⬇️ 下載 .txt",
        "YT 說明檔",
    ):
        assert key in en["exact"], f"Missing i18n key: {key}"

    if shutil.which("node"):
        scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)</script>", html, flags=re.IGNORECASE)
        inline_js = max(scripts, key=len)
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(inline_js)
            tmp_name = tf.name
        try:
            proc = subprocess.run(["node", "--check", tmp_name], capture_output=True, text=True, encoding="utf-8")
            assert proc.returncode == 0, f"MV inline script syntax error:\n{proc.stderr}"
        finally:
            Path(tmp_name).unlink(missing_ok=True)
