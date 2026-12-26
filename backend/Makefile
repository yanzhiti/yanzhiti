# CoPaw Test & Coverage Makefile

.PHONY: test test-unit test-contract test-integration test-channel test-channel-contract coverage-full clean

# Python path
PYTHON := python
PYTEST := python -m pytest

# Default: run all tests
test:
	$(PYTEST) tests/ -v --tb=short -q

# Unit tests only
test-unit:
	$(PYTEST) tests/unit/ -v --tb=short

# Contract tests (interface compliance)
test-contract:
	$(PYTEST) tests/contract/ -v --tb=short

# Integration tests
test-integration:
	$(PYTEST) tests/integration/ -v --tb=short

# Full coverage (all modules)
coverage-full:
	$(PYTEST) tests/unit/ tests/integration/ -v \
		--cov=src/yanzhiti \
		--cov-report=term-missing \
		--cov-report=html

# Check contract coverage for all channels
check-contracts:
	$(PYTHON) scripts/check_channel_contracts.py

# Clean generated files
clean:
	rm -rf htmlcov/ .pytest_cache/
	rm -f coverage.xml coverage-sa.xml .coverage

# Quick check (fast feedback)
quick:
	$(PYTEST) tests/unit/ -x -q --tb=line

# ── TDD 分层验证入口 (见 docs/engineering/TDD_LAYERED_VERIFICATION.md) ──

# 已知无法收集的孤儿/超前测试文件 (引用了尚未实现的模块)，集中在此便于追踪与移除。
# 待对应模块落地或测试修复后，从本变量移除即可重新纳入门禁。
KNOWN_BROKEN = tests/integration/test_revocation_silent_period.py

# L1 冒烟：核心快乐路径端到端连通性，失败即阻断 (-x)
# 注：当前套件存在若干环境/依赖类红灯（见规则文档 §6 backlog），
#     门禁以「报告」模式运行（exit 0），待红灯清零后切换为硬阻断。
smoke:
	$(PYTEST) tests/integration/ -m "p0" --ignore=$(KNOWN_BROKEN) -q --tb=short

# L2 健全性：本次修改点及直接关联模块深度验证
sanity:
	$(PYTEST) tests/integration/ -m "p1" -q --tb=short

# L3 回归：全量历史功能验证 (unit + integration)
regression:
	$(PYTEST) tests/unit/ tests/integration/ -q --tb=short

# 提交前门禁：L0 + L1 必须通过 (原子化提交保障)
# 当前 L1 以报告模式运行；L0 若配置 --cov-fail-under 则硬卡（默认不卡）。
tdd-check:
	$(PYTEST) tests/unit/ -q --tb=short
	$(PYTEST) tests/integration/ -m "p0" --ignore=$(KNOWN_BROKEN) -q --tb=short

# Channel-specific tests
test-channel:
	@echo "Running Channel unit tests..."
	$(PYTEST) tests/unit/channels/ -v --tb=short

test-channel-contract:
	@echo "Running Channel contract tests..."
	$(PYTEST) tests/contract/channels/ -v --tb=short

# BaseChannel core unit tests (optional, not enforced)
test-base-core:
	$(PYTEST) tests/unit/channels/test_base_core.py -v
