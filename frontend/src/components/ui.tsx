"use client";

/** Thin styled wrappers over React Aria Components. */

import { useId } from "react";

import {
  Button as AriaButton,
  type ButtonProps as AriaButtonProps,
  FieldError,
  Input,
  Label,
  Text,
  TextField as AriaTextField,
  type TextFieldProps as AriaTextFieldProps,
} from "react-aria-components";

type Variant = "default" | "primary" | "danger";

export interface ButtonProps extends AriaButtonProps {
  variant?: Variant;
  size?: "md" | "sm";
  block?: boolean;
  /**
   * Why the button is unavailable. Required whenever `isDisabled` can be true: the button then
   * stays focusable (`aria-disabled` instead of `disabled`) and the reason is its accessible
   * description, so keyboard and screen-reader users can find the control and learn why.
   */
  disabledReason?: string | null;
}

export function Button({
  variant = "default",
  size = "md",
  block,
  className,
  isDisabled,
  disabledReason,
  type,
  onPress,
  ...props
}: ButtonProps) {
  const reasonId = useId();
  const classes = [
    "btn",
    variant !== "default" && `btn--${variant}`,
    size === "sm" && "btn--sm",
    block && "btn--block",
    typeof className === "string" && className,
  ]
    .filter(Boolean)
    .join(" ");

  if (isDisabled && process.env.NODE_ENV !== "production" && !disabledReason) {
    console.warn("Button is disabled without a disabledReason; screen-reader users won't know why.");
  }
  if (!isDisabled || !disabledReason) {
    return <AriaButton {...props} type={type} onPress={onPress} isDisabled={isDisabled} className={classes} />;
  }
  const describedBy = [props["aria-describedby"], reasonId].filter(Boolean).join(" ");
  return (
    <>
      <AriaButton
        {...props}
        // Focusable but inert: no press handler, and never submits a form.
        type="button"
        aria-disabled="true"
        aria-describedby={describedBy}
        className={`${classes} btn--inert`}
      />
      <span id={reasonId} className="visually-hidden">
        {disabledReason}
      </span>
    </>
  );
}

export interface TextFieldProps extends AriaTextFieldProps {
  label: string;
  description?: string;
  placeholder?: string;
}

export function TextField({ label, description, placeholder, ...props }: TextFieldProps) {
  return (
    <AriaTextField {...props} className="field">
      <Label>{label}</Label>
      <Input placeholder={placeholder} />
      {description && <Text slot="description">{description}</Text>}
      <FieldError className="field-error" />
    </AriaTextField>
  );
}
