import { useEffect, useState } from "react";
import styles from "./index.module.less";

type MermaidApi = (typeof import("mermaid"))["default"];

let mermaidPromise: Promise<MermaidApi> | null = null;
let idCounter = 0;

/**
 * 按需加载 mermaid。
 *
 * mermaid 连同 katex / cytoscape / @mermaid-js/parser 等子依赖约 3.6MB，
 * 原先是静态 import，会被打进首屏 chunk。改为动态 import 后，
 * 只有在消息里真的出现 mermaid 代码块时才会拉取这个 chunk。
 */
function loadMermaid(): Promise<MermaidApi> {
  if (!mermaidPromise) {
    mermaidPromise = import("mermaid").then((mod) => {
      const mermaid = mod.default;
      mermaid.initialize({
        startOnLoad: false,
        theme: "neutral",
        securityLevel: "loose",
      });
      return mermaid;
    });
  }
  return mermaidPromise;
}

interface MermaidCodeBlockProps {
  chart: string;
}

export function MermaidCodeBlock({ chart }: MermaidCodeBlockProps) {
  const trimmedChart = chart.trim();
  const [svg, setSvg] = useState<string>("");
  const [error, setError] = useState<string>("");
  const [isRendering, setIsRendering] = useState<boolean>(!!trimmedChart);

  useEffect(() => {
    if (!trimmedChart) {
      setSvg("");
      setError("");
      setIsRendering(false);
      return;
    }

    let cancelled = false;
    const id = `mermaid-${Date.now()}-${idCounter++}`;
    setSvg("");
    setError("");
    setIsRendering(true);

    loadMermaid()
      .then((mermaid) => {
        if (cancelled) return;
        return mermaid.render(id, trimmedChart).then(({ svg: rendered }) => {
          if (cancelled) return;
          setSvg(rendered);
          setError("");
          setIsRendering(false);
        });
      })
      .catch((renderError) => {
        if (cancelled) return;
        setError(String(renderError));
        setSvg("");
        setIsRendering(false);
        const orphan = document.getElementById("d" + id);
        orphan?.remove();
      });

    return () => {
      cancelled = true;
    };
  }, [trimmedChart]);

  if (error) {
    return (
      <pre className={styles.mermaidError}>
        <code>{chart}</code>
      </pre>
    );
  }

  return (
    <div
      className={`${styles.mermaidDiagram}${
        isRendering ? ` ${styles.isLoading}` : ""
      }`}
    >
      {isRendering ? (
        <div className={styles.placeholder} aria-hidden="true">
          Loading diagram…
        </div>
      ) : null}
      {svg ? (
        <div
          className={styles.content}
          dangerouslySetInnerHTML={{ __html: svg }}
        />
      ) : null}
    </div>
  );
}
