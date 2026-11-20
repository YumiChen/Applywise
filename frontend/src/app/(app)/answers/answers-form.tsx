"use client";

import { useMemo, useState } from "react";
import { Form } from "react-aria-components";

import {
  Checkbox,
  DateField,
  LineField,
  RadioGroupField,
  SelectField,
  TextAreaField,
} from "@/components/fields";
import { toast } from "@/components/toast";
import { Button } from "@/components/ui";
import { ApiError, api } from "@/lib/api-client";
import type { Answer } from "@/lib/types";

type Draft = {
  answer: string;
  prefer_not_to_answer: boolean;
  share_policy: Answer["share_policy"];
  question: string;
};

const GROUP_INTROS: Record<string, string> = {
  "Work eligibility":
    "Legal and eligibility answers are always confirmed by you. ApplyWise never guesses or generates them.",
  "Voluntary self-identification":
    "Completely optional. Never inferred from your resume, never used to rank or match jobs, and only shared on an application according to the sharing choice you make for each answer.",
  "Custom answers": "Your own reusable answers to other common questions.",
};

const SHARE_OPTIONS = [
  { value: "ask_each_time", label: "Ask me each time" },
  { value: "always", label: "Always share" },
  { value: "never", label: "Never share" },
];

function toDraft(a: Answer): Draft {
  return {
    answer: a.answer ?? "",
    prefer_not_to_answer: a.answer_state === "prefer_not_to_answer",
    share_policy: a.share_policy,
    question: a.question,
  };
}

function slug(text: string): string {
  const s = text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40);
  return `custom:${s || "q"}-${Math.random().toString(36).slice(2, 8)}`;
}

export function AnswersForm({ initial }: { initial: Answer[] }) {
  const [answers, setAnswers] = useState<Answer[]>(initial);
  const [drafts, setDrafts] = useState<Record<string, Draft>>(
    Object.fromEntries(initial.map((a) => [a.question_key, toDraft(a)])),
  );
  const [dirtyKeys, setDirtyKeys] = useState<Set<string>>(new Set());
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [newQuestion, setNewQuestion] = useState("");

  const unreadableCount = answers.filter((a) => a.unreadable).length;

  const groups = useMemo(() => {
    const map = new Map<string, Answer[]>();
    for (const a of answers) map.set(a.group, [...(map.get(a.group) ?? []), a]);
    if (!map.has("Custom answers")) map.set("Custom answers", []);
    return [...map.entries()];
  }, [answers]);

  function patch(key: string, change: Partial<Draft>) {
    setDrafts((d) => ({ ...d, [key]: { ...d[key], ...change } }));
    setDirtyKeys((s) => new Set(s).add(key));
  }

  function addCustom() {
    const q = newQuestion.trim();
    if (!q) return;
    const key = slug(q);
    const a: Answer = {
      question_key: key, question: q, type: "textarea", options: [], help_text: null,
      group: "Custom answers", sensitivity: "standard", is_custom: true, answer: null,
      answer_state: "unanswered", share_policy: null, updated_at: null,
    };
    setAnswers((list) => [...list, a]);
    setDrafts((d) => ({ ...d, [key]: toDraft(a) }));
    setNewQuestion("");
  }

  async function removeCustom(a: Answer) {
    if (a.answer_state !== "unanswered") {
      try {
        await api(`/application-answers/${encodeURIComponent(a.question_key)}`, { method: "DELETE" });
      } catch (e) {
        toast(e instanceof ApiError ? e.message : "Could not remove", "error");
        return;
      }
    }
    setAnswers((list) => list.filter((x) => x.question_key !== a.question_key));
    setDirtyKeys((s) => {
      const n = new Set(s);
      n.delete(a.question_key);
      return n;
    });
    toast("Custom answer removed");
  }

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (pending || dirtyKeys.size === 0) return;
    setPending(true);
    setError(null);
    try {
      const payload = [...dirtyKeys]
        .filter((k) => drafts[k])
        .map((k) => {
          const a = answers.find((x) => x.question_key === k);
          const d = drafts[k];
          return {
            question_key: k,
            question: a?.is_custom ? d.question : undefined,
            answer: d.prefer_not_to_answer ? null : d.answer,
            prefer_not_to_answer: d.prefer_not_to_answer,
            share_policy: a?.sensitivity === "protected" ? d.share_policy : undefined,
          };
        });
      const saved = await api<Answer[]>("/application-answers", {
        method: "PUT",
        body: { answers: payload },
      });
      // Keep unsaved custom questions (no answer yet) visible.
      const savedKeys = new Set(saved.map((a) => a.question_key));
      const unsavedCustom = answers.filter((a) => a.is_custom && !savedKeys.has(a.question_key));
      setAnswers([...saved, ...unsavedCustom]);
      setDrafts((d) => ({ ...d, ...Object.fromEntries(saved.map((a) => [a.question_key, toDraft(a)])) }));
      setDirtyKeys(new Set());
      toast("Answers saved");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save. Please try again.");
    } finally {
      setPending(false);
    }
  }

  function renderInput(a: Answer, d: Draft) {
    const disabled = d.prefer_not_to_answer;
    const common = { label: a.question, description: a.help_text ?? undefined, isDisabled: disabled };
    switch (a.type) {
      case "yes_no":
        return (
          <RadioGroupField {...common} value={d.answer || null}
            options={a.options.map((o) => ({ value: o, label: o }))}
            onChange={(v) => patch(a.question_key, { answer: v })} />
        );
      case "select":
        return (
          <SelectField {...common} options={a.options} value={d.answer || null}
            onChange={(v) => patch(a.question_key, { answer: v ?? "" })} />
        );
      case "date":
        return (
          <DateField {...common} value={d.answer || null}
            onChange={(v) => patch(a.question_key, { answer: v ?? "" })} />
        );
      case "textarea":
        return (
          <TextAreaField {...common} value={d.answer}
            onChange={(v) => patch(a.question_key, { answer: v })} />
        );
      default:
        return (
          <LineField {...common} type={a.type === "url" ? "url" : "text"} value={d.answer}
            placeholder={a.type === "url" ? "https://" : undefined}
            onChange={(v) => patch(a.question_key, { answer: v })} />
        );
    }
  }

  return (
    <Form onSubmit={save} className="stack">
      {unreadableCount > 0 && (
        <p className="alert alert--warning" role="status">
          {unreadableCount === 1
            ? "1 saved answer can't be read"
            : `${unreadableCount} saved answers can't be read`}{" "}
          because the server&apos;s encryption key changed. They&apos;re marked below. Enter them
          again and save.
        </p>
      )}
      {groups.map(([group, items]) => (
        <section key={group} className="section-card" aria-labelledby={`g-${group}`}>
          <h2 id={`g-${group}`}>{group}</h2>
          {GROUP_INTROS[group] && <p className="muted group-intro">{GROUP_INTROS[group]}</p>}
          {items.map((a) => {
            const d = drafts[a.question_key];
            if (!d) return null;
            return (
              <div key={a.question_key} className="entry">
                {a.is_custom && (
                  <div className="entry-head">
                    <strong>{a.question}</strong>
                    <Button size="sm" variant="danger" aria-label={`Remove “${a.question}”`}
                      onPress={() => removeCustom(a)}>
                      Remove
                    </Button>
                  </div>
                )}
                {a.unreadable && !dirtyKeys.has(a.question_key) && (
                  <p className="alert alert--warning" style={{ margin: "0 0 0.5rem" }}>
                    Your saved answer to this question can&apos;t be read, because the server&apos;s
                    encryption key changed. Please enter it again.
                  </p>
                )}
                {renderInput(a.is_custom ? { ...a, question: "Your answer" } : a, d)}
                <div className="row">
                  <Checkbox isSelected={d.prefer_not_to_answer}
                    onChange={(v) => patch(a.question_key, { prefer_not_to_answer: v })}>
                    Prefer not to answer
                  </Checkbox>
                </div>
                {a.sensitivity === "protected" && (
                  <div style={{ marginTop: "0.75rem" }}>
                    <RadioGroupField
                      label="When may ApplyWise share this on an application?"
                      value={d.share_policy ?? "ask_each_time"}
                      options={SHARE_OPTIONS}
                      onChange={(v) => patch(a.question_key, { share_policy: v as Draft["share_policy"] })}
                    />
                  </div>
                )}
              </div>
            );
          })}
          {group === "Custom answers" && (
            <div className="row" style={{ alignItems: "flex-end" }}>
              <div style={{ flex: 1, minWidth: 220 }}>
                <LineField label="Add a question" value={newQuestion} onChange={setNewQuestion}
                  placeholder="e.g. Why do you want to work remotely?" />
              </div>
              <Button onPress={addCustom} isDisabled={!newQuestion.trim()} disabledReason="Type a question first." className="add-q">
                Add
              </Button>
            </div>
          )}
        </section>
      ))}
      {error && (
        <p className="alert alert--error" role="alert">
          {error}
        </p>
      )}
      <div className="sticky-actions row">
        <span className="meta" aria-live="polite">
          {dirtyKeys.size ? `${dirtyKeys.size} unsaved change${dirtyKeys.size === 1 ? "" : "s"}` : "All changes saved"}
        </span>
        <span className="spacer" />
        <Button
          type="submit"
          variant="primary"
          isDisabled={pending || dirtyKeys.size === 0}
          disabledReason={pending ? "Saving your answers." : "No changes to save."}
        >
          {pending ? "Saving…" : "Save answers"}
        </Button>
      </div>
    </Form>
  );
}
