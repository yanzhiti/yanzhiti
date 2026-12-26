# 误报申诉材料模板

## 公司资质证明模板

```
公司名称：深圳市行自迩科技有限公司
统一社会信用代码：（请填写）
法定代表人：李明林
注册地址：（请填写）

产品名称：YANZHITI DESK
软件著作权登记号：（请填写）
发布者标识：XINGZIER
```

## 行为声明模板

> 由 `scripts/behavior-decl.ts` 自动生成，详见 `behavior-declaration.md`

## VT 报告引用模板

```
VirusTotal 报告链接：<URL>
检出数：<N>/<Total>
检出引擎列表：
  - 引擎1: 检出结果
  - 引擎2: 检出结果
```

## 逐引擎申诉指引

### 微软引擎（Defender / SmartScreen）

1. 访问 https://www.microsoft.com/en-us/wdsi/filesubmission
2. 选择「Detect a false positive」
3. 上传 YANZHITI-Setup.exe
4. 填写：
   - Product name: YANZHITI DESK
   - Publisher: XINGZIER
   - Description: 本地 LLM 桌面工作站（Electrobun + Bun，非恶意软件）
   - Detection name: （从 VT 报告复制）
5. 附加行为声明清单 + 公司资质证明
6. 提交后记录单号到 `av_appeals` 表
7. **时限：7 个自然日**

### 360 引擎

1. 访问 https://soft.360.cn（360 开放平台）
2. 找到「软件误报申诉」入口
3. 提交：
   - 软件名称：YANZHITI DESK
   - 开发者：深圳市行自迩科技有限公司
   - 安装包：YANZHITI-Setup.exe
   - 误报截图：（从用户反馈获取）
4. 附加行为声明清单 + 公司资质证明
5. 提交后记录单号到 `av_appeals` 表
6. **时限：7 个自然日**

### 其他引擎

- 根据检出引擎名，到对应厂商误报申诉门户提交
- 常见门户：
  - Avast: https://www.avast.com/false-positive-file-form.php
  - AVG: https://www.avg.com/false-positive-file-form.php
  - Kaspersky: https://support.kaspersky.com/general/bloatware/14631
  - Bitdefender: https://www.bitdefender.com/submit/
  - ESET: https://www.eset.com/us/submit-suspicious-sample/
- 引擎完整列表见 VT 报告

## 申诉记录

提交后请在 `av_appeals` 表记录：

```sql
INSERT INTO av_appeals (appeal_no, vendor, product_version, product_sha256, status)
VALUES ('<单号>', 'microsoft|q360|other', '<版本>', '<sha256>', 'submitted');
```

收到回复后更新状态：

```sql
UPDATE av_appeals SET status = 'approved|rejected', reject_reason = '<原因>', updated_at = <ts>
WHERE appeal_no = '<单号>';
```
