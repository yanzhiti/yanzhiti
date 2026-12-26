---
name: eda313-bridge
description: 对接 EDA313 可信 AI EDA 引擎：通过 HTTP API 驱动设计块拼接、意图审查、质量门检查和制造导出。当用户说「设计一个电路 / 跑 EDA / 检查原理图 / 质量门 / 导出 Gerber / 拼接设计块 / EDA313 / 用 EDA 引擎」时使用。Bridge to EDA313 trusted AI EDA engine: compose design blocks, run intent checks, quality gates, and manufacturing export via HTTP API.
---

# EDA313 桥接

目标：**通过 EDA313 的 HTTP API 驱动可信 EDA 设计流程**——从设计块拼接到制造导出，
每一步都有证据分级和质量门保障。

## 前置：确认 EDA313 服务可用

```bash
# 检查 EDA313 是否在运行（默认端口 8790）
curl -s http://127.0.0.1:8790/health || echo "EDA313 未启动"
```

如果未启动，引导用户到 `D:\GIT\XINGYAN EDA\EDA313` 目录执行：

```bash
cd "D:\GIT\XINGYAN EDA\EDA313"
python backend/main.py --no-reload
```

## EDA313 四层可信架构

```
L4  交付信任层  quality_gates + export_gate
    DRC未过/意图审查未过 → 拒绝导出制造文件
L3  经验承载层  design_blocks
    带接口的设计块（平移不蒸馏），块内人工验证/打样背书
L2  意图审查层  intent_checker
    电源路径完整性 / 关键芯片引脚条件 / 接口保护
    每条发现带证据分级：确定性计算 / 启发式 / 手册引用
L1  确定性内核层  core
    数字只从内核来：几何计算/DRC/网络连通/物理不变量
```

**核心原则：LLM 只编排不产数**——物理数字必须来自确定性内核。

## 工作流程

### 1. 查看可用设计块

```bash
curl -s http://127.0.0.1:8790/api/blocks | python -m json.tool
```

设计块是经过人工验证的电路模块（MCU 最小系统、LDO 电源、I2C 总线等），
每个块带语义合同（接口定义 + 约束条件）。

### 2. 查看某个设计块的语义合同

```bash
curl -s http://127.0.0.1:8790/api/blocks/mcu-min-sys | python -m json.tool
```

### 3. 拼接设计块（compose）

```bash
curl -s -X POST http://127.0.0.1:8790/api/compose \
  -H "Content-Type: application/json" \
  -d '{
    "blocks": ["mcu-min-sys", "ldo-3v3", "i2c-bus"],
    "connections": [
      {"from": "ldo-3v3.VOUT", "to": "mcu-min-sys.VCC"},
      {"from": "ldo-3v3.GND", "to": "mcu-min-sys.GND"},
      {"from": "mcu-min-sys.I2C_SCL", "to": "i2c-bus.SCL"},
      {"from": "mcu-min-sys.I2C_SDA", "to": "i2c-bus.SDA"}
    ]
  }' | python -m json.tool
```

拼接时 EDA313 自动校验接口兼容性（电压/逻辑电平/阻抗匹配）。

### 4. 运行意图层审查

```bash
curl -s -X POST http://127.0.0.1:8790/api/intent-check \
  -H "Content-Type: application/json" \
  -d '{"netlist": <上一步生成的网表>}' | python -m json.tool
```

意图层检查：

- 电源路径完整性（从输入到每个芯片的 VCC 是否连通）
- 关键芯片引脚条件（复位、晶振、去耦等）
- 接口保护（ESD/TVS 是否到位）
- 每条发现带证据级别：`deterministic`（确定性计算）/ `heuristic`（启发式）/ `manual_ref`（手册引用）

### 5. 运行六道质量门

```bash
curl -s -X POST http://127.0.0.1:8790/api/quality-gates \
  -H "Content-Type: application/json" \
  -d '{"netlist": <网表>, "findings": <意图审查结果>}' | python -m json.tool
```

六道质量门：

1. 库一致性门（封装与符号匹配）
2. 引脚功能门（引脚用途合法）
3. 容值/封装兼容门（去耦电容合理）
4. 额定值门（电压/电流裕量）
5. 天线禁布区门
6. 仿真门（SPICE 可仿真）

### 6. 导出检查

```bash
curl -s -X POST http://127.0.0.1:8790/api/export-check \
  -H "Content-Type: application/json" \
  -d '{"netlist": <网表>, "gate_results": <质量门结果>}' | python -m json.tool
```

**DRC未过或意图审查未过 → 拒绝导出**。这是 EDA313 的核心安全保障。

## 常见任务模板

### 任务：设计一个带 I2C 传感器的 MCU 最小系统

1. `list_blocks` 查看可用块
2. 选择 `mcu-min-sys` + `ldo-3v3` + `i2c-bus`
3. `compose` 拼接（LDO 输出接 MCU VCC，I2C 总线接 MCU 的 SCL/SDA）
4. `intent-check` 检查电源路径和接口
5. `quality-gates` 跑六道门
6. `export-check` 确认可导出

### 任务：验证已有设计

1. 将 KiCad 网表转成 EDA313 格式
2. `intent-check` 跑意图审查
3. `quality-gates` 跑质量门
4. 查看哪些门 FAIL，按证据级别排序修复

## 错误处理

- **EDA313 未启动**：引导用户启动服务
- **块不存在**：`list_blocks` 确认可用块列表
- **接口不兼容**：compose 会返回详细的电压/电平不匹配信息
- **质量门 FAIL**：按 FAIL 门的证据级别从高到低修复（deterministic > heuristic > manual_ref）
- **导出被拒**：必须先修复所有 FAIL 项，Agent 无法绕过

## 注意事项

- EDA313 的 MCP server（`backend/mcp/server.py`）也支持 JSON-RPC 2.0 over stdio，
  但通过 HTTP API 更简单且不需要额外进程
- 所有物理数字（几何、DRC、网络连通）来自确定性内核，LLM 不得直接编造
- 设计块的 `block.semantic.json` 是块间接口合同，拼接时自动校验
