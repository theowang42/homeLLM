from homellm.engine.calls import parse_line, recent

LINE = (
    "2026-11-02 17:07:22,939 - omlx.server - INFO - [-] - Chat completion: "
    "model=qwen3.6-35b-a3b-uncensored, 133 tokens in 1.74s (95.2 tok/s), prompt: 22, "
    "finish_reason=stop, max_tokens=300, request_max_tokens=300"
)


def test_parse_line():
    r = parse_line(LINE)
    assert r["model"] == "qwen3.6-35b-a3b-uncensored"
    assert r["tokens"] == 133 and r["prompt_tokens"] == 22
    assert r["tps"] == 95.2 and r["finish"] == "stop"
    assert r["time"] == "2026-11-02T17:07:22"


def test_parse_other_line_is_none():
    assert parse_line("INFO:     Application startup complete.") is None


def test_recent_newest_first(tmp_path):
    p = tmp_path / "server.log"
    p.write_text("junk\n" + LINE + "\n" + LINE.replace("17:07:22", "17:09:00") + "\n")
    out = recent(10, p)
    assert [r["time"][-8:] for r in out] == ["17:09:00", "17:07:22"]
    assert recent(10, tmp_path / "missing.log") == []
