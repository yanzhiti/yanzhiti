/**
 * FilePreview — OpenFileViewer 的 React 封装（容器优先，不打断业务页面）。
 *
 * 库：@open-file-viewer/react（核心 @open-file-viewer/core，MIT）。
 * 插件化覆盖 120+ 格式：Office(docx/xlsx/pptx)、PDF、图片、音视频、文本、
 * 压缩包、邮件、思维导图、OFD/XPS/EPUB、CAD(dxf/dwg/step/ifc…)、
 * 3D(gltf/glb/obj/stl/fbx…)、GIS(geojson/kml/shp…)。
 *
 * 接入方式（在任意页面/抽屉/弹窗里）：
 *   import { FilePreview } from "@/components/FilePreview";
 *   <FilePreview file={file} fileName={file.name} height="70vh" />
 * 其中 file 可为 File | Blob | string(URL) | ArrayBuffer。
 *
 * 注意：PDF 预览依赖 pdfjs-dist 的 worker，本文件以 Vite `?url` 方式引入。
 * 升级 pdfjs-dist 后若报 worker 路径错误，请核对 node_modules/pdfjs-dist/build 下的文件名。
 */
import { useMemo } from "react";
import { FileViewer } from "@open-file-viewer/react";
import {
  archivePlugin,
  assetPlugin,
  audioPlugin,
  cadPlugin,
  drawingPlugin,
  emailPlugin,
  epubPlugin,
  fallbackPlugin,
  gisPlugin,
  imagePlugin,
  model3dPlugin,
  officePlugin,
  ofdPlugin,
  pdfPlugin,
  textPlugin,
  videoPlugin,
  xmindPlugin,
  xpsPlugin,
  type PreviewFile,
  type PreviewFit,
  type PreviewPlugin,
  type PreviewSource,
  type PreviewTheme,
} from "@open-file-viewer/core";
import "@open-file-viewer/core/style.css";
import pdfWorkerSrc from "pdfjs-dist/build/pdf.worker.mjs?url";

export type FilePreviewSource = PreviewSource;

export interface FilePreviewProps {
  /** 待预览文件：File / Blob / URL 字符串 / ArrayBuffer */
  file: FilePreviewSource;
  /** 文件名（用于按扩展名挑选插件）；file 为 File 时可省略 */
  fileName?: string;
  mimeType?: string;
  width?: number | string;
  height?: number | string;
  /** 缩放适配方式；默认 contain。注意库不支持 CSS 的 fill/none */
  fit?: PreviewFit;
  theme?: PreviewTheme;
  toolbar?: boolean;
  className?: string;
  onLoad?: (file: PreviewFile) => void;
  onError?: (error: Error, file?: PreviewFile) => void;
}

/** 默认启用的插件集合（覆盖库自带全部格式）。复杂格式按库设计按需懒加载，不拖慢首屏。 */
export function buildDefaultPlugins(): PreviewPlugin[] {
  return [
    imagePlugin(),
    videoPlugin(),
    audioPlugin(),
    textPlugin(),
    pdfPlugin({ workerSrc: pdfWorkerSrc }),
    officePlugin(),
    archivePlugin(),
    emailPlugin(),
    drawingPlugin(),
    xmindPlugin(),
    epubPlugin(),
    xpsPlugin(),
    ofdPlugin(),
    cadPlugin(),
    model3dPlugin(),
    gisPlugin(),
    assetPlugin(),
    fallbackPlugin(),
  ];
}

export function FilePreview({
  file,
  fileName,
  mimeType,
  width = "100%",
  height = "70vh",
  fit = "contain",
  theme = "auto",
  toolbar = true,
  className,
  onLoad,
  onError,
}: FilePreviewProps) {
  const plugins = useMemo(() => buildDefaultPlugins(), []);

  const resolvedName =
    fileName ?? (typeof File !== "undefined" && file instanceof File ? file.name : undefined);

  return (
    <div className={className} style={{ width, height }}>
      <FileViewer
        file={file}
        fileName={resolvedName}
        mimeType={mimeType}
        width="100%"
        height="100%"
        fit={fit}
        theme={theme}
        toolbar={toolbar}
        plugins={plugins}
        onLoad={onLoad}
        onError={onError}
      />
    </div>
  );
}

export default FilePreview;
