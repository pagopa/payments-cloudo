"use client";

import { useCallback, useRef, useState, type ReactNode } from "react";
import {
  HiOutlineExclamation,
  HiOutlineQuestionMarkCircle,
} from "react-icons/hi";

export interface ConfirmOptions {
  title: string;
  message: ReactNode;
  confirmLabel?: string;
  /** "danger" is for irreversible actions. */
  tone?: "danger" | "default";
  /** When set, the user must type this exact text to enable the button. */
  requireText?: string;
}

export function ConfirmModal({
  title,
  message,
  confirmLabel = "Confirm",
  tone = "default",
  requireText,
  onConfirm,
  onCancel,
}: ConfirmOptions & { onConfirm: () => void; onCancel: () => void }) {
  const [typed, setTyped] = useState("");
  const danger = tone === "danger";
  const ready = !requireText || typed === requireText;

  return (
    <div
      role="alertdialog"
      aria-modal="true"
      aria-label={title}
      className="fixed inset-0 bg-cloudo-dark/95 backdrop-blur-md flex items-center justify-center z-[60] p-4"
      onKeyDown={(e) => e.key === "Escape" && onCancel()}
    >
      <div
        className={`bg-cloudo-panel border ${
          danger ? "border-cloudo-err/30" : "border-cloudo-border"
        } max-w-sm w-full p-10 text-center space-y-8 animate-in zoom-in-95 relative overflow-hidden`}
      >
        <div
          className={`absolute top-0 left-0 w-full h-1 ${
            danger ? "bg-cloudo-err/50" : "bg-cloudo-accent/50"
          }`}
        />

        <div
          className={`w-14 h-14 border flex items-center justify-center mx-auto ${
            danger
              ? "bg-cloudo-err/10 border-cloudo-err/20 text-cloudo-err"
              : "bg-cloudo-accent/10 border-cloudo-accent/20 text-cloudo-accent"
          }`}
        >
          {danger ? (
            <HiOutlineExclamation className="w-7 h-7" />
          ) : (
            <HiOutlineQuestionMarkCircle className="w-7 h-7" />
          )}
        </div>

        <div className="space-y-3">
          <h3 className="text-[11px] font-black text-cloudo-text uppercase tracking-[0.3em]">
            {title}
          </h3>
          <div className="text-[9px] text-cloudo-muted uppercase font-bold leading-relaxed">
            {message}
          </div>
        </div>

        {requireText && (
          <label className="block space-y-2 text-left">
            <span className="text-[9px] text-cloudo-muted uppercase font-bold">
              Type{" "}
              <span className="font-mono text-cloudo-text normal-case">
                {requireText}
              </span>{" "}
              to confirm
            </span>
            <input
              autoFocus
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
              className="w-full bg-cloudo-dark border border-cloudo-border px-3 py-2 text-xs font-mono text-cloudo-text outline-none focus:border-cloudo-accent"
            />
          </label>
        )}

        <div className="flex flex-col gap-3 pt-4">
          <button
            onClick={onConfirm}
            disabled={!ready}
            className={`w-full py-4 text-[10px] font-black uppercase tracking-[0.3em] transition-all disabled:opacity-40 ${
              danger
                ? "bg-cloudo-err text-cloudo-text hover:bg-cloudo-err/90"
                : "bg-cloudo-accent text-cloudo-dark hover:opacity-90"
            }`}
          >
            {confirmLabel}
          </button>
          <button
            onClick={onCancel}
            className="text-[9px] font-black text-cloudo-muted hover:text-cloudo-text uppercase tracking-widest py-2 transition-all"
          >
            Cancel Action
          </button>
        </div>
      </div>
    </div>
  );
}

/** Promise-based replacement for window.confirm: `if (!(await confirm({...}))) return;` */
export function useConfirm() {
  const [opts, setOpts] = useState<ConfirmOptions | null>(null);
  const resolver = useRef<((ok: boolean) => void) | null>(null);

  const confirm = useCallback(
    (o: ConfirmOptions) =>
      new Promise<boolean>((resolve) => {
        resolver.current = resolve;
        setOpts(o);
      }),
    [],
  );
  const settle = (ok: boolean) => {
    resolver.current?.(ok);
    resolver.current = null;
    setOpts(null);
  };
  const dialog = opts ? (
    <ConfirmModal
      {...opts}
      onConfirm={() => settle(true)}
      onCancel={() => settle(false)}
    />
  ) : null;
  return { confirm, dialog };
}
