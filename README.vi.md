<p align="center">
  <img src=".github/assets/logo.png" alt="YANZHITI" width="128" />
</p>

<h1 align="center">YANZHITI (衍智体)</h1>

<p align="center">
  <a href="https://github.com/yanzhiti/yanzhiti"><img src="https://img.shields.io/badge/GitHub-yanzhiti%2Fyanzhiti-black?logo=github" alt="GitHub"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT--NC-blue" alt="MIT-NC License"></a>
  <a href="CONTRIBUTING.md"><img src="https://img.shields.io/badge/PRs-welcome-brightgreen" alt="PRs Welcome"></a>
  <a href="SECURITY.md"><img src="https://img.shields.io/badge/Security-policy-grey" alt="Security"></a>
</p>


<p align="center">
  <b>Trạm làm việc AI-native trên desktop có thể tự viết lại mã nguồn của chính mình</b><br/>
  Mô hình cục bộ · Cổng suy luận hợp nhất · Agent đa phương thức · Tri thức & bộ nhớ · Động cơ tự tiến hóa RSI
</p>

<p align="center">
  <a href="./README.md">中文</a> · <a href="./README.en.md">English</a> · <a href="./README.ja.md">日本語</a> · <a href="./README.ru.md">Русский</a> · <b>Tiếng Việt</b> · <a href="./README.es.md">Español</a> · <a href="./README.fr.md">Français</a> · <a href="./README.de.md">Deutsch</a>
</p>

<p align="center">
  <a href="https://github.com/yanzhiti">GitHub Org</a> ·
  <a href="https://github.com/yanzhiti/yanzhiti">Repository</a> ·
  <a href="LICENSE">MIT-NC License</a> ·
  <a href="./docs/OPEN_SOURCE_GROWTH.md">Kế hoạch phát triển mã nguồn mở</a>
</p>


> **AI có thể viết lại mã nguồn của chính nó — nhưng mọi thay đổi phải qua cổng máy, checkpoint và rollback.**
>
> Chạy lại demo tự tiến hóa 90 giây offline: `python scripts/onboard.py`
>
> [Bắt đầu 5 phút](./docs/5_MINUTE_QUICKSTART.md) · [Demo 90s](./docs/DEMO_90S.md) · [Good First Issues](./docs/GOOD_FIRST_ISSUES.md) · [Thách thức tự tiến hóa](./docs/SELF_EVOLUTION_CHALLENGE.md)

---

## Chữ “衍” có nghĩa gì?

**衍 (yǎn)** vốn mang nghĩa nước lan rộng và chảy mãi. Trong *Kinh Dịch* có câu **“大衍之数五十，其用四十有九”** (*Đại Diễn chi số ngũ thập, kỳ dụng tứ thập hữu cửu*): từ một tập quy tắc hữu hạn mà suy diễn ra vô hạn biến hóa.

**YANZHITI (衍智体)** không chỉ là một trợ lý trả lời câu hỏi:

> **Nếu được cung cấp thời gian, sức tính và phản hồi thật, AI có thể đọc mã nguồn của chính nó, đề xuất cải tiến, kiểm chứng, viết lại bản thân và liên tục mọc ra tính năng mới.**

Chúng tôi tin thế hệ phần mềm AI tiếp theo không phải là một hộp chat đẹp hơn, mà là một **thực thể phần mềm tự tiến hóa**. YANZHITI biến ý tưởng đó thành hệ thống chạy được, kiểm toán được và có thể rollback.

---

## ✨ Vì sao chọn YANZHITI?

### 1. Tự tiến hóa mã nguồn thật sự (RSI)
- Vòng lặp: quan sát → phản tư → đề xuất → kiểm chứng → chấp nhận/rollback.
- Không chỉ prompt hay bộ nhớ: động cơ có thể **sửa mã nguồn của chính nó** và sinh tính năng mới.
- Cổng kiểm chứng bằng máy: fitness thật, hồi quy, held-out, kiểm chứng cặp, checkpoint, rollback an toàn.
- Kiểm tra wiring chống demo rỗng; nhánh thất bại vẫn lưu phả hệ để truy vết.
- Mặc định thận trọng: tự tiến hóa có kiểm soát, không phải tự động viết lại mã bừa bãi.

### 2. Trạm AI local-first trọn vẹn
- Chợ mô hình, tải xuống, bốn runtime hợp nhất: llama.cpp / vLLM / SGLang / MLX.
- Cổng OpenAI-compatible hợp nhất, kết hợp mô hình cục bộ và 20+ nhà cung cấp đám mây.
- Agent (Chat / Agent / Plan / Goal) + giọng nói, ảnh, video, OCR, dịch, phiên dịch trực tiếp, CAD, mail, workflow.
- RAG cục bộ, bộ nhớ dài hạn chung, Skills, chợ MCP, tự động hóa.

### 3. Desktop + backend trong một dự án mã nguồn mở
- Phần lớn dự án chỉ có vỏ chat, thư viện framework hoặc dịch vụ cloud.
- YANZHITI gộp UI desktop, suy luận, Agent, gateway, tri thức và RSI vào một dự án MIT-NC.

---

## 🆚 Khác biệt

| Nhóm | Thường thấy | YANZHITI khác ở đâu |
|---|---|---|
| Ứng dụng chat | UI gọi API bên ngoài | Runtime cục bộ + gateway + Agent + ứng dụng tích hợp |
| Trợ lý đơn năng | Một kịch bản | Trạm làm việc đa phương thức, công việc, tri thức và RSI |
| Framework Agent | Chỉ là thư viện | Sản phẩm desktop dùng ngay + backend có thể mở rộng |
| Nền tảng cloud-first | Dữ liệu ở nhà cung cấp | Local-first, chạy offline, mô hình và bộ nhớ ở máy bạn |
| Công cụ sinh mã | Sinh mã một lần | Vòng tự tiến hóa + phán quyết máy + phả hệ/rollback + kiểm chứng wiring |

**Một câu:** hệ thống desktop AI-native mã nguồn mở, local-first, có thể tự viết lại mã nguồn một cách an toàn và kiểm chứng được, rồi mọc thêm tính năng mới.

---

## 🚀 Tính năng chính

- **Mô hình & suy luận**: tìm/tải ModelScope/HuggingFace, bốn engine hợp nhất, gateway OpenAI-compatible, 20+ preset cloud.
- **Agent & ứng dụng**: Chat/Agent/Plan/Goal, gọi thoại, TTS/ASR, tạo ảnh/video, phiên dịch, dịch, OCR, CAD.
- **Tri thức & bộ nhớ**: RAG cục bộ (BM25 + vector), bộ nhớ chung, trích dẫn, Skills, MCP, workflow, mail.
- **Động cơ RSI** (`backend/auto_evolve`): feedback, sổ lỗi, tự chữa, feature foundry, cổng kiểm chứng, fitness, checkpoint/rollback, meta-learning, tìm kiếm kiến trúc, Rust `rsi_kernel`.

## 🧭 Cấu trúc

```text
YANZHITI/
├─ backend/        # FastAPI, auto_evolve, rsi_kernel
├─ desktop/        # Ứng dụng Electrobun desktop
├─ contracts/      # Hợp đồng API/cấu hình
├─ scripts/        # Kiểm tra / CI gate
├─ tests/          # Kiểm thử cross-stack và CI
├─ docs/           # Tài liệu, ảnh chụp, kế hoạch phát triển
├─ reports/        # Kiểm toán và mốc phát triển
└─ LICENSE         # MIT-NC
```

## ⚡ Bắt đầu nhanh

```bash
cd desktop/apps/studio
bun install --frozen-lockfile
bun run dev
```

```powershell
cd backend
python ..\scripts\setup-merged-runtime.py
python run_backend.py app --host 127.0.0.1 --port 8655
```

Kiểm tra sức khỏe: `GET /api/healthz`, `GET /api/rsi/status` (cổng mặc định 8655).

Kiểm thử: `cd desktop/apps/studio; bun test --isolate --timeout 60000`.

## 🛡️ Nguyên tắc an toàn tự tiến hóa

1. **Phán quyết của máy** — tự đánh giá của model chỉ để tham khảo; chấp nhận phải qua kiểm chứng và hồi quy.
2. **Có thể rollback** — checkpoint và phả hệ; lỗi thì tự động quay lại.
3. **Wiring thật** — tính năng mới phải được luồng production gọi tới.
4. **Có biên** — ngân sách, cooldown, phân quyền, cầu chì; mặc định thận trọng.
5. **Local-first** — khóa, dữ liệu, mô hình ở máy bạn; không commit bí mật thật.

## 🌍 Mã nguồn mở & cộng đồng

- Giấy phép: **MIT-NC**.
- Kêu gọi đóng góp: adapter model/engine, MCP/Skills, cổng & benchmark RSI, UX desktop, tài liệu đa ngôn ngữ.
- Kế hoạch phát triển: [`docs/OPEN_SOURCE_GROWTH.md`](./docs/OPEN_SOURCE_GROWTH.md).

<p align="center">
  <b>衍 — nước lan chảy, ngày ngày mới.</b><br/>
  <a href="https://github.com/yanzhiti">github.com/yanzhiti</a>
</p>
