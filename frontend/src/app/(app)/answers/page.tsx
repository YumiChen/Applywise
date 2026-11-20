import type { Metadata } from "next";

import { getAnswers } from "@/lib/api-server";

import { AnswersForm } from "./answers-form";

export const metadata: Metadata = { title: "Application Answers" };

export default async function AnswersPage() {
  const answers = await getAnswers();
  return (
    <>
      <header className="page-header">
        <h1>Application Answers</h1>
        <p className="muted">
          Answers to questions that come up on many applications. They&apos;re stored encrypted,
          and you&apos;ll review every answer before an application is submitted. Everything here is
          optional.
        </p>
      </header>
      <AnswersForm initial={answers} />
    </>
  );
}
