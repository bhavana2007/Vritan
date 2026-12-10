import { useEffect, useId, useRef } from "react";
import { createPortal } from "react-dom";
import { X } from "lucide-react";

const SIZE_CLASSES = {
  sm: "max-w-sm",
  md: "max-w-md",
  lg: "max-w-lg",
  xl: "max-w-xl",
  "2xl": "max-w-2xl",
  "4xl": "max-w-4xl",
  "5xl": "max-w-5xl",
};

const openModalStack = [];
let bodyOriginalOverflow = "";
let mainOriginalOverflow = "";

function lockBackgroundScroll() {
  if (typeof document === "undefined") return;
  if (openModalStack.length === 1) {
    bodyOriginalOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const mainContent = document.getElementById("patient-main-content");
    if (mainContent) {
      mainOriginalOverflow = mainContent.style.overflow;
      mainContent.style.overflow = "hidden";
    }
  }
}

function unlockBackgroundScroll() {
  if (typeof document === "undefined") return;
  if (openModalStack.length === 0) {
    document.body.style.overflow = bodyOriginalOverflow;
    const mainContent = document.getElementById("patient-main-content");
    if (mainContent) {
      mainContent.style.overflow = mainOriginalOverflow;
    }
  }
}

function getFocusableElements(container) {
  if (!container) return [];
  const selectors = [
    "a[href]",
    "button:not([disabled])",
    "input:not([disabled]):not([type='hidden'])",
    "select:not([disabled])",
    "textarea:not([disabled])",
    "[tabindex]:not([tabindex='-1'])",
  ].join(",");
  return Array.from(container.querySelectorAll(selectors)).filter(
    (el) => el.offsetParent !== null || el === document.activeElement
  );
}

export default function Modal({
  isOpen,
  onClose,
  title,
  subtitle = null,
  headerIcon = null,
  footer = null,
  size = "4xl",
  ariaLabel,
  closeLabel = "Close dialog",
  closeOnBackdrop = true,
  panelClassName = "",
  bodyClassName = "",
  children,
}) {
  const titleId = useId();
  const modalId = useId();
  const dialogRef = useRef(null);
  const previousFocusRef = useRef(null);
  const onCloseRef = useRef(onClose);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!isOpen) return undefined;

    previousFocusRef.current = document.activeElement;
    openModalStack.push(modalId);
    lockBackgroundScroll();

    const raf = window.requestAnimationFrame(() => {
      const dialog = dialogRef.current;
      if (!dialog) return;
      const focusables = getFocusableElements(dialog);
      if (focusables.length > 0) {
        focusables[0].focus();
      } else {
        dialog.focus();
      }
    });

    const handleKeyDown = (event) => {
      const isTopmost = openModalStack[openModalStack.length - 1] === modalId;
      if (!isTopmost) return;

      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        onCloseRef.current?.();
        return;
      }

      if (event.key === "Tab") {
        const dialog = dialogRef.current;
        if (!dialog) return;
        const focusables = getFocusableElements(dialog);
        if (focusables.length === 0) {
          event.preventDefault();
          dialog.focus();
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (event.shiftKey) {
          if (document.activeElement === first || !dialog.contains(document.activeElement)) {
            event.preventDefault();
            last.focus();
          }
        } else if (document.activeElement === last || !dialog.contains(document.activeElement)) {
          event.preventDefault();
          first.focus();
        }
      }
    };

    document.addEventListener("keydown", handleKeyDown, true);

    return () => {
      window.cancelAnimationFrame(raf);
      document.removeEventListener("keydown", handleKeyDown, true);
      const idx = openModalStack.lastIndexOf(modalId);
      if (idx !== -1) openModalStack.splice(idx, 1);
      unlockBackgroundScroll();
      const prev = previousFocusRef.current;
      if (prev && typeof prev.focus === "function" && document.contains(prev)) {
        window.requestAnimationFrame(() => prev.focus());
      }
    };
  }, [isOpen, modalId]);

  if (!isOpen || typeof document === "undefined") return null;

  const sizeClass = SIZE_CLASSES[size] || SIZE_CLASSES["4xl"];

  const modalContent = (
    <div
      className="fixed inset-0 z-[120] flex items-center justify-center bg-slate-900/65 backdrop-blur-[2px] p-3 sm:p-4 md:p-6 overflow-y-auto"
      role="presentation"
      onClick={(e) => {
        if (closeOnBackdrop && e.target === e.currentTarget) {
          onCloseRef.current?.();
        }
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={title ? titleId : undefined}
        aria-label={!title ? ariaLabel : undefined}
        tabIndex={-1}
        onClick={(e) => e.stopPropagation()}
        className={`relative bg-white border border-slate-200 rounded-2xl shadow-2xl w-full ${sizeClass} max-h-[92vh] flex flex-col overflow-hidden outline-none ${panelClassName}`}
      >
        {(title || onClose) && (
          <div className="px-4 sm:px-6 py-4 bg-slate-50 border-b border-slate-200 flex items-start justify-between gap-3 shrink-0">
            <div className="min-w-0">
              {title && (
                <h2 id={titleId} className="text-lg sm:text-xl font-bold text-slate-900 flex items-center gap-2 break-words">
                  {headerIcon}
                  <span>{title}</span>
                </h2>
              )}
              {subtitle && <p className="text-xs text-slate-500 mt-0.5">{subtitle}</p>}
            </div>
            {onClose && (
              <button
                type="button"
                onClick={() => onCloseRef.current?.()}
                className="p-2 rounded-lg text-slate-500 hover:text-slate-800 hover:bg-slate-200/70 focus-visible:outline-2 focus-visible:outline-blue-600 shrink-0"
                aria-label={closeLabel}
              >
                <X className="w-5 h-5" />
              </button>
            )}
          </div>
        )}

        <div className={`p-4 sm:p-6 overflow-y-auto flex-1 ${bodyClassName}`}>{children}</div>

        {footer && (
          <div className="px-4 sm:px-6 py-3.5 bg-slate-50 border-t border-slate-200 shrink-0">
            {footer}
          </div>
        )}
      </div>
    </div>
  );

  return createPortal(modalContent, document.body);
}
