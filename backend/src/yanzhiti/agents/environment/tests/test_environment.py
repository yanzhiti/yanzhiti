"""Environment 冒烟测试 - 零依赖环境管理"""
import os

from yanzhiti.agents.environment import (
    EnvironmentState,
    FilesystemEnvironment,
    BrowserEnvironment,
)


def test_environment_state_defaults():
    st = EnvironmentState(name="x")
    assert st.name == "x"
    assert st.state == {}
    assert st.available_actions == []
    assert st.metadata == {}


def test_filesystem_read_write_list(tmp_path):
    env = FilesystemEnvironment(sandbox_dir=str(tmp_path))
    # 写入
    w = env.step("write_file", path=os.path.join(str(tmp_path), "a.txt"), content="hello")
    assert w["success"] is True
    # 读取
    r = env.step("read_file", path=os.path.join(str(tmp_path), "a.txt"))
    assert r["success"] is True
    assert r["content"] == "hello"
    # 列出
    lst = env.step("list_dir", path=str(tmp_path))
    assert lst["success"] is True
    assert "a.txt" in lst["content"]
    # 沙箱逃逸拦截
    esc = env.step("read_file", path="/etc/passwd")
    assert esc["success"] is False


def test_filesystem_extension_whitelist(tmp_path):
    env = FilesystemEnvironment(sandbox_dir=str(tmp_path), allowed_extensions=[".txt"])
    ok = env.step("write_file", path=os.path.join(str(tmp_path), "b.txt"), content="x")
    assert ok["success"] is True
    bad = env.step("write_file", path=os.path.join(str(tmp_path), "b.py"), content="x")
    assert bad["success"] is False


def test_filesystem_execute_code(tmp_path):
    env = FilesystemEnvironment(sandbox_dir=str(tmp_path))
    res = env.step("execute_code", code="result = 1 + 2")
    assert res["success"] is True
    assert res["result"] == 3


def test_filesystem_reset(tmp_path):
    env = FilesystemEnvironment(sandbox_dir=str(tmp_path))
    env.step("write_file", path=os.path.join(str(tmp_path), "a.txt"), content="x")
    st = env.reset()
    assert st.state["write_count"] == 0
    assert st.state["files_written"] == []


def test_browser_navigate_whitelist():
    env = BrowserEnvironment(url_whitelist=["https://example.com"])
    ok = env.step("navigate", url="https://example.com/page")
    assert ok["success"] is True
    bad = env.step("navigate", url="https://evil.com")
    assert bad["success"] is False


def test_browser_rate_limit():
    env = BrowserEnvironment(rate_limit=1)
    a = env.step("navigate", url="https://example.com")
    assert a["success"] is True
    b = env.step("click", selector="#btn")
    assert b["success"] is False  # 超过速率限制


def test_browser_actions_and_state():
    env = BrowserEnvironment()
    env.step("navigate", url="https://example.com")
    env.step("type_text", selector="#q", text="hi")
    st = env.get_state()
    assert st.state["current_url"] == "https://example.com"
    assert st.state["request_count"] == 2
    assert "navigate:https://example.com" in st.state["history"]
    assert "type:#q:hi" in st.state["history"]
    assert env.get_available_actions() == ["navigate", "click", "type_text", "screenshot", "extract"]
