from types import SimpleNamespace

import huggingface_hub

from homellm.engine import hub


def test_estimate_gb():
    assert hub.estimate_gb("mlx-community/Qwen3.6-35B-A3B-4bit") == 19.2
    assert hub.estimate_gb("mlx-community/Qwen3-8B-4bit") == 4.4
    assert hub.estimate_gb("mlx-community/Llama-3.2-3B-Instruct-bf16") == 6.6
    assert hub.estimate_gb("mlx-community/whisper-large") is None
    assert hub.estimate_gb("mlx-community/Mistral-Nemo-4bit") is None  # 4bit 不是 4B


def test_search_filters_and_marks_fit(monkeypatch):
    seen = {}

    class FakeApi:
        def list_models(self, **query):
            seen.update(query)
            return [
                SimpleNamespace(id="mlx-community/whisper-large-4bit", downloads=9),
                SimpleNamespace(id="mlx-community/Qwen3-8B-4bit", downloads=5),
                SimpleNamespace(id="mlx-community/Big-400B-4bit", downloads=None),
            ]

    monkeypatch.setattr(huggingface_hub, "HfApi", FakeApi)
    monkeypatch.setattr(hub.sysinfo, "memory", lambda: {"total": 32 * 1073741824})
    found = hub.search("qwen")
    assert seen["filter"] == "mlx" and seen["search"] == "qwen"
    assert [m["id"] for m in found] == ["mlx-community/Qwen3-8B-4bit", "mlx-community/Big-400B-4bit"]
    small, big = found
    assert small["fits"] and small["local_id"] == "qwen3-8b" and small["note"] == ""
    assert not big["fits"] and "放不下" in big["note"] and big["downloads"] == 0
    hub.search("mlx-community/llama")
    assert seen["author"] == "mlx-community" and seen["search"] == "llama"
