"use client";

import { Dialog, Heading, Modal, ModalOverlay } from "react-aria-components";

import { Button } from "@/components/ui";

export const WORKFLOW_RESET_MESSAGE =
  "Changing your resume or job preferences will affect your current automation workflow. " +
  "Ongoing applications will be cancelled, pending matching results will be invalidated, and " +
  "the system will discover and evaluate jobs again using your updated information. " +
  "Do you want to continue?";

export function ConfirmDialog({
  isOpen,
  onOpenChange,
  title,
  message,
  confirmLabel,
  onConfirm,
  pending,
  tone = "primary",
}: {
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  message: string;
  confirmLabel: string;
  onConfirm: () => void;
  pending?: boolean;
  tone?: "primary" | "danger";
}) {
  return (
    <ModalOverlay className="modal-overlay" isOpen={isOpen} onOpenChange={onOpenChange} isDismissable>
      <Modal className="modal">
        <Dialog role="alertdialog">
          {({ close }) => (
            <div className="stack">
              <Heading slot="title">{title}</Heading>
              <p className="muted">{message}</p>
              <div className="row" style={{ justifyContent: "flex-end" }}>
                <Button onPress={close} autoFocus>
                  Cancel
                </Button>
                <Button
                  variant={tone === "danger" ? "danger" : "primary"}
                  isDisabled={pending}
                  disabledReason="Working on it."
                  onPress={onConfirm}
                >
                  {pending ? "Working…" : confirmLabel}
                </Button>
              </div>
            </div>
          )}
        </Dialog>
      </Modal>
    </ModalOverlay>
  );
}
