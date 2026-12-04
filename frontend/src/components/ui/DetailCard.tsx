"use client";

import { useState, type ReactNode } from "react";
import { Dialog } from "./Dialog";
import { Icon, type IconName } from "./Icon";

/**
 * A short summary card; the full data opens in a dialog. The content stays mounted (hidden)
 * while closed, so find-in-page and assistive search still reach it.
 */
export function DetailCard({
  title,
  icon = "layers",
  value,
  hint,
  dialogTitle,
  dialogSubtitle,
  children,
  testId,
}: {
  title: string;
  icon?: IconName;
  value?: ReactNode;
  hint?: ReactNode;
  dialogTitle?: string;
  dialogSubtitle?: ReactNode;
  children: ReactNode;
  testId?: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className="detail-card" onClick={() => setOpen(true)} data-testid={testId ? `${testId}-open` : undefined} aria-haspopup="dialog">
        <span className="detail-card-head">
          <span className="detail-card-icon" aria-hidden="true"><Icon name={icon} size={14} /></span>
          {title}
          <Icon name="external" size={13} />
        </span>
        {value !== undefined ? <span className="detail-card-value">{value}</span> : null}
        {hint ? <span className="detail-card-hint">{hint}</span> : null}
      </button>
      <Dialog open={open} onClose={() => setOpen(false)} title={dialogTitle ?? title} subtitle={dialogSubtitle} size="wide" keepMounted testId={testId ? `${testId}-dialog` : undefined}>
        {/* Evidence opens in the side drawer, which sits under a modal: step the modal aside first. */}
        <div
          className="stack"
          onClickCapture={(e) => {
            if ((e.target as HTMLElement).closest(".evidence-link")) setOpen(false);
          }}
        >
          {children}
        </div>
      </Dialog>
    </>
  );
}
