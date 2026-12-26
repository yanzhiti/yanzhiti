"""Config 组件配置系统冒烟测试 - 零依赖"""
import json

from yanzhiti.agents.config import ComponentConfig, ComponentLoader, ConfigComposer


def test_component_config_roundtrip():
    cfg = ComponentConfig(
        provider="yanzhiti.agents.optimizer.ReinforceOptimizer",
        component_type="optimizer",
        version=2,
        config={"learning_rate": 0.2},
    )
    d = cfg.to_dict()
    assert d["provider"] == "yanzhiti.agents.optimizer.ReinforceOptimizer"
    assert d["version"] == 2
    restored = ComponentConfig.from_dict(d)
    assert restored == cfg


def test_config_composer_build_and_json(tmp_path):
    composer = ConfigComposer()
    composer.add(
        "opt",
        ComponentConfig("yanzhiti.agents.optimizer.GRPOOptimizer", "optimizer", config={"group_size": 4}),
    ).add(
        "mgr",
        ComponentConfig("yanzhiti.agents.dynamic.DynamicManager", "manager"),
    )
    built = composer.build()
    assert set(built.keys()) == {"opt", "mgr"}
    assert built["opt"]["config"]["group_size"] == 4

    js = composer.to_json()
    parsed = json.loads(js)
    assert "opt" in parsed

    # 往返
    restored = ConfigComposer.from_json(js)
    assert restored.build() == built

    # 移除
    composer.remove("mgr")
    assert set(composer.build().keys()) == {"opt"}


def test_component_loader_dump_roundtrip():
    # 用已移植的真实类验证 load/dump
    from yanzhiti.agents.dynamic import DynamicManager
    inst = DynamicManager()
    cfg = ComponentLoader.dump(inst)
    assert cfg.provider.endswith("DynamicManager")
    assert cfg.component_type == "unknown"

    # 通过 provider 字符串动态加载
    loaded = ComponentLoader.load(
        ComponentConfig(
            provider="yanzhiti.agents.dynamic.DynamicManager",
            component_type="manager",
        )
    )
    assert isinstance(loaded, DynamicManager)
