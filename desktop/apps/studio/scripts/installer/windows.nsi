; YANZHITI DESK — Windows NSIS 图形安装器
; 替代 electrobun 自带的控制台解包 Setup：
;   ✅ 中文图形界面（欢迎页 → 安装进度 → 完成页）
;   ✅ 完成页「立即运行 YANZHITI DESK」勾选框
;   ✅ 桌面 + 开始菜单快捷方式
;   ✅ 控制面板「应用和功能」卸载注册（HKCU，无需管理员）
;   ✅ 卸载保留用户数据（数据库/模型/设置），只删程序本体
;
; 编译（参数化，路径可绝对可相对）：
;   makensis -V2 ^
;     -DIDENTIFIER=com.xze.yanzhitidesk -DCHANNEL=stable -DVERSION=0.0.10 ^
;     -DPAYLOAD="...\build\stable-win-x64\payload-extract\YANZHITI" ^
;     -DOUTFILE="...\build\stable-win-x64\YANZHITI-Setup.exe" ^
;     scripts\installer\windows.nsi
;
; 注意：本文件必须保存为 UTF-8 **带 BOM**，否则中文串在非 UTF-8 代码页下编译成乱码。

Unicode true
ManifestDPIAware true
SetCompressor /SOLID lzma

!ifndef IDENTIFIER
  !define IDENTIFIER "com.xze.yanzhitidesk"
!endif
!ifndef CHANNEL
  !define CHANNEL "stable"
!endif
!ifndef VERSION
  !define VERSION "0.0.10"
!endif
!ifndef PAYLOAD
  !error "必须用 -DPAYLOAD=<解包后的载荷目录> 编译"
!endif
!ifndef OUTFILE
  !define OUTFILE "..\..\build\stable-win-x64\YANZHITI-Setup.exe"
!endif

!define APP_NAME      "YANZHITI DESK"
; 短名 = Electrobun app.name（ustar 100 字节路径预算约束，见 brand.ts）。
; 桌面快捷方式必须用短名：Electrobun 更新器每次更新后都会用 version.json 的
; name 重建 $DESKTOP\YANZHITI.lnk —— NSIS 若用完整名就会与之并存出现 2 个。
!define SHORT_NAME    "YANZHITI"
!define PUBLISHER     "XINGZIER"
; 安装目录与 electrobun 自带 Setup 完全一致：
; %LOCALAPPDATA%\<identifier>\<channel>\app —— 保证应用内更新器路径兼容
!define INSTALL_ROOT  "$LOCALAPPDATA\${IDENTIFIER}\${CHANNEL}"
!define REG_UNINST    "Software\Microsoft\Windows\CurrentVersion\Uninstall\${IDENTIFIER}"
; 卸载器放在 app\ 之外（channel 根目录），避免被应用内更新整体替换掉
!define UNINST_EXE    "${INSTALL_ROOT}\Uninstall ${APP_NAME}.exe"

!include "MUI2.nsh"
!include "LogicLib.nsh"

; ── WebView2 Runtime 检测宏 ──────────────────────────────────────────────
; Electrobun 的窗口宿主（bin\bun.exe）在 Windows 上用 WebView2 Runtime 渲染
; webview。Win10 部分版本 / Windows Server / 干净 LTSC 没有预装它（装了 Edge
; 浏览器 ≠ 有 WebView2），窗口照样出来但内容全白，且只有 app.log 里有 ERROR，
; 用户毫无感知。对策：安装期就补齐（随包官方 bootstrapper 静默装）；
; 装不上（拒绝 UAC / 断网）→ 应用启动自检兜底弹原生对话框（webview2-runtime.ts）。
; 检测依据（微软口径）：三处注册表任一命中（pv 非空且非占位 0.0.0.0）即已装。
!define WEBVIEW2_CLIENT "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"

!macro WebView2RegCheck ROOT SUBKEY
  ReadRegStr $R0 ${ROOT} "${SUBKEY}" "pv"
  ${If} $R0 != ""
  ${AndIf} $R0 != "0.0.0.0"
    StrCpy $R3 "1"
  ${EndIf}
!macroend

Name "${APP_NAME} ${VERSION}"
OutFile "${OUTFILE}"

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName"     "${APP_NAME}"
VIAddVersionKey "FileDescription" "${APP_NAME} 安装程序"
VIAddVersionKey "FileVersion"     "${VERSION}"
VIAddVersionKey "ProductVersion"  "${VERSION}"
VIAddVersionKey "LegalCopyright"  "© 2026 深圳市行自迩科技有限公司 (XINGZIER). 保留所有权利。"
VIAddVersionKey "CompanyName"     "${PUBLISHER}"

; ---- 图标（载荷自带应用图标）----
!define MUI_ICON   "${PAYLOAD}\Resources\app.ico"
!define MUI_UNICON "${PAYLOAD}\Resources\app.ico"

; ---- 完成页：一键运行 ----
!define MUI_FINISHPAGE_RUN        "$INSTDIR\bin\launcher.exe"
!define MUI_FINISHPAGE_RUN_TEXT   "立即运行 ${APP_NAME}"
!define MUI_FINISHPAGE_TITLE      "${APP_NAME} 安装完成"
!define MUI_FINISHPAGE_TEXT       "${APP_NAME} 已成功安装到你的电脑。$\r$\n$\r$\n桌面和开始菜单已创建快捷方式，点「完成」即可开始使用。"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "SimpChinese"
!insertmacro MUI_LANGUAGE "English"

RequestExecutionLevel user
ShowInstDetails show
ShowUnInstDetails show
InstallDir "${INSTALL_ROOT}\app"
BrandingText "${APP_NAME} ${VERSION} — ${PUBLISHER}"

; ===== 安装 =====
Section "Install"
  SetDetailsPrint both
  DetailPrint "正在关闭正在运行的 ${APP_NAME} ..."
  nsExec::Exec 'taskkill /IM launcher.exe /F'
  Pop $0
  Sleep 400

  DetailPrint "正在安装程序文件（约 250MB，请稍候）..."
  SetOutPath "$INSTDIR"
  File /r "${PAYLOAD}\*.*"

  ; ── WebView2 Runtime 检测 + 静默安装（缺失机器上白屏的直接预防）────────
  ; 放在文件复制之后：随包 bootstrapper 已落在 $INSTDIR\Resources\ 下。
  StrCpy $R3 "0"
  !insertmacro WebView2RegCheck HKLM "SOFTWARE\Microsoft\EdgeUpdate\Clients\${WEBVIEW2_CLIENT}"
  !insertmacro WebView2RegCheck HKLM "SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\${WEBVIEW2_CLIENT}"
  !insertmacro WebView2RegCheck HKCU "SOFTWARE\Microsoft\EdgeUpdate\Clients\${WEBVIEW2_CLIENT}"
  ${If} $R3 == "0"
    DetailPrint "未检测到 WebView2 运行时，正在安装（约 1-2 分钟，请在弹出的权限确认中选择「是」）..."
    ${If} ${FileExists} "$INSTDIR\Resources\MicrosoftEdgeWebview2Setup.exe"
      ; /silent 只静默安装界面；UAC 由 bootstrapper 内部触发（asInvoker 提权链）。
      ; nsExec 会等 bootstrapper 退出，安装完成才继续 —— 装完即能用。
      nsExec::Exec '"$INSTDIR\Resources\MicrosoftEdgeWebview2Setup.exe" /silent /install'
      Pop $0
      StrCpy $R3 "0"
      !insertmacro WebView2RegCheck HKLM "SOFTWARE\Microsoft\EdgeUpdate\Clients\${WEBVIEW2_CLIENT}"
      !insertmacro WebView2RegCheck HKLM "SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\${WEBVIEW2_CLIENT}"
      !insertmacro WebView2RegCheck HKCU "SOFTWARE\Microsoft\EdgeUpdate\Clients\${WEBVIEW2_CLIENT}"
      ${If} $R3 == "1"
        DetailPrint "WebView2 运行时安装完成。"
      ${Else}
        DetailPrint "警告：WebView2 自动安装未成功（退出码 $0，可能拒绝了权限确认或网络不可用）。应用首次启动时会再弹窗引导。"
      ${EndIf}
    ${Else}
      DetailPrint "警告：安装包未内嵌 WebView2 引导程序（构建机离线跳过下载）。应用首次启动时会再弹窗引导。"
    ${EndIf}
  ${Else}
    DetailPrint "WebView2 运行时已存在。"
  ${EndIf}

  ; 卸载器
  WriteUninstaller "${UNINST_EXE}"

  ; ── 任务栏名字的关键（别删这段注释，也别删下面的盖章调用）──────────
  ; Windows 任务栏按钮的**名字**来自「带同名 AppUserModelID 属性的快捷方式」，
  ; 不是 exe 文件名 / VERSIONINFO / 注册表 DisplayName。窗口宿主是
  ; `bin\bun.exe`，快捷方式没 AUMID 属性时任务栏会显示 **"Bun"**。
  ; 改 ProductName/FileDescription 对此无效 —— 已实测证伪过一次。
  ;
  ; NSIS 的 CreateShortcut 无法写 `System.AppUserModel.ID` 属性（那是 .lnk
  ; ExtraData 段里的 PropertyStore）。所以这里**保持 launcher.exe 目标不变**，
  ; 创建完快捷方式后立刻调用随包 helper 盖章（见下方「写入任务栏应用身份」）。
  ; 实测：.lnk 里只要有正确的 AUMID 属性，目标指 launcher.exe 一样显示
  ; "YANZHITI"，不需要改成 bun.exe（改了反而绕过官方监督器）。
  ;
  ; 三个触发点共用 src/bun/shortcut-aumid.ts 这一份字节实现，杜绝逻辑漂移：
  ;   1. 安装期：Resources\stamp-shortcuts.js（本文件下方）→ 源头即正确；
  ;   2. 启动期：主进程 ensureTaskbarShortcutIdentity()（窗口创建之前）；
  ;   3. 运行期：startTaskbarIdentityWatch() 每 2 分钟复检，
  ;      兜住 Electrobun 更新器在应用运行期间重建 $DESKTOP\YANZHITI.lnk。
  ; 一致性由 scripts/verify-brand-identity.ts 在 CI / 发布前校验；
  ; 任何一处被删掉，门禁都会让构建失败，而不是等用户截图发现。
  ; 注：shell 会缓存 AUMID → 显示名的解析结果；极端情况下首次安装后若仍显示
  ; 旧名字，重启一次应用（或注销重登）即可刷新。

  ; 桌面快捷方式 —— 用短名：与 Electrobun 更新器同名，更新后覆盖不重复
  DetailPrint "创建桌面快捷方式..."
  CreateShortcut "$DESKTOP\${SHORT_NAME}.lnk" "$INSTDIR\bin\launcher.exe"

  ; 开始菜单程序组（保留完整品牌名）
  DetailPrint "创建开始菜单快捷方式..."
  CreateDirectory "$SMPROGRAMS\${APP_NAME}"
  CreateShortcut "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk" "$INSTDIR\bin\launcher.exe"
  CreateShortcut "$SMPROGRAMS\${APP_NAME}\卸载 ${APP_NAME}.lnk" "${UNINST_EXE}"
  ; 清理：旧版 NSIS(≤0.1.5) 创建的完整名桌面 lnk + Electrobun 散装开始菜单 lnk
  Delete "$DESKTOP\${APP_NAME}.lnk"
  Delete "$SMPROGRAMS\${SHORT_NAME}.lnk"

  ; ── 写入任务栏应用身份（安装期盖章，装完即为 YANZHITI）──────────────
  ; helper 由 scripts/build-installer.mjs 用 bun build 打进 Resources\，
  ; 不依赖外部 PowerShell / COM / 网络；失败只警告，运行时自愈仍会兜底。
  DetailPrint "写入任务栏应用身份 (${IDENTIFIER}) ..."
  nsExec::ExecToLog '"$INSTDIR\bin\bun.exe" "$INSTDIR\Resources\stamp-shortcuts.js"'
  Pop $0
  StrCmp $0 0 +2
  DetailPrint "警告：安装期写入 AUMID 未成功（退出码 $0），应用启动时会自动补写。"

  ; 控制面板「应用和功能」注册
  DetailPrint "注册卸载信息..."
  WriteRegStr   HKCU "${REG_UNINST}" "DisplayName"          "${APP_NAME}"
  WriteRegStr   HKCU "${REG_UNINST}" "DisplayVersion"       "${VERSION}"
  WriteRegStr   HKCU "${REG_UNINST}" "Publisher"            "${PUBLISHER}"
  WriteRegStr   HKCU "${REG_UNINST}" "DisplayIcon"          "$INSTDIR\bin\launcher.exe"
  WriteRegStr   HKCU "${REG_UNINST}" "InstallLocation"      "$INSTDIR"
  WriteRegStr   HKCU "${REG_UNINST}" "UninstallString"      '"${UNINST_EXE}"'
  WriteRegStr   HKCU "${REG_UNINST}" "QuietUninstallString" '"${UNINST_EXE}" /S'
  WriteRegDWORD HKCU "${REG_UNINST}" "NoModify" 1
  WriteRegDWORD HKCU "${REG_UNINST}" "NoRepair" 1
  WriteRegDWORD HKCU "${REG_UNINST}" "EstimatedSize" 257000

  ; 清理 Electrobun 原生 Setup / 更新器写入的卸载注册项
  ; （key = <identifier>.<channel>，DisplayName "YANZHITI"）——
  ; 避免控制面板「应用和功能」里出现 2 个 YANZHITI 入口。
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${IDENTIFIER}.${CHANNEL}"

  DetailPrint "安装完成。"
SectionEnd

; ===== 卸载 =====
; 注意：只删程序本体（app\）与快捷方式/注册表；
; 用户数据（数据库、模型、备份等同级其他子目录）一律保留。
Section "Uninstall"
  DetailPrint "正在移除 ${APP_NAME} ..."
  nsExec::Exec 'taskkill /IM launcher.exe /F'
  Pop $0
  Sleep 400

  Delete "$DESKTOP\${SHORT_NAME}.lnk"
  Delete "$DESKTOP\${APP_NAME}.lnk"
  Delete "$SMPROGRAMS\${SHORT_NAME}.lnk"
  Delete "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk"
  Delete "$SMPROGRAMS\${APP_NAME}\卸载 ${APP_NAME}.lnk"
  RMDir  "$SMPROGRAMS\${APP_NAME}"

  RMDir /r "$INSTDIR"                 ; app\ 程序本体
  Delete "${UNINST_EXE}"
  RMDir  "${INSTALL_ROOT}"            ; 仅当目录为空时移除（有用户数据则保留）

  DeleteRegKey HKCU "${REG_UNINST}"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${IDENTIFIER}.${CHANNEL}"
  DetailPrint "卸载完成。你的数据（对话记录、模型等）已保留。"
SectionEnd
