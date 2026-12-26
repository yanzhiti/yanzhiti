import React from "react";
import styles from "./ui.module.less";

// ── FormInstance ───────────────────────────────────────────────────────────
export interface FormInstance<Values = any> {
  getFieldValue: (name: string | number | (string | number)[]) => any;
  getFieldsValue: (nameList?: (string | number)[]) => Values;
  setFieldValue: (name: string | number | (string | number)[], value: any) => void;
  setFieldsValue: (values: Record<string, any>) => void;
  validateFields: (nameList?: (string | number)[]) => Promise<Values>;
  resetFields: (nameList?: (string | number)[]) => void;
  getFieldError: (name: string | number | (string | number)[]) => string[];
  getFieldsError: (nameList?: (string | number | (string | number)[])[]) => Array<{ name: string; errors: string[] }>;
  setFields: (fields: Array<{ name: string | number | (string | number)[]; errors?: string[]; value?: any }>) => void;
  scrollToField: (name: string | number | (string | number)[], options?: any) => void;
  focusField: (name: string | number | (string | number)[]) => void;
  getFieldInstance: (name: string | number | (string | number)[]) => any;
  isFieldsTouched: (nameList?: (string | number | (string | number)[])[]) => boolean;
  isFieldTouched: (name: string | number | (string | number)[]) => boolean;
  submit: () => void;
}

/** 兼容 antd：在上下文中获取当前 form 实例 */
export function useFormInstance(): FormInstance {
  const ctx = React.useContext(FormContext);
  return ctx ? ctx.instance : ({} as FormInstance);
}

/** 兼容 antd：监听字段值变化 */
export function useWatch(
  namePath: string | number | (string | number)[],
  form?: FormInstance,
): any {
  const [val, setVal] = React.useState(() =>
    form ? form.getFieldValue(namePath) : undefined,
  );
  React.useEffect(() => {
    if (form) setVal(form.getFieldValue(namePath));
  });
  return val;
}

interface Store {
  values: Record<string, any>;
  errors: Record<string, string[]>;
}

const FormContext = React.createContext<{
  store: React.MutableRefObject<Store>;
  instance: FormInstance;
  layout: string;
  labelCol?: { span: number };
  wrapperCol?: { span: number };
  initialValues: Record<string, any>;
  registerField: (name: string | number | (string | number)[], rules: any[]) => void;
  rulesMap: React.MutableRefObject<Map<string, any[]>>;
  onFinish?: (values: any) => void;
  onFinishFailed?: (info: { values: any; errorFields: any[] }) => void;
} | null>(null);

function normalizeName(name: string | number | (string | number)[]): string {
  return Array.isArray(name) ? name.join(".") : String(name);
}

function getNested(obj: any, path: (string | number)[]): any {
  return path.reduce((acc: any, k: any) => (acc == null ? undefined : acc[k]), obj);
}
function setNested(obj: any, path: (string | number)[], value: any): any {
  if (path.length === 1) {
    return { ...obj, [path[0]]: value };
  }
  const [head, ...rest] = path;
  return { ...obj, [head]: setNested(obj[head] ?? {}, rest, value) };
}

// ── useForm ────────────────────────────────────────────────────────────────
export function useForm<Values = any>(): [FormInstance<Values>] {
  const store = React.useRef<Store>({ values: {}, errors: {} });
  const rulesMap = React.useRef<Map<string, any[]>>(new Map());
  const instanceRef = React.useRef<FormInstance<Values>>(null as any);

  if (!instanceRef.current) {
    instanceRef.current = {
      getFieldValue: (name) => getNested(store.current.values, normalizePath(name)),
      getFieldsValue: () => store.current.values as Values,
      setFieldValue: (name: any, value: any) => {
        store.current.values = setNested(store.current.values, normalizePath(name), value);
      },
      setFieldsValue: (values) => {
        store.current.values = { ...store.current.values, ...values };
      },
      validateFields: async () => {
        const errs: any[] = [];
        rulesMap.current.forEach((rules: any, key: any) => {
          const v = getNested(store.current.values, key.split("."));
          for (const r of rules) {
            if (r.required && (v === undefined || v === "" || v === null)) {
              store.current.errors[key] = [r.message ?? "必填"];
              errs.push({ name: key.split("."), errors: [r.message ?? "必填"] });
              break;
            }
            if (r.pattern && !r.pattern.test(String(v ?? ""))) {
              store.current.errors[key] = [r.message ?? "格式错误"];
              errs.push({ name: key.split("."), errors: [r.message ?? "格式错误"] });
              break;
            }
            if (r.validator && typeof r.validator === "function") {
              const res = r.validator("", v);
              if (res === false || (res && res.then)) {
                store.current.errors[key] = [r.message ?? "校验失败"];
                errs.push({ name: key.split("."), errors: [r.message ?? "校验失败"] });
                break;
              }
            }
          }
        });
        if (errs.length) throw errs;
        return store.current.values as Values;
      },
      resetFields: () => {
        store.current.values = {};
        store.current.errors = {};
      },
      getFieldError: (name) => store.current.errors[normalizeName(name)] ?? [],
      getFieldsError: (nameList) => {
        const errs: Array<{ name: string; errors: string[] }> = [];
        Object.entries(store.current.errors).forEach(([k, v]) => {
          if (!nameList || nameList.some((n) => normalizeName(n) === k)) {
            errs.push({ name: k, errors: v });
          }
        });
        return errs;
      },
      setFields: (fields) => {
        fields.forEach((f) => {
          const key = normalizeName(f.name);
          if (f.value !== undefined) store.current.values = setNested(store.current.values, normalizePath(f.name), f.value);
          if (f.errors) store.current.errors[key] = f.errors;
        });
      },
      scrollToField: () => {},
      focusField: () => {},
      getFieldInstance: () => null,
      isFieldsTouched: () => false,
      isFieldTouched: () => false,
      submit: () => {},
    };
  }

  return [instanceRef.current];
}

function normalizePath(name: string | number | (string | number)[]): (string | number)[] {
  return Array.isArray(name) ? name : [name];
}

// ── Form root ──────────────────────────────────────────────────────────────
export interface FormProps<Values = any> {
  form?: FormInstance<Values>;
  initialValues?: Partial<Values>;
  layout?: "horizontal" | "vertical" | "inline";
  labelCol?: { span: number };
  wrapperCol?: { span: number };
  onFinish?: (values: Values) => void;
  onFinishFailed?: (info: { values: Values; errorFields: any[] }) => void;
  size?: "small" | "middle" | "large";
  disabled?: boolean;
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

export const Form: any = (props: FormProps) => {
  const {
    form,
    initialValues = {},
    layout = "horizontal",
    labelCol,
    wrapperCol,
    onFinish,
    onFinishFailed,
    className,
    style,
    children,
  } = props;
  const store = React.useRef<Store>({ values: { ...initialValues }, errors: {} });
  const rulesMap = React.useRef<Map<string, any[]>>(new Map());
  const [inst] = useForm();
  const instance = form ?? inst;

  const registerField = (name: string | number | (string | number)[], rules: any[]) => {
    rulesMap.current.set(normalizeName(name), rules ?? []);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const values = await instance.validateFields();
      onFinish?.(values);
    } catch (errFields: any) {
      onFinishFailed?.({ values: store.current.values, errorFields: errFields });
    }
  };

  const ctx = {
    store,
    instance,
    layout,
    labelCol,
    wrapperCol,
    initialValues,
    registerField,
    rulesMap,
    onFinish,
    onFinishFailed,
  };

  return (
    <FormContext.Provider value={ctx}>
      <form className={[styles.form, styles[`formLayout${layout[0].toUpperCase()}${layout.slice(1)}`], className ?? ""].join(" ")} style={style} onSubmit={handleSubmit}>
        {children}
      </form>
    </FormContext.Provider>
  );
};

// ── Form.Item ──────────────────────────────────────────────────────────────
export interface FormItemProps {
  name?: string | number | (string | number)[];
  label?: React.ReactNode;
  rules?: any[];
  required?: boolean;
  dependencies?: (string | number | (string | number)[])[];
  shouldUpdate?: boolean | ((prev: any, cur: any) => boolean);
  valuePropName?: string;
  trigger?: string;
  initialValue?: any;
  tooltip?: React.ReactNode;
  noStyle?: boolean;
  children?: React.ReactElement | ((form: FormInstance) => React.ReactNode);
  className?: string;
  style?: React.CSSProperties;
  validateStatus?: "success" | "warning" | "error" | "validating";
  help?: React.ReactNode;
}

export const Item: React.FC<FormItemProps> = ({
  name,
  label,
  rules = [],
  required,
  initialValue,
  tooltip,
  children,
  className,
  style,
  validateStatus,
  help,
}) => {
  const ctx = React.useContext(FormContext);
  const renderedChildren: React.ReactNode = typeof children === "function" ? null : children;
  if (!ctx) return <div className={className} style={style}>{renderedChildren}</div>;

  const nameStr = name !== undefined ? normalizeName(name) : undefined;
  React.useEffect(() => {
    if (nameStr) ctx.registerField(name!, rules);
    if (nameStr && initialValue !== undefined && ctx.instance.getFieldValue(name!) === undefined) {
      ctx.instance.setFieldValue(name!, initialValue);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const fieldValue = nameStr !== undefined ? ctx.instance.getFieldValue(name!) : undefined;
  const fieldError = nameStr !== undefined ? ctx.store.current.errors[nameStr]?.[0] : undefined;
  const status = validateStatus ?? (fieldError ? "error" : undefined);

  const childProps: any = {};
  const renderFnChild = typeof children === "function" ? (children as (form: FormInstance) => React.ReactNode)(ctx.instance) : null;

  if (nameStr !== undefined && React.isValidElement(children)) {
    childProps.value = fieldValue;
    childProps.onChange = (e: any) => {
      // 兼容 antd Input（event 形态）与 AutoComplete（直接给 string 形态）
      const v = typeof e === "string" || typeof e === "number"
        ? e
        : e && e.target
          ? e.target.value
          : e && e.detail != null
            ? e.detail
            : e;
      ctx.instance.setFieldValue(name!, v);
      ctx.store.current.errors[nameStr] = [];
      (children.props as any).onChange?.(e);
    };
  }

  const cloned = React.isValidElement(children)
    ? React.cloneElement(children, childProps)
    : (renderFnChild ?? children);

  return (
    <div className={[styles.formItem, status ? styles[`formItem${status[0].toUpperCase()}${status.slice(1)}`] : "", className ?? ""].join(" ")} style={style}>
      {label && (
        <label className={[styles.formItemLabel, required ? styles.formItemRequired : ""].join(" ")}>
          {label}
          {tooltip != null && <span className={styles.formItemTooltip} title={typeof tooltip === "string" ? tooltip : undefined}>{tooltip}</span>}
        </label>
      )}
      <div className={styles.formItemControl}>
        {typeof cloned === "function" ? null : cloned}
        {(help ?? fieldError) && <div className={styles.formItemHelp}>{help ?? fieldError}</div>}
      </div>
    </div>
  );
};

// ── Form.List ──────────────────────────────────────────────────────────────
export interface FormListProps {
  name: string | number | (string | number)[];
  initialValue?: any[];
  children: (fields: Array<{ name: number; key: number; fieldKey: number; isListField: boolean }>, operation: { add: (defaultValue?: any) => void; remove: (index: number) => void; move: (from: number, to: number) => void }) => React.ReactNode;
  className?: string;
  style?: React.CSSProperties;
}

export const FormList: React.FC<FormListProps> = ({ name, initialValue = [], children, className, style }) => {
  const ctx = React.useContext(FormContext);
  const [list, setList] = React.useState<any[]>(initialValue);

  const sync = (next: any[]) => {
    setList(next);
    if (ctx) ctx.store.current.values = setNested(ctx.store.current.values, normalizePath(name), next);
  };

  const operation = {
    add: (defaultValue?: any) => sync([...list, defaultValue ?? undefined]),
    remove: (index: number) => sync(list.filter((_: any, i: any) => i !== index)),
    move: (from: number, to: number) => {
      const next = [...list];
      const [m] = next.splice(from, 1);
      next.splice(to, 0, m);
      sync(next);
    },
  };

  const fields = list.map((_: any, i: any) => ({ name: i, key: i, fieldKey: i, isListField: true }));

  return (
    <div className={[styles.formList, className ?? ""].join(" ")} style={style}>
      {children(fields, operation)}
    </div>
  );
};

// ── Form.Provider ──────────────────────────────────────────────────────────
export const FormProvider: React.FC<{ children?: React.ReactNode }> = ({ children }) => <>{children}</>;

// ── Form.create (HOC, 兼容遗留)────────────────────────────────────────────
export function FormCreate<Values = any>(_options?: { name?: string }) {
  return function <P extends object>(Wrapped: React.ComponentType<P & { form?: FormInstance<Values> }>): React.FC<P> {
    return (props: P) => {
      const [form] = useForm<Values>();
      return React.createElement(Wrapped, { ...props, form });
    };
  };
}

Form.Item = Item;
Form.List = FormList;
Form.useForm = useForm;
Form.Provider = FormProvider;
Form.create = FormCreate;
(Form as any).useWatch = useWatch;
(Form as any).useFormInstance = useFormInstance;
