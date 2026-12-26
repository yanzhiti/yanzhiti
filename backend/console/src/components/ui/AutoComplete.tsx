import React, { useRef, useState, useEffect } from "react";
import { createPortal } from "react-dom";
import styles from "./ui.module.less";

export interface AutoCompleteProps {
  value?: string;
  defaultValue?: string;
  options?: Array<{ value: string; label?: React.ReactNode }>;
  placeholder?: string;
  disabled?: boolean;
  allowClear?: boolean;
  onChange?: (value: string) => void;
  onSelect?: (value: string) => void;
  filterOption?: boolean | ((input: string, option: { value: string }) => boolean);
  children?: React.ReactNode;
  notFoundContent?: React.ReactNode;
  className?: string;
  style?: React.CSSProperties;
}

export const AutoComplete: React.FC<AutoCompleteProps> = ({
  value,
  defaultValue,
  options = [],
  placeholder,
  disabled,
  onChange,
  onSelect,
  filterOption = true,
  children,
  notFoundContent: _notFoundContent,
  className,
  style,
}) => {
  const isControlled = value !== undefined;
  const [inner, setInner] = React.useState(defaultValue ?? "");
  const current = isControlled ? value! : inner;
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const dropdownRef = useRef<HTMLUListElement>(null);
  const [dropPos, setDropPos] = useState<{ top: number; left: number; width: number }>({ top: 0, left: 0, width: 0 });

  // 兼容 antd：children 作为选项（Option 子组件）
  const childOptions: Array<{ value: string; label?: React.ReactNode }> = [];
  React.Children.forEach(children, (child) => {
    if (React.isValidElement(child)) {
      const props = child.props as any;
      childOptions.push({ value: props.value, label: props.children ?? props.value });
    }
  });
  const allOptions = [...options, ...childOptions];

  const filtered = allOptions.filter((o) => {
    if (filterOption === false) return true;
    if (typeof filterOption === "function") return filterOption(current, o);
    return o.value.toLowerCase().includes(current.toLowerCase());
  });

  const updateDropPos = () => {
    if (!ref.current) return;
    const rect = ref.current.getBoundingClientRect();
    const gap = 4;
    const DROP_MAX_H = 256;
    const spaceBelow = window.innerHeight - rect.bottom - gap;
    const spaceAbove = rect.top - gap;
    const flipUp = spaceBelow < DROP_MAX_H && spaceAbove > spaceBelow;
    setDropPos({
      top: flipUp ? rect.top - DROP_MAX_H - gap : rect.bottom + gap,
      left: rect.left,
      width: rect.width,
    });
  };

  useEffect(() => {
    if (open) updateDropPos();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onScroll = () => updateDropPos();
    const onResize = () => updateDropPos();
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", onResize);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      const inTrigger = ref.current?.contains(e.target as Node);
      const inDropdown = dropdownRef.current?.contains(e.target as Node);
      if (!inTrigger && !inDropdown) setOpen(false);
    };
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, [open]);

  const update = (v: string) => {
    if (!isControlled) setInner(v);
    onChange?.(v);
  };

  return (
    <div ref={ref} className={[styles.autoComplete, className ?? ""].join(" ")} style={style}>
      <input
        className={styles.autoCompleteInput}
        value={current}
        placeholder={placeholder}
        disabled={disabled}
        onChange={(e: any) => { update(e.target.value); setOpen(true); }}
        onFocus={() => setOpen(true)}
      />
      {open && filtered.length > 0 && createPortal(
        <ul
          ref={dropdownRef}
          className={styles.autoCompleteDropdown}
          style={{ position: "fixed", top: dropPos.top, left: dropPos.left, width: dropPos.width, zIndex: 1050 }}
        >
          {filtered.map((o) => (
            <li
              key={o.value}
              className={styles.autoCompleteOption}
              onClick={() => { update(o.value); setOpen(false); onSelect?.(o.value); }}
            >
              {o.label ?? o.value}
            </li>
          ))}
        </ul>,
        document.body,
      )}
    </div>
  );
};
