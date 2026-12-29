"""The optional shot controls must never reintroduce an automatic blink."""
from app.mvstudio import director, micro_expr


def test_pose_preserves_legacy_and_disables_both_lids():
    face = dict(gaze_ok=True, blink_l_ok=True, blink_r_ok=True, mouth_ok=True)
    pose = dict(blink=False, brow=.55, mouth=-.4)
    legacy, fixed = [], []
    for frame in range(241):
        args = (face, frame/60, 4., 18, 0)
        original = micro_expr.eval_face_uniforms(*args)
        assert original == micro_expr.eval_face_uniforms(*args, pose={"blink": True})
        legacy.append(original)
        fixed.append(micro_expr.eval_face_uniforms(*args, pose=pose))
    assert max(row["blink"] for row in legacy) > .99
    assert not any(row[key] for row in fixed for key in ("blink", "blinkL", "blinkR"))
    assert max(row["brow"] for row in fixed) > .4
    assert min(row["mouth"] for row in fixed) < -.3
    assert any(row["gaze"][0] for row in fixed)
    face.update(gaze_ok=False, mouth_ok=False)
    blocked = micro_expr.eval_face_uniforms(face, 2., 4., 18, 0, pose=pose)
    assert blocked["gaze"] == (0., 0.) and blocked["mouth"] == 0.


def test_pose_import_export_and_false():
    shots = [dict(scene=i+1, start=4*i, end=4*(i+1), type="lyric", text="A", prompt="harbor")
             for i in range(3)]
    shots[0].update(micro_expr=True, micro_pose=dict(blink=False, brow=.35, mouth=0))
    shots[1]["micro_expr"] = False
    data = dict(schema=director.DIRECTOR_SCHEMA, mode="prompt", title="Test", shots=shots)
    plan = director.normalize_director_payload(data)
    proj = dict(title="Test", director_plan=plan, timeline=shots)
    rows = director.build_director_template(proj)["shots"]
    assert rows[0]["micro_pose"] == shots[0]["micro_pose"]
    assert rows[1]["micro_expr"] is False
    assert "micro_pose" not in rows[2] and "micro_expr" not in rows[2]
    for bad in ({"blink":"false"}, {"brow":1.01}, {"mouth":True}, {"unknown":1}):
        shots[0]["micro_pose"] = bad
        try:
            director.normalize_director_payload(data)
        except ValueError:
            continue
        raise AssertionError(bad)
