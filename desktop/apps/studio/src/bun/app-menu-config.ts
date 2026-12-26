/**
 * 主窗口的原生应用菜单配置（纯函数，无 electrobun 依赖 —— 见 menu.ts）。
 *
 * 设计目标有两个、互相拉扯：
 * 1. 「无菜单栏」：不暴露任何业务菜单项；
 * 2. macOS 的 ⌘C / ⌘V / ⌘X / ⌘Z / ⌘A 是**原生 Edit 菜单项**（NSResponder
 *    selector）触发的，不是前端 keydown —— 菜单清成空数组后这些快捷键在
 *    webview 里全部失灵（选中会话文字按 ⌘C 复制不了、输入框 ⌘V 粘贴不了，
 *    2026-12-07 实测回归）。
 *
 * 折衷：darwin 安装标准双项菜单 —— 应用菜单（关于/退出）+ Edit 菜单（标准
 * 编辑角色映射到系统 selector，见 devkit menuRoles.ts，加速键显式写全）。
 * 角色项的显示文案由 macOS 按系统语言自动本地化；accelerator 语法支持
 * commandorcontrol / cmdorctrl / command / ctrl（见 libNativeWrapper.dylib）。
 * win32 / linux 维持空数组 —— Windows / Linux 上没有菜单栏也能靠 webview
 * 自身的按键处理完成编辑操作。
 */

/** 标准编辑角色 + 显式加速键。角色 → 系统 selector 的映射由 native 层完成。 */
const EDIT_SUBMENU = [
  { role: "undo", accelerator: "CommandOrControl+Z" },
  { role: "redo", accelerator: "Shift+CommandOrControl+Z" },
  { type: "separator" as const },
  { role: "cut", accelerator: "CommandOrControl+X" },
  { role: "copy", accelerator: "CommandOrControl+C" },
  { role: "paste", accelerator: "CommandOrControl+V" },
  { type: "separator" as const },
  { role: "selectAll", accelerator: "CommandOrControl+A" },
];

/** buildAppMenu 的选项。 */
export interface BuildAppMenuOptions {
  /**
   * Edit 菜单是否携带 ⌘C / ⌘V 等加速键（默认 true）。
   * 远控指挥端（command-screen）要把这些按键转发给被控端，而 macOS 原生菜单
   * accelerator 优先于 webview keydown —— 进入远控时必须临时摘掉加速键，
   * 否则按键被菜单吃掉、webview 收不到 keydown，转发就断了。菜单项本身保留。
   */
  editingShortcuts?: boolean;
}

/** 按平台构建应用菜单：darwin 带应用菜单 + Edit 子菜单，其余平台无菜单栏。 */
export const buildAppMenu = (
  platform: NodeJS.Platform,
  options?: BuildAppMenuOptions,
): unknown[] => {
  if (platform !== "darwin") return [];
  const editingShortcuts = options?.editingShortcuts ?? true;
  // macOS 约定：mainMenu 的第一个 item 显示为应用菜单（标题强制为应用名）。
  return [
    {
      label: "应用",
      submenu: [
        { role: "about" },
        { type: "separator" as const },
        { role: "quit" },
      ],
    },
    {
      label: "编辑",
      submenu: editingShortcuts
        ? EDIT_SUBMENU
        : EDIT_SUBMENU.map((item) =>
            "accelerator" in item ? { ...item, accelerator: undefined } : item,
          ),
    },
  ];
};
