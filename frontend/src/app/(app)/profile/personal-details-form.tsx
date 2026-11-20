"use client";

import { useState } from "react";
import { Form } from "react-aria-components";

import { LineField, TextAreaField } from "@/components/fields";
import { toast } from "@/components/toast";
import { Button } from "@/components/ui";
import { ApiError, api } from "@/lib/api-client";
import type { ContactInformation, Profile } from "@/lib/types";

const s = (v: string | null | undefined) => v ?? "";
const n = (v: string) => (v.trim() ? v : null);

export function PersonalDetailsForm({ profile }: { profile: Profile }) {
  const [legalName, setLegalName] = useState(s(profile.legal_name));
  const [preferredName, setPreferredName] = useState(s(profile.preferred_name));
  const [pronouns, setPronouns] = useState(s(profile.pronouns));
  const [contact, setContact] = useState<ContactInformation>(profile.contact_information);
  const [links, setLinks] = useState((profile.contact_information.links ?? []).join("\n"));
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const set = (key: keyof ContactInformation) => (v: string) =>
    setContact((c) => ({ ...c, [key]: n(v) }));

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (pending) return;
    setPending(true);
    setError(null);
    try {
      await api("/profile", {
        method: "PUT",
        body: {
          legal_name: n(legalName),
          preferred_name: n(preferredName),
          pronouns: n(pronouns),
          contact_information: {
            ...contact,
            links: links.split("\n").map((l) => l.trim()).filter(Boolean),
          },
          career_summary: profile.career_summary,
        },
      });
      toast("Personal details saved");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save. Please try again.");
    } finally {
      setPending(false);
    }
  }

  return (
    <Form onSubmit={save} className="stack">
      <section className="section-card">
        <h2>Name</h2>
        <p className="muted group-intro">Used to fill in application forms.</p>
        <div className="grid-2">
          <LineField label="Legal name" value={legalName} onChange={setLegalName} />
          <LineField label="Preferred name" value={preferredName} onChange={setPreferredName} />
          <LineField
            label="Pronouns (optional)"
            value={pronouns}
            onChange={setPronouns}
            placeholder="e.g. she/her"
          />
        </div>
      </section>
      <section className="section-card">
        <h2>Contact</h2>
        <div className="grid-2">
          <LineField label="Email" type="email" value={s(contact.email)} onChange={set("email")} />
          <LineField label="Phone" type="tel" value={s(contact.phone)} onChange={set("phone")} />
          <LineField label="Address line 1" value={s(contact.address_line1)} onChange={set("address_line1")} />
          <LineField label="Address line 2" value={s(contact.address_line2)} onChange={set("address_line2")} />
          <LineField label="City" value={s(contact.city)} onChange={set("city")} />
          <LineField label="State / province / region" value={s(contact.region)} onChange={set("region")} />
          <LineField label="Postal code" value={s(contact.postal_code)} onChange={set("postal_code")} />
          <LineField label="Country" value={s(contact.country)} onChange={set("country")} />
        </div>
        <TextAreaField
          label="Links"
          description="One URL per line (LinkedIn, GitHub, portfolio…)."
          value={links}
          onChange={setLinks}
        />
      </section>
      {error && (
        <p className="alert alert--error" role="alert">
          {error}
        </p>
      )}
      <div>
        <Button type="submit" variant="primary" isDisabled={pending} disabledReason="Saving your personal details.">
          {pending ? "Saving…" : "Save personal details"}
        </Button>
      </div>
    </Form>
  );
}
