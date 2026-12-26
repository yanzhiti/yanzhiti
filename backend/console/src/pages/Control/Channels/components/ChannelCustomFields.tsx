import { Form, Input, InputNumber, Switch } from "@/components/ui";
import { BASE_FIELDS } from "./constants";

export interface ChannelCustomFieldsProps {
  /** Initial values for the channel; base fields are filtered out. */
  values: Record<string, unknown> | undefined;
}

/**
 * Renders a dynamic key-value editor for non-builtin (custom) channels.
 *
 * Any key in `values` that is NOT one of `BASE_FIELDS` is rendered as a form
 * field. Boolean values render as `<Switch/>`, numbers as `<InputNumber/>`,
 * everything else as `<Input/>`.
 *
 * Must be rendered inside a parent `<Form form={form}>`. Extracted from
 * `ChannelDrawer.tsx` `renderCustomExtraFields` (round 4 of P0#1).
 */
export function ChannelCustomFields({ values }: ChannelCustomFieldsProps) {
  if (!values) return null;
  const extraKeys = Object.keys(values).filter(
    (k) => !BASE_FIELDS.includes(k),
  );
  if (extraKeys.length === 0) return null;

  return (
    <>
      <div style={{ marginBottom: 8, fontWeight: 500 }}>Custom Fields</div>
      {extraKeys.map((fieldKey) => {
        const value = values[fieldKey];
        return (
          <Form.Item key={fieldKey} name={fieldKey} label={fieldKey}>
            {typeof value === "boolean" ? (
              <Switch />
            ) : typeof value === "number" ? (
              <InputNumber style={{ width: "100%" }} />
            ) : (
              <Input />
            )}
          </Form.Item>
        );
      })}
    </>
  );
}
