from homellm.web.store import Store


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


def test_pin_rename_archive_and_migration(tmp_path):
    import sqlite3

    # 老库：没有 pinned / archived 列
    old = tmp_path / "old.db"
    con = sqlite3.connect(old)
    con.execute(
        "CREATE TABLE conversations (id TEXT PRIMARY KEY, title TEXT NOT NULL, model TEXT, created REAL NOT NULL, updated REAL NOT NULL)"
    )
    con.execute("INSERT INTO conversations VALUES ('a','旧的',NULL,1,1)")
    con.commit()
    con.close()
    s = Store(old)
    assert s.list_conversations()[0]["pinned"] == 0
    b = s.create_conversation()
    s.update_conversation(b["id"], pinned=True)
    assert s.list_conversations()[0]["id"] == b["id"]  # 置顶排最前
    s.update_conversation("a", title="  改名了\n ", archived=True)
    a = s.get_conversation("a")
    assert a["title"] == "改名了" and a["archived"] == 1
    assert s.update_conversation("nope", title="x") is None
