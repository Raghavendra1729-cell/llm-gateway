import type { NewKey } from "../api/types";
import { LIMIT_HINT, parseLimit } from "../lib/limits";
import { NumberField } from "./NumberField";

export type LimitTexts = { rpm: string; tpm: string; daily: string; perUser: string };
export type Limits = Required<Omit<NewKey, "name" | "user_rpm_limit">> & { user_rpm_limit: number | null };

const FIELDS: { name: keyof LimitTexts; label: string; optional?: boolean }[] = [
  { name: "rpm", label: "Requests per minute" },
  { name: "tpm", label: "Tokens per minute" },
  { name: "daily", label: "Tokens per day" },
  { name: "perUser", label: "Per-user requests per minute", optional: true },
];

const isInvalid = (text: string, optional?: boolean) => !(optional && text === "") && parseLimit(text) === null;

/** The four limits as numbers, or null when one of them is not valid. */
export function limitsFrom(texts: LimitTexts): Limits | null {
  const [rpm, tpm, daily, perUser] = [texts.rpm, texts.tpm, texts.daily, texts.perUser].map(parseLimit);
  if (!rpm || !tpm || !daily || isInvalid(texts.perUser, true)) return null;
  return { rpm_limit: rpm, tpm_limit: tpm, daily_tokens: daily, user_rpm_limit: perUser ?? null };
}

type Props = { texts: LimitTexts; onChange: (texts: LimitTexts) => void; hintId: string };

export function LimitFields({ texts, onChange, hintId }: Props) {
  return FIELDS.map(({ name, label, optional }) => (
    <NumberField
      key={name}
      label={label}
      value={texts[name]}
      onChange={(value) => onChange({ ...texts, [name]: value })}
      optional={optional}
      invalid={isInvalid(texts[name], optional)}
      describedBy={hintId}
    />
  ));
}

export function LimitHint({ id }: { id: string }) {
  return <p id={id} className="mt-2 basis-full text-bad">{LIMIT_HINT}</p>;
}
