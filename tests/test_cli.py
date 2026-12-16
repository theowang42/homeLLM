from homellm import cli
from homellm.engine import omlx


def test_status_survives_fresh_omlx(monkeypatch, capsys):
    """oMLX 刚启动、还没处理过请求时，统计项是 null，status 不能崩。"""

    async def status():
        return {"version": "1.0", "uptime_seconds": None, "total_requests": None, "avg_generation_tps": None}

    async def models():
        return []

    monkeypatch.setattr(omlx, "status", status)
    monkeypatch.setattr(omlx, "models", models)
    cli.main(["status"])
    assert "平均 0 tok/s" in capsys.readouterr().out
