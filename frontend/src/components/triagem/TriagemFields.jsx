import { useId } from "react";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import { VALUE_LABELS } from "@/lib/triagem";
import { cn } from "@/lib/utils";

export const selectClass = "h-9 w-full min-w-0 rounded-md border border-input bg-background px-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60";

export function Field({ label, testid, options, textarea, className, ...props }) {
  const id = useId();
  return (
    <div className={cn("grid min-w-0 gap-1.5", className)}>
      <Label htmlFor={id} className="text-xs">{label}</Label>
      {options ? (
        <select id={id} data-testid={testid} className={selectClass} {...props}>
          {options.map(({ value, label: text }) => <option key={value} value={value}>{text}</option>)}
        </select>
      ) : textarea ? (
        <Textarea id={id} data-testid={testid} rows={2} className="min-h-0" {...props} />
      ) : <Input id={id} data-testid={testid} {...props} />}
    </div>
  );
}

export function ValueFields({ record, update, prefix }) {
  return (
    <>
      <Field label="Situação do orçamento" testid={prefix + "-value-state"} value={record.value_state}
        options={Object.entries(VALUE_LABELS).map(([value, label]) => ({ value, label }))}
        onChange={(e) => update("value_state", e.target.value)} />
      {record.value_state === "informado" && (
        <Field label="Valor estimado (R$)" testid={prefix + "-estimated-value"} inputMode="decimal"
          required value={record.money} onChange={(e) => update("money", e.target.value)} placeholder="1.234,56" />
      )}
    </>
  );
}

export function CheckField({ children, testid, ...props }) {
  return (
    <label className="flex min-w-0 cursor-pointer items-center gap-2 text-sm">
      <Checkbox data-testid={testid} {...props} />
      {children}
    </label>
  );
}
