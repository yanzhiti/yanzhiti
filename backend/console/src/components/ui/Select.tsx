import React, {
  useState,
  useRef,
  useEffect,
  Children,
  isValidElement,
} from "react";
import { createPortal } from "react-dom";
import styles from "./ui.module.less";

export interface SelectOption {
  value: string | number;
  label?: React.ReactNode;
  disabled?: boolean;
  [key: string]: any;
}

export interface BaseOptionType {
  label?: React.ReactNode;
  value?: string | number | null;
  disabled?: boolean;
  [key: string]: any;
}

export interface DefaultOptionType extends BaseOptionType {
  label: React.ReactNode;
  value: string | number;
}

export interface SelectProps {
  value?: string | number | null | Array<string | number>;
  defaultValue?: string | number | Array<string | number>;
  options?: SelectOption[];
  onChange?: (value: any) => void;
  mode?: "multiple" | "tags";
  placeholder?: string;
  disabled?: boolean;
  allowClear?: boolean;
  showSearch?: boolean;
  optionFilterProp?: string;
  filterOption?: (input: string, option: SelectOption) => boolean;
  onSearch?: (value: string) => void;
  onBlur?: (e?: any) => void;
  maxTagCount?: number | "responsive";
  maxCount?: number;
  loading?: boolean;
  notFoundContent?: React.ReactNode;
  optionRender?: (option: SelectOption) => React.ReactNode;
  size?: "small" | "middle" | "large";
  style?: React.CSSProperties;
  className?: string;
  suffixIcon?: React.ReactNode;
  popupClassName?: string;
  onOpenChange?: (open: boolean) => void;
  popupRender?: (menu: React.ReactNode) => React.ReactNode;
  optionLabelProp?: string;
  classNames?: { popup?: { root?: string }; root?: string };
  listHeight?: number;
  dropdownMatchSelectWidth?: boolean | number;
  tagRender?: (props: { label: React.ReactNode; value: any; onClose: () => void }) => React.ReactNode;
  placement?: "bottomLeft" | "bottomRight" | "topLeft" | "topRight";
  getPopupContainer?: (triggerNode: HTMLElement) => HTMLElement;
  bordered?: boolean;
  hidden?: boolean;
  labelInValue?: boolean;
  virtual?: boolean;
  tokenSeparators?: string[];
  open?: boolean;
  onClear?: () => void;
  onDropdownVisibleChange?: (open: boolean) => void;
  "aria-label"?: string;
  children?: React.ReactNode;
}

export const Select: React.FC<SelectProps> & {
  Option: React.FC<SelectOptionProps>;
} = ({
  value,
  defaultValue,
  options,
  onChange,
  mode,
  placeholder = "请选择",
  disabled = false,
  allowClear = false,
  showSearch = false,
  optionFilterProp = "label",
  filterOption,
  onSearch,
  maxTagCount,
  maxCount,
  loading = false,
  notFoundContent = "无匹配数据",
  optionRender,
  style,
  className,
  suffixIcon,
  onOpenChange,
  popupRender,
  children,
}) => {
  const normalizedOptions = options ?? extractOptions(children);
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const innerRef = useRef<HTMLDivElement>(null);
  const popupRef = useRef<HTMLDivElement>(null);
  const [popupPos, setPopupPos] = useState<{ top: number; left: number; width: number }>({ top: 0, left: 0, width: 0 });

  const isMultiple = mode === "multiple" || mode === "tags";
  const isControlled = value !== undefined;
  const [innerValue, setInnerValue] = useState<any>(
    defaultValue !== undefined ? defaultValue : isMultiple ? [] : undefined
  );
  const currentValue = isControlled ? value : innerValue;

  /* 计算弹出层在body中的fixed定位坐标 — 含视口边界flip */
  const POPUP_MAX_HEIGHT = 256;
  const updatePopupPos = () => {
    if (!innerRef.current) return;
    const rect = innerRef.current.getBoundingClientRect();
    const gap = 4;
    const spaceBelow = window.innerHeight - rect.bottom - gap;
    const spaceAbove = rect.top - gap;
    /* 如果下方空间不足且上方空间更大，则向上展开 */
    const flipUp = spaceBelow < POPUP_MAX_HEIGHT && spaceAbove > spaceBelow;
    setPopupPos({
      top: flipUp ? rect.top - POPUP_MAX_HEIGHT - gap : rect.bottom + gap,
      left: rect.left,
      width: rect.width,
    });
  };

  useEffect(() => {
    if (open) updatePopupPos();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onScroll = () => updatePopupPos();
    const onResize = () => updatePopupPos();
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", onResize);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const handler = (e: MouseEvent) => {
      /* 点击弹出层内部不关闭 */
      const inTrigger = innerRef.current?.contains(e.target as Node);
      const inPopup = popupRef.current?.contains(e.target as Node);
      if (!inTrigger && !inPopup) {
        setOpen(false);
        onOpenChange?.(false);
      }
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [open, onOpenChange]);

  const handleToggle = () => {
    if (disabled) return;
    const next = !open;
    setOpen(next);
    onOpenChange?.(next);
  };

  const getLabel = (val: any): React.ReactNode => {
    const opt = normalizedOptions.find((o) => o.value === val);
    return opt?.label ?? val;
  };

  const handleSelect = (opt: SelectOption) => {
    if (opt.disabled) return;
    if (isMultiple) {
      const arr = Array.isArray(currentValue) ? [...currentValue] : [];
      const idx = arr.indexOf(opt.value);
      if (idx >= 0) arr.splice(idx, 1);
      else if (!maxCount || arr.length < maxCount) arr.push(opt.value);
      if (!isControlled) setInnerValue(arr);
      onChange?.(arr);
    } else {
      if (!isControlled) setInnerValue(opt.value);
      onChange?.(opt.value);
      setOpen(false);
      onOpenChange?.(false);
    }
  };

  const handleClear = () => {
    const empty = isMultiple ? [] : undefined;
    if (!isControlled) setInnerValue(empty);
    onChange?.(empty);
  };

  const filtered =
    showSearch && search
      ? normalizedOptions.filter((o) =>
          filterOption
            ? filterOption(search, o)
            : String(o[optionFilterProp] ?? o.label ?? "")
                .toLowerCase()
                .includes(search.toLowerCase())
        )
      : normalizedOptions;

  const renderTags = () => {
    if (!isMultiple || !Array.isArray(currentValue)) return null;
    let tags = currentValue;
    if (maxTagCount === "responsive") tags = tags.slice(0, 3);
    else if (typeof maxTagCount === "number") tags = tags.slice(0, maxTagCount);
    return (
      <span className={styles.selectTags}>
        {tags.map((v) => (
          <span key={v} className={styles.selectTag}>
            {getLabel(v)}
            <span
              className={styles.selectTagClose}
              onClick={(e: any) => {
                e.stopPropagation();
                handleSelect({ value: v } as SelectOption);
              }}
            >
              ×
            </span>
          </span>
        ))}
        {maxTagCount &&
          Array.isArray(currentValue) &&
          currentValue.length > (typeof maxTagCount === "number" ? maxTagCount : 3) && (
            <span className={styles.selectTag}>+{currentValue.length - (typeof maxTagCount === "number" ? maxTagCount : 3)}</span>
          )}
      </span>
    );
  };

  const menu = (
    <div className={styles.selectDropdown}>
      {loading ? (
        <div className={styles.selectEmpty}>加载中…</div>
      ) : filtered.length === 0 ? (
        <div className={styles.selectEmpty}>{notFoundContent}</div>
      ) : (
        filtered.map((opt) => (
          <div
            key={opt.value}
            className={[
              styles.selectOption,
              currentValue === opt.value ||
              (Array.isArray(currentValue) && currentValue.includes(opt.value))
                ? styles.selectOptionSelected
                : "",
              opt.disabled ? styles.selectOptionDisabled : "",
            ]
              .filter(Boolean)
              .join(" ")}
            onClick={() => handleSelect(opt)}
          >
            {optionRender ? optionRender(opt) : opt.label ?? opt.value}
          </div>
        ))
      )}
    </div>
  );

  const display = isMultiple
    ? renderTags()
    : currentValue !== undefined && currentValue !== ""
    ? getLabel(currentValue)
    : <span className={styles.selectPlaceholder}>{placeholder}</span>;

  return (
    <div
      ref={innerRef}
      className={[styles.selectWrap, disabled ? styles.selectDisabled : "", className ?? ""].filter(Boolean).join(" ")}
      style={style}
    >
      <div
        className={styles.selectSelector}
        role="combobox"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-disabled={disabled}
        onClick={handleToggle}
      >
        <span className={styles.selectValue}>{display}</span>
        <span className={styles.selectIcons}>
          {allowClear && currentValue !== undefined && currentValue !== "" && !isMultiple && (
            <span className={styles.selectClear} onClick={(e: any) => { e.stopPropagation(); handleClear(); }}>
              ×
            </span>
          )}
          <span className={styles.selectArrow}>{suffixIcon ?? "▾"}</span>
        </span>
      </div>
      {open && createPortal(
        <div
          ref={popupRef}
          className={styles.selectPopup}
          style={{
            position: "fixed",
            top: popupPos.top,
            left: popupPos.left,
            width: popupPos.width,
            zIndex: 1050,
          }}
        >
          {showSearch && (
            <div className={styles.selectSearchBox}>
              <input
                className={styles.selectSearchInput}
                autoFocus
                value={search}
                placeholder="搜索"
                onChange={(e: any) => {
                  setSearch(e.target.value);
                  onSearch?.(e.target.value);
                }}
              />
            </div>
          )}
          {popupRender ? popupRender(menu) : menu}
        </div>,
        document.body,
      )}
    </div>
  );
};

Select.displayName = "YanzhitiSelect";

/* ── Select.Option ── */
export interface SelectOptionProps {
  value: string | number;
  label?: React.ReactNode;
  disabled?: boolean;
  children?: React.ReactNode;
}

export const Option: React.FC<SelectOptionProps> = () => null;
Option.displayName = "YanzhitiSelectOption";

Select.Option = Option;

/* ── 从 Select.Option children 提取 options ── */
function extractOptions(children: React.ReactNode): SelectOption[] {
  const result: SelectOption[] = [];
  Children.forEach(children, (child) => {
    if (isValidElement(child) && child.type === Option) {
      const props = child.props as SelectOptionProps;
      result.push({
        value: props.value,
        label: props.label ?? props.children,
        disabled: props.disabled,
      });
    }
  });
  return result;
}

// 收集 children 供 extractOptions 使用（在组件内通过 Select.Option 提取）
// 已在组件内通过 props.children 传入，此处删除无效残留行
