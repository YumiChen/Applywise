"use client";

import { useState } from "react";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { Checkbox } from "@/components/fields";
import { toast } from "@/components/toast";
import { api } from "@/lib/api-client";
import type { UserSettings } from "@/lib/types";

export function ApplicationSettings({ initial }: { initial: UserSettings }) {
  const [settings, setSettings] = useState(initial);
  const [saving, setSaving] = useState(false);
  const [confirmSubmit, setConfirmSubmit] = useState(false);

  async function save(change: Partial<UserSettings>) {
    const previous = settings;
    setSettings({ ...settings, ...change });
    setSaving(true);
    try {
      setSettings(await api<UserSettings>("/users/me/settings", { method: "PATCH", body: change }));
      toast("Settings saved");
    } catch (e) {
      setSettings(previous);
      toast(e instanceof Error ? e.message : "Couldn't save your settings", "error");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="section-card stack" style={{ gap: "0.5rem" }}>
      <Checkbox
        isSelected={settings.fill_cover_letters}
        onChange={(v) => void save({ fill_cover_letters: v })}
        isDisabled={saving}
      >
        Fill in cover letters
      </Checkbox>
      <p className="meta" style={{ margin: 0 }}>
        When an employer&apos;s form has a cover letter field, the AI writes a letter from your
        tailored resume and puts it in. Turn this off to leave cover letter fields empty.
      </p>
      <Checkbox
        isSelected={settings.review_cover_letters}
        onChange={(v) => void save({ review_cover_letters: v })}
        isDisabled={saving || !settings.fill_cover_letters}
      >
        Review cover letters
      </Checkbox>
      <p className="meta" style={{ margin: 0 }}>
        With this on, each cover letter waits for you to review and approve it. With it off, the
        AI uses it right away, unless it mentions numbers that aren&apos;t in your resume, which
        you always check first.
      </p>
      <Checkbox
        isSelected={settings.accept_application_consents}
        onChange={(v) => void save({ accept_application_consents: v })}
        isDisabled={saving}
      >
        Accept terms and privacy policies when applying
      </Checkbox>
      <p className="meta" style={{ margin: 0 }}>
        The AI ticks the consent boxes an application needs: the employer&apos;s terms, privacy
        policy and processing of your data for that application. It never opts you into
        marketing, job alerts or talent pools.
      </p>
      <Checkbox
        isSelected={settings.auto_submit_applications}
        onChange={(v) => (v ? setConfirmSubmit(true) : void save({ auto_submit_applications: false }))}
        isDisabled={saving}
      >
        Submit applications automatically
      </Checkbox>
      <p className="meta" style={{ margin: 0 }}>
        Off: the AI stops before the last step and you submit each application yourself. On: the
        AI submits an application once the form is complete. If a required question is
        unanswered, or the form needs a sign-in, captcha or a consent it may not give, it stops
        for you instead. Forms with terms or privacy boxes can only be submitted automatically
        when “Accept terms and privacy policies” is on.
      </p>
      <ConfirmDialog
        isOpen={confirmSubmit}
        onOpenChange={setConfirmSubmit}
        title="Submit applications automatically?"
        message="The AI will send completed applications to employers without asking you first. Submitted applications can't be taken back. You can still watch each one live and take control at any time."
        confirmLabel="Turn on"
        pending={saving}
        onConfirm={async () => {
          await save({ auto_submit_applications: true });
          setConfirmSubmit(false);
        }}
      />
    </div>
  );
}
