/**
 * 设置 → 关于 页面的《用户协议》与《隐私政策》内置文案（中英双语）。
 *
 * 应用没有法务后台，条款随构建一起分发，保证完全离线的环境也能在
 * 「关于」页直接查看全文。文案与产品形态保持一致：本地优先——模型
 * 权重、推理与知识库都在本地；云端能力（云模型调用、模型市场、更新
 * 检查）仅在用户自配第三方服务时发生。修改条款时同步更新 updatedAt。
 */

export interface LegalSection {
  heading: string;
  body: string[];
}

export interface LegalDoc {
  title: string;
  updatedAt: string; // 例如 "2026-11-02"
  sections: LegalSection[];
}

export const USER_AGREEMENT: { zh: LegalDoc; en: LegalDoc } = {
  zh: {
    title: "用户协议",
    updatedAt: "2026-11-02",
    sections: [
      {
        heading: "协议的接受",
        body: [
          "本协议是您与 YANZHITI DESK 开发者之间就安装和使用本软件达成的约定。您下载、安装、复制或以其他方式使用本软件，即视为已阅读并同意本协议的全部内容。",
          "若您不同意本协议任何条款，请停止安装并删除本软件及其产生的全部数据。",
          "本软件面向具有完全民事行为能力的个人或组织提供；未成年人使用须经监护人同意并在其指导下进行。",
        ],
      },
      {
        heading: "软件许可",
        body: [
          "本软件授予您免费的、非独占的、不可转让的许可，供您在自己的本地设备上安装和使用。",
          "您可以为个人或内部业务目的在多台自有设备上复制和运行本软件，但不得单独出售、出租本软件，或将其包装为对外收费的主要服务。",
          "本软件由多个组件构成，其中以开源许可证发布的部分依其各自的许可证条款提供；除适用法律明确允许或相应许可证允许外，您不得对软件进行反向工程、反编译或试图获取源代码。",
        ],
      },
      {
        heading: "账号与激活",
        body: [
          "本软件的核心功能不要求注册账号，您可以匿名方式在本地使用。",
          "如本软件或其发行渠道提供激活码、VIP 或类似的增值机制，相关凭证仅限您本人使用，不得转让、出售或用于商业化分发。",
          "凭证对应权益由发放方承诺并兑现；本软件不存储、不处理您的支付信息。",
        ],
      },
      {
        heading: "可接受的使用规范",
        body: [
          "您不得利用本软件生成、复制、传播违反您所在司法辖区法律法规的内容，包括但不限于侵犯他人知识产权、名誉权、隐私权，或危害国家安全、传播淫秽色情与暴力恐怖信息的行为。",
          "您不得将本软件用于对他人进行自动化骚扰、欺诈、伪造信息来源或未经同意的大规模监控。",
          "您下载和使用模型权重、数据集时，应自行确保符合其原始许可证的授权范围与使用限制。",
        ],
      },
      {
        heading: "本地数据与用户内容",
        body: [
          "您在本软件中产生的对话、文档、知识库、媒体文件、日志等数据默认保存在您设备的本地数据目录中，这些数据的所有权归您。",
          "您可以随时通过设置中的导出与备份功能取出这些数据，也可以自行删除；删除操作不可恢复，请先做好备份。",
          "您对自己输入的内容以及基于您的输入生成的内容负责；本软件不对生成内容的真实性、准确性与合法性作任何担保。",
        ],
      },
      {
        heading: "第三方云服务",
        body: [
          "仅在您主动配置第三方云服务商（如云模型调用、模型市场、更新检查）时，相关请求才会发往该服务商；本软件默认不发起任何云端请求。",
          "您与云服务商之间的权利义务由该服务商的服务条款与隐私政策决定；因第三方服务的不可用、计费、内容审核或数据处理引发的争议与损失，本软件不承担责任。",
          "您应妥善保管在软件中填写的 API 密钥等凭证，避免泄露；这些凭证仅保存在本地数据目录中。",
        ],
      },
      {
        heading: "更新与版本变更",
        body: [
          "本软件可能通过更新通道发布新版本，用于修复缺陷、提升性能或调整功能。更新检查默认仅获取版本号等必要信息，您可以在设置中关闭自动检查。",
          "我们可能随版本更新调整功能形态或界面，涉及重大变更的会在版本说明中注明；继续使用新版本即视为接受相应变更。",
        ],
      },
      {
        heading: "免责声明、责任限制与协议终止",
        body: [
          "本软件按「现状」提供，不作任何明示或默示的担保。在适用法律允许的最大范围内，开发者不对因使用或无法使用本软件造成的间接损失、数据丢失或利润损失承担责任。",
          "模型输出由算法自动生成，可能存在错误或偏见，不应作为医疗、法律、金融等专业建议的唯一依据。",
          "如您违反本协议，我们有权终止对您的许可。协议终止后，您应停止使用并删除本软件；本协议中依其性质应当存续的条款（如免责与责任限制）继续有效。",
        ],
      },
    ],
  },
  en: {
    title: "User Agreement",
    updatedAt: "2026-11-02",
    sections: [
      {
        heading: "Acceptance of Terms",
        body: [
          "This agreement is concluded between you and the developers of YANZHITI DESK with respect to installing and using the software. By downloading, installing, copying, or otherwise using the software, you acknowledge that you have read and agree to be bound by all of its terms.",
          "If you do not agree to any term of this agreement, do not install the software, and delete the software together with all data it has produced.",
          "The software is offered to individuals and organizations with full legal capacity. Minors may use it only with the consent and under the guidance of a parent or guardian.",
        ],
      },
      {
        heading: "License Grant",
        body: [
          "The software grants you a free, non-exclusive, non-transferable license to install and use it on your own local devices.",
          "You may copy and run the software on multiple devices you own for personal or internal business purposes, but you may not sell or rent the software on its own, or package it as the primary component of a paid offering.",
          "The software is composed of multiple components; those distributed under open-source licenses are provided under their respective license terms. Except to the extent permitted by applicable law or by the relevant license, you may not reverse engineer, decompile, or attempt to extract the source code of the software.",
        ],
      },
      {
        heading: "Accounts and Activation",
        body: [
          "The core features of the software do not require an account; you may use it locally and anonymously.",
          "If the software or its distribution channel offers activation keys, VIP access, or similar premium mechanisms, such credentials are for your personal use only and may not be transferred, sold, or used for commercial redistribution.",
          "Benefits tied to such credentials are promised and honored by their issuer. The software does not store or process your payment information.",
        ],
      },
      {
        heading: "Acceptable Use",
        body: [
          "You must not use the software to generate, reproduce, or distribute content that violates the laws of your jurisdiction, including but not limited to infringement of intellectual property, reputation, or privacy rights, content endangering national security, or pornographic, violent, or terrorist content.",
          "You must not use the software for automated harassment, fraud, source-fabricated disinformation, or large-scale surveillance without consent.",
          "When downloading and using model weights or datasets, you are responsible for complying with the scope and restrictions of their original licenses.",
        ],
      },
      {
        heading: "Local Data and Your Content",
        body: [
          "Conversations, documents, knowledge bases, media files, logs, and other data you create in the software are stored by default in the local data directory on your device, and you own that data.",
          "You may export it at any time through the export and backup features in Settings, or delete it yourself. Deletion is irreversible, so back up first.",
          "You are responsible for the content you provide and for output generated from it. The software makes no warranty as to the truthfulness, accuracy, or legality of generated content.",
        ],
      },
      {
        heading: "Third-Party Cloud Services",
        body: [
          "Requests leave your device only when you actively configure a third-party cloud provider (for example cloud model calls, the model marketplace, or update checks). The software initiates no cloud requests by default.",
          "Your relationship with a cloud provider is governed by that provider's terms of service and privacy policy. The software is not liable for disputes or losses arising from third-party unavailability, billing, content moderation, or data handling.",
          "Safeguard the API keys and other credentials you enter in the software. They are stored only in the local data directory.",
        ],
      },
      {
        heading: "Updates and Version Changes",
        body: [
          "The software may deliver new versions through its update channels to fix defects, improve performance, or adjust features. Update checks by default fetch only version metadata and can be disabled in Settings.",
          "Features and interfaces may change between releases; material changes are noted in the release notes. Continuing to use a new version constitutes acceptance of the corresponding changes.",
        ],
      },
      {
        heading: "Disclaimer, Limitation of Liability, and Termination",
        body: [
          'The software is provided "as is", without warranty of any kind, express or implied. To the maximum extent permitted by applicable law, the developers are not liable for indirect damages, data loss, or lost profits arising from use of or inability to use the software.',
          "Model output is algorithmically generated and may contain errors or bias; it should not be relied upon as the sole basis for professional medical, legal, or financial advice.",
          "If you breach this agreement, we may terminate your license. Upon termination you must cease using and delete the software; provisions that should survive by their nature (such as disclaimers and limitations of liability) remain in effect.",
        ],
      },
    ],
  },
};

export const PRIVACY_POLICY: { zh: LegalDoc; en: LegalDoc } = {
  zh: {
    title: "隐私政策",
    updatedAt: "2026-11-02",
    sections: [
      {
        heading: "我们收集什么",
        body: [
          "本软件不设中央服务器，不收集、不回传您的个人资料。您的设置、对话、文档、知识库、媒体文件与日志均保存在您设备的本地数据目录中。",
          "应用日志（logs/app.log）仅记录功能失败与运行状态等事件级信息，用于故障排查；密钥等敏感字段在写入前会被脱敏。",
        ],
      },
      {
        heading: "数据存储位置",
        body: [
          "全部数据保存在本地数据目录中（数据库、模型权重、媒体文件、日志等），不会自动上传到任何服务器。",
          "多媒体预览由仅监听本机回环地址（127.0.0.1）的本地服务提供，不对局域网或互联网开放。",
        ],
      },
      {
        heading: "云端数据处理",
        body: [
          "仅当您主动配置第三方云服务商（云模型、模型市场）或手动触发更新检查时，对应请求才会离开您的设备。",
          "此类请求的内容由您选择的服务商及其隐私政策决定；请在启用前阅读并自行评估其条款。",
          "您可以随时删除已配置的服务商信息；删除后，相关请求不再发生。",
        ],
      },
      {
        heading: "遥测与崩溃日志",
        body: [
          "可选遥测（匿名使用统计与崩溃报告）默认关闭；是否开启完全由您在设置中决定，关闭后不产生相应上报。",
          "所有已记录内容均可在设置或本地日志文件中查看，您可以随时清空。",
        ],
      },
      {
        heading: "第三方模型与服务",
        body: [
          "本地推理在本机运行，输入与输出不离开设备；模型权重的下载来源与许可证以模型页面的说明为准。",
          "使用云端模型时，您的提示词与上下文将由该服务商处理；建议避免提交敏感个人信息，或改用本地模型。",
        ],
      },
      {
        heading: "您的权利",
        body: [
          "您的本地数据可以随时通过设置中的导出与备份功能完整取出，格式可读，不设锁定。",
          "您可以随时在软件内清除数据，或直接删除本地数据目录以清除全部数据；卸载软件不会自动清除数据，请自行确认。",
        ],
      },
      {
        heading: "未成年人",
        body: [
          "本软件不主动收集任何用户信息，也不单独针对未成年人收集信息。",
          "未成年人应在监护人指导下使用本软件，本地数据的创建与删除由监护人负责管理。",
        ],
      },
      {
        heading: "条款更新",
        body: [
          "我们可能随版本更新调整本政策。更新后的文本会在应用内展示并标注更新日期；您继续使用即视为接受更新后的条款。",
          "实质性变更会在版本说明中提示，以便您在更新前了解差异。",
        ],
      },
    ],
  },
  en: {
    title: "Privacy Policy",
    updatedAt: "2026-11-02",
    sections: [
      {
        heading: "What We Collect",
        body: [
          "The software runs no central server and collects or transmits none of your personal data. Your settings, conversations, documents, knowledge bases, media files, and logs are all kept in the local data directory on your device.",
          "The application log (logs/app.log) records only event-level information such as feature failures and runtime state, for troubleshooting purposes. Secrets and other sensitive fields are redacted before being written.",
        ],
      },
      {
        heading: "Where Data Lives",
        body: [
          "All data lives in the local data directory (database, model weights, media, logs, and so on) and is never uploaded automatically to any server.",
          "Media previews are served by a local service that listens only on the loopback address (127.0.0.1) and is not exposed to your network or the internet.",
        ],
      },
      {
        heading: "Cloud Processing",
        body: [
          "Requests leave your device only when you actively configure a third-party cloud provider (cloud models, the model marketplace) or manually trigger an update check.",
          "The content of such requests is governed by the provider you choose and its privacy policy; please read and evaluate those terms before enabling it.",
          "You can remove a configured provider at any time; after removal, the corresponding requests stop happening.",
        ],
      },
      {
        heading: "Telemetry and Crash Logs",
        body: [
          "Optional telemetry (anonymous usage statistics and crash reports) is off by default. Whether to enable it is entirely your choice in Settings; no reports are produced while it is disabled.",
          "Everything that is recorded is visible in Settings or in the local log files, and you can clear it at any time.",
        ],
      },
      {
        heading: "Third-Party Models and Services",
        body: [
          "Local inference runs on your machine; inputs and outputs never leave the device. The download source and license of each model weight are stated on its model page.",
          "When you use a cloud model, your prompts and context are processed by that provider. Consider avoiding sensitive personal information, or switch to a local model instead.",
        ],
      },
      {
        heading: "Your Rights",
        body: [
          "Your local data can be fully exported at any time through the export and backup features in Settings, in readable formats, with no lock-in.",
          "You can clear data within the software at any time, or delete the local data directory to remove everything. Uninstalling does not automatically remove your data, so verify this yourself.",
        ],
      },
      {
        heading: "Minors",
        body: [
          "The software does not proactively collect any user information, and collects no information specifically about minors.",
          "Minors should use the software under a guardian's supervision, and the guardian is responsible for managing the creation and deletion of local data.",
        ],
      },
      {
        heading: "Changes to This Policy",
        body: [
          "We may adjust this policy with version updates. The updated text is shown in the app with a new date; continuing to use the software constitutes acceptance of the updated terms.",
          "Material changes are called out in the release notes so you can review the differences before updating.",
        ],
      },
    ],
  },
};
