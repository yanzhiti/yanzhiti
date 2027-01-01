# DESIGN — <需求名称>

> 本模板由 Design Agent 填写。**每个 SPEC 能力点（C1…Cn）都必须在本文件里有承载**，
> 双向追溯矩阵不得出现悬空设计或未覆盖能力。

## 1. 状态机图

有状态流转的模块必须给出 PlantUML 状态图（无状态模块写「N/A：无状态」）。

```plantuml
@startuml
[*] --> Idle
Idle --> Running : start()
Running --> Done : finish()
Running --> Failed : error()
Failed --> [*]
@enduml
```

## 2. 接口定义

TypeScript Interface 或伪代码，带 JSDoc / docstring；签名固定后不得随实现变更。

```ts
/**
 * @param input 待处理输入
 * @returns 处理结果
 */
export interface ProcessRequest { /* ... */ }
```

## 3. 数据模型

类图 + 对象关系（字段名、类型、可空性、默认值必须与 SPEC §4 一致）。

```plantuml
@startuml
class Record {
  +id: string
  +status: Status
}
@enduml
```

## 4. 双向追溯矩阵

| SPEC 能力点 | 承载设计（章节/函数） | 覆盖测试 |
|-------------|------------------------|----------|
| C1 | §2 `process()` | `test_process_happy_path` |
| C2 |  |  |

## 5. 事务设计

边界 / 原子性 / 回滚：一次操作的最小原子单元是什么，失败时如何回滚，幂等键是什么。

- 原子单元：___。
- 回滚方式：___。
- 幂等键：___。

## 6. 外部依赖

| 依赖 | 用途 | 稳定性等级 | 不可用时行为 |
|------|------|------------|--------------|
| <服务/库> | ___ | 高/中/低 | 降级 / 拒绝 / 重试 |
|  |  |  |  |
