from homellm.store import Store


def test_conversation_roundtrip(tmp_path):
    s = Store(tmp_path / "t.db")
    c = s.create_conversation("m1")
    assert c["title"] == "新对话" and c["messages"] == []
    s.add_message(c["id"], "user", "你好呀，介绍一下自己")
    s.add_message(c["id"], "assistant", "我是…", reasoning="想一想", stats={"tps": 90.0})
    got = s.get_conversation(c["id"])
    assert got["title"] == "你好呀，介绍一下自己"
    assert [m["role"] for m in got["messages"]] == ["user", "assistant"]
    assert got["messages"][1]["stats"] == {"tps": 90.0}
    assert got["messages"][1]["reasoning"] == "想一想"
    assert s.list_conversations()[0]["id"] == c["id"]
    assert s.delete_conversation(c["id"]) and s.get_conversation(c["id"]) is None
    assert s.delete_conversation("nope") is False
