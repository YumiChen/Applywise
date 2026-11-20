"use client";

/** Form fields built on React Aria Components. */

import { parseDate, parseTime, type CalendarDate, type Time } from "@internationalized/date";
import { type ReactNode, useState } from "react";
import {
  Button as AriaButton,
  Calendar,
  CalendarCell,
  CalendarGrid,
  Checkbox as AriaCheckbox,
  CheckboxGroup as AriaCheckboxGroup,
  ComboBox as AriaComboBox,
  DateInput,
  DatePicker as AriaDatePicker,
  DateSegment,
  Dialog,
  FieldError,
  Group,
  Heading,
  Input,
  Label,
  ListBox,
  ListBoxItem,
  Popover,
  Radio,
  RadioGroup as AriaRadioGroup,
  Select as AriaSelect,
  SelectValue,
  Slider as AriaSlider,
  SliderOutput,
  SliderThumb,
  SliderTrack,
  Tag,
  TagGroup,
  TagList,
  Text,
  TextArea,
  TextField as AriaTextField,
  TimeField as AriaTimeField,
} from "react-aria-components";

interface BaseProps {
  label: string;
  description?: ReactNode;
  warning?: string;
  isDisabled?: boolean;
  isReadOnly?: boolean;
}

function FieldNotes({ description, warning }: Pick<BaseProps, "description" | "warning">) {
  return (
    <>
      {description && <Text slot="description">{description}</Text>}
      {warning && (
        <Text slot="errorMessage" className="field-warning">
          ⚠ {warning}
        </Text>
      )}
      <FieldError className="field-error" />
    </>
  );
}

export function TextAreaField({
  label,
  description,
  warning,
  value,
  onChange,
  rows = 3,
  isDisabled,
  isReadOnly,
  name,
  headerExtra,
}: BaseProps & {
  value: string;
  onChange: (v: string) => void;
  rows?: number;
  name?: string;
  headerExtra?: ReactNode;
}) {
  return (
    <AriaTextField
      className="field"
      value={value}
      onChange={onChange}
      isDisabled={isDisabled}
      isReadOnly={isReadOnly}
      name={name}
      data-warning={warning ? "" : undefined}
    >
      {headerExtra ? (
        <div className="field-head">
          <Label>{label}</Label>
          {headerExtra}
        </div>
      ) : (
        <Label>{label}</Label>
      )}
      <TextArea rows={rows} />
      <FieldNotes description={description} warning={warning} />
    </AriaTextField>
  );
}

export function LineField({
  label,
  description,
  warning,
  value,
  onChange,
  isDisabled,
  isReadOnly,
  type = "text",
  placeholder,
}: BaseProps & {
  value: string;
  onChange: (v: string) => void;
  type?: "text" | "url" | "email" | "tel";
  placeholder?: string;
}) {
  return (
    <AriaTextField
      className="field"
      value={value}
      onChange={onChange}
      isDisabled={isDisabled}
      isReadOnly={isReadOnly}
      type={type}
      data-warning={warning ? "" : undefined}
    >
      <Label>{label}</Label>
      <Input className="input-reset" placeholder={placeholder} />
      <FieldNotes description={description} warning={warning} />
    </AriaTextField>
  );
}

export function Checkbox({
  children,
  isSelected,
  onChange,
  isDisabled,
}: {
  children: ReactNode;
  isSelected: boolean;
  onChange: (v: boolean) => void;
  isDisabled?: boolean;
}) {
  return (
    <AriaCheckbox
      className="checkbox"
      isSelected={isSelected}
      onChange={onChange}
      isDisabled={isDisabled}
    >
      <span className="checkbox-box" aria-hidden="true">
        <svg viewBox="0 0 18 18">
          <polyline points="3.5 9.5 7.5 13 14.5 5" />
        </svg>
      </span>
      {children}
    </AriaCheckbox>
  );
}

export function SelectField({
  label,
  description,
  options,
  value,
  onChange,
  isDisabled,
  placeholder = "Select…",
}: BaseProps & {
  options: string[];
  value: string | null;
  onChange: (v: string | null) => void;
  placeholder?: string;
}) {
  return (
    <AriaSelect
      className="field"
      selectedKey={value}
      onSelectionChange={(k) => onChange(k === null ? null : String(k))}
      isDisabled={isDisabled}
      placeholder={placeholder}
    >
      <Label>{label}</Label>
      <AriaButton className="select-button">
        <SelectValue />
        <span aria-hidden="true">▾</span>
      </AriaButton>
      {description && <Text slot="description">{description}</Text>}
      <Popover className="popover">
        <ListBox className="listbox">
          {options.map((o) => (
            <ListBoxItem key={o} id={o} className="listbox-item">
              {o}
            </ListBoxItem>
          ))}
        </ListBox>
      </Popover>
    </AriaSelect>
  );
}

export function RadioGroupField({
  label,
  description,
  options,
  value,
  onChange,
  isDisabled,
}: BaseProps & {
  options: { value: string; label: string }[];
  value: string | null;
  onChange: (v: string) => void;
}) {
  return (
    <AriaRadioGroup
      className="field radio-group"
      value={value}
      onChange={onChange}
      isDisabled={isDisabled}
      orientation="horizontal"
    >
      <Label>{label}</Label>
      <div className="radio-row">
        {options.map((o) => (
          <Radio key={o.value} value={o.value} className="radio">
            {o.label}
          </Radio>
        ))}
      </div>
      {description && <Text slot="description">{description}</Text>}
    </AriaRadioGroup>
  );
}

function safeParseDate(value: string | null): CalendarDate | null {
  if (!value) return null;
  try {
    return parseDate(value);
  } catch {
    return null;
  }
}

export function DateField({
  label,
  description,
  value,
  onChange,
  isDisabled,
}: BaseProps & { value: string | null; onChange: (v: string | null) => void }) {
  return (
    <AriaDatePicker
      className="field"
      value={safeParseDate(value)}
      onChange={(d) => onChange(d ? d.toString() : null)}
      isDisabled={isDisabled}
    >
      <Label>{label}</Label>
      <Group className="date-group">
        <DateInput className="date-input">
          {(segment) => <DateSegment segment={segment} className="date-segment" />}
        </DateInput>
        <AriaButton className="btn btn--sm">Pick</AriaButton>
      </Group>
      {description && <Text slot="description">{description}</Text>}
      <Popover className="popover">
        <Dialog className="calendar-dialog">
          <Calendar>
            <header className="calendar-header">
              <AriaButton slot="previous" className="btn btn--sm">
                ‹
              </AriaButton>
              <Heading />
              <AriaButton slot="next" className="btn btn--sm">
                ›
              </AriaButton>
            </header>
            <CalendarGrid className="calendar-grid">
              {(date) => <CalendarCell date={date} className="calendar-cell" />}
            </CalendarGrid>
          </Calendar>
        </Dialog>
      </Popover>
    </AriaDatePicker>
  );
}

/**
 * Edits a string[] as free text (comma- or newline-separated). Keeps the raw text locally so
 * separators being typed aren't stripped mid-edit; the parent only ever receives the parsed list.
 */
export function ListTextField({
  value,
  onChange,
  separator,
  ...props
}: BaseProps & {
  value: string[];
  onChange: (v: string[]) => void;
  separator: "comma" | "line";
  rows?: number;
  headerExtra?: ReactNode;
}) {
  const parse = (text: string) =>
    text
      .split(separator === "comma" ? /[,\n]/ : /\n/)
      .map((s) => s.trim())
      .filter(Boolean);
  const format = (list: string[]) => list.join(separator === "comma" ? ", " : "\n");
  const [raw, setRaw] = useState(() => format(value));
  // Adopt external changes (e.g. reset) without clobbering in-progress typing.
  if (JSON.stringify(parse(raw)) !== JSON.stringify(value)) {
    setRaw(format(value));
  }
  return (
    <TextAreaField
      {...props}
      value={raw}
      onChange={(text) => {
        setRaw(text);
        onChange(parse(text));
      }}
    />
  );
}

export function CheckboxGroupField<T extends string>({
  label,
  description,
  options,
  value,
  onChange,
  isDisabled,
  headerExtra,
}: BaseProps & {
  options: { value: T; label: string }[];
  value: T[];
  onChange: (v: T[]) => void;
  headerExtra?: ReactNode;
}) {
  return (
    <AriaCheckboxGroup
      className="field"
      value={value}
      onChange={(v) => onChange(v as T[])}
      isDisabled={isDisabled}
    >
      <div className="field-head">
        <Label>{label}</Label>
        {headerExtra}
      </div>
      <div className="choice-row">
        {options.map((o) => (
          <AriaCheckbox key={o.value} value={o.value} className="checkbox chip">
            <span className="checkbox-box" aria-hidden="true">
              <svg viewBox="0 0 18 18">
                <polyline points="3.5 9.5 7.5 13 14.5 5" />
              </svg>
            </span>
            {o.label}
          </AriaCheckbox>
        ))}
      </div>
      {description && <Text slot="description">{description}</Text>}
    </AriaCheckboxGroup>
  );
}

export function SliderField({
  label,
  description,
  value,
  onChange,
  minValue = 0,
  maxValue = 100,
  step = 1,
}: BaseProps & {
  value: number;
  onChange: (v: number) => void;
  minValue?: number;
  maxValue?: number;
  step?: number;
}) {
  return (
    <AriaSlider
      className="slider field"
      value={value}
      onChange={onChange}
      minValue={minValue}
      maxValue={maxValue}
      step={step}
    >
      <div className="field-head">
        <Label>{label}</Label>
        <SliderOutput className="slider-output" />
      </div>
      <SliderTrack className="slider-track">
        {({ state }) => (
          <>
            <div className="slider-fill" style={{ width: `${state.getThumbPercent(0) * 100}%` }} />
            <SliderThumb className="slider-thumb" />
          </>
        )}
      </SliderTrack>
      {description && <Text slot="description">{description}</Text>}
    </AriaSlider>
  );
}

function safeParseTime(value: string | null): Time | null {
  if (!value) return null;
  try {
    return parseTime(value);
  } catch {
    return null;
  }
}

export function TimeInputField({
  label,
  description,
  value,
  onChange,
}: BaseProps & { value: string; onChange: (v: string) => void }) {
  return (
    <AriaTimeField
      className="field"
      value={safeParseTime(value)}
      onChange={(t) => t && onChange(t.toString())}
    >
      <Label>{label}</Label>
      <DateInput className="date-input">
        {(segment) => <DateSegment segment={segment} className="date-segment" />}
      </DateInput>
      {description && <Text slot="description">{description}</Text>}
    </AriaTimeField>
  );
}

/** Searchable single select (e.g. timezones). */
export function ComboBoxField({
  label,
  description,
  options,
  value,
  onChange,
}: BaseProps & {
  options: { value: string; label: string }[];
  value: string | null;
  onChange: (v: string) => void;
}) {
  return (
    <AriaComboBox
      className="field"
      selectedKey={value}
      onSelectionChange={(k) => k !== null && onChange(String(k))}
      defaultItems={options}
      menuTrigger="focus"
    >
      <Label>{label}</Label>
      <Group className="combo-group">
        <Input className="input-reset combo-input" />
        <AriaButton className="combo-button" aria-label="Show options">
          ▾
        </AriaButton>
      </Group>
      {description && <Text slot="description">{description}</Text>}
      <Popover className="popover">
        <ListBox className="listbox">
          {(o: { value: string; label: string }) => (
            <ListBoxItem id={o.value} className="listbox-item" textValue={o.label}>
              {o.label}
            </ListBoxItem>
          )}
        </ListBox>
      </Popover>
    </AriaComboBox>
  );
}

/** Pick several values from a known list: a searchable box that adds removable tags. */
export function TagPickerField({
  label,
  description,
  options,
  value,
  onChange,
  headerExtra,
}: BaseProps & {
  options: { value: string; label: string }[];
  value: string[];
  onChange: (v: string[]) => void;
  headerExtra?: ReactNode;
}) {
  const [input, setInput] = useState("");
  const remaining = options.filter((o) => !value.includes(o.value));
  const byValue = new Map(options.map((o) => [o.value, o.label]));
  return (
    <div className="field">
      <div className="field-head">
        <span className="field-label" id={`${label}-tags`}>
          {label}
        </span>
        {headerExtra}
      </div>
      {value.length > 0 && (
        <TagGroup
          aria-labelledby={`${label}-tags`}
          onRemove={(keys) => onChange(value.filter((v) => !keys.has(v)))}
        >
          <TagList className="tag-list">
            {value.map((v) => (
              <Tag key={v} id={v} className="tag" textValue={byValue.get(v) ?? v}>
                {byValue.get(v) ?? v}
                {/* React Aria appends the tag's own label: announced as "Remove Canada". */}
                <AriaButton slot="remove" className="tag-remove" aria-label="Remove">
                  ×
                </AriaButton>
              </Tag>
            ))}
          </TagList>
        </TagGroup>
      )}
      <AriaComboBox
        aria-label={`Add ${label.toLowerCase()}`}
        inputValue={input}
        onInputChange={setInput}
        selectedKey={null}
        onSelectionChange={(k) => {
          if (k !== null) {
            onChange([...value, String(k)]);
            setInput("");
          }
        }}
        defaultItems={remaining}
        menuTrigger="focus"
      >
        <Group className="combo-group">
          <Input className="input-reset combo-input" placeholder="Type to search…" />
          <AriaButton className="combo-button" aria-label="Show options">
            ▾
          </AriaButton>
        </Group>
        <Popover className="popover">
          <ListBox className="listbox">
            {(o: { value: string; label: string }) => (
              <ListBoxItem id={o.value} className="listbox-item" textValue={o.label}>
                {o.label}
              </ListBoxItem>
            )}
          </ListBox>
        </Popover>
      </AriaComboBox>
      {description && <span className="field-description">{description}</span>}
    </div>
  );
}
