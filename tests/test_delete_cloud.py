"""删除历史时连云端一起删：key 快照完整、云端失败不阻塞本地删除。"""
from fastapi.testclient import TestClient

from conftest import ADMIN
from core import qiniu_archive, store
from core.config import MEDIA_DIR
from core.main import app

client = TestClient(app)


def _task_with_cloud():
    t = store.create("https://example.com/v", "douyin", {})
    t.meta = {
        "archived": {
            "source.mp4": {"key": "video2note/%s/source.mp4" % t.id, "size": 3},
        },
        "qiniu_notes": {
            "general": {"key": "video2note/%s/general.md" % t.id, "size": 2},
            "cleaned": {"key": "video2note/%s/cleaned.md" % t.id, "size": 2},
        },
    }
    store.save(t)
    return t


def test_remote_keys_snapshot_covers_all_sources():
    t = _task_with_cloud()
    keys = qiniu_archive.task_remote_keys(t, ["audio.mp3"])
    assert "video2note/%s/source.mp4" % t.id in keys
    assert "video2note/%s/general.md" % t.id in keys
    assert "video2note/%s/cleaned.md" % t.id in keys
    # 本地文件名候选 key（带当前配置的前缀拼出）
    assert any(k.endswith("/audio.mp3") and t.id in k for k in keys)
    assert len(keys) == len(set(keys))   # 去重


def test_delete_endpoint_deletes_cloud_keys(monkeypatch):
    t = _task_with_cloud()
    mdir = MEDIA_DIR / t.id
    mdir.mkdir(parents=True, exist_ok=True)
    (mdir / "source.mp4").write_bytes(b"vid")
    captured = {}

    def fake_delete(keys, c=None):
        captured["keys"] = list(keys)
        return {"deleted": len(keys), "missing": 0, "failed": 0}

    monkeypatch.setattr(qiniu_archive, "delete_remote_keys", fake_delete)
    r = client.delete(f"/api/tasks/{t.id}", headers=ADMIN)
    assert r.status_code == 200 and r.json()["ok"] is True
    assert store.get(t.id) is None
    assert not mdir.exists()   # 本地目录照旧删掉
    got = set(captured["keys"])
    assert "video2note/%s/source.mp4" % t.id in got
    assert "video2note/%s/general.md" % t.id in got
    assert "video2note/%s/cleaned.md" % t.id in got


def test_delete_endpoint_survives_cloud_failure(monkeypatch):
    t = _task_with_cloud()

    def boom(keys, c=None):
        raise RuntimeError("qiniu down")

    monkeypatch.setattr(qiniu_archive, "delete_remote_keys", boom)
    r = client.delete(f"/api/tasks/{t.id}", headers=ADMIN)
    assert r.status_code == 200 and r.json()["ok"] is True
    assert store.get(t.id) is None


def test_delete_remote_keys_unconfigured_is_soft_failure():
    # 测试环境未配七牛：不抛异常，全部记 failed 并带原因
    r = qiniu_archive.delete_remote_keys(["a/b.mp4", "a/c.md"])
    assert r["failed"] == 2 and r["deleted"] == 0 and r.get("reason")


def test_delete_remote_keys_empty_noop():
    assert qiniu_archive.delete_remote_keys([]) == {
        "deleted": 0, "missing": 0, "failed": 0}
