import { useCallback, useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Info } from "lucide-react";

const TOOLTIP_EVENT = "vritan-nav-tooltip-open";

export default function NavItemTooltip({
  title,
  description,
  children,
  showInfoButton = true,
}) {
  const [open, setOpen] = useState(false);
  const [coords, setCoords] = useState({ top: 0, left: 0, width: 272 });
  const wrapperRef = useRef(null);
  const pinnedRef = useRef(false);
  const tooltipId = useId();

  const updatePosition = useCallback(() => {
    const el = wrapperRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const width = Math.min(280, vw - 24);

    // Place to the right of the sidebar item on desktop; below/within viewport on narrow screens
    const fitsRight = rect.right + 12 + width <= vw - 12;
    const left = fitsRight
      ? rect.right + 12
      : Math.max(12, Math.min(rect.left + 12, vw - width - 12));
    const top = fitsRight
      ? Math.max(56, Math.min(rect.top, vh - 140))
      : Math.min(rect.bottom + 6, vh - 140);

    setCoords({ top, left, width });
  }, []);

  const show = useCallback(() => {
    updatePosition();
    setOpen(true);
    window.dispatchEvent(new CustomEvent(TOOLTIP_EVENT, { detail: tooltipId }));
  }, [updatePosition, tooltipId]);

  const hide = useCallback(() => {
    pinnedRef.current = false;
    setOpen(false);
  }, []);

  useEffect(() => {
    const handleOtherOpen = (event) => {
      if (event.detail !== tooltipId) {
        pinnedRef.current = false;
        setOpen(false);
      }
    };
    window.addEventListener(TOOLTIP_EVENT, handleOtherOpen);
    return () => window.removeEventListener(TOOLTIP_EVENT, handleOtherOpen);
  }, [tooltipId]);

  useEffect(() => {
    if (!open) return undefined;
    const handleOutside = (event) => {
      if (wrapperRef.current && !wrapperRef.current.contains(event.target)) {
        hide();
      }
    };
    const handleScrollOrResize = () => updatePosition();
    document.addEventListener("pointerdown", handleOutside);
    window.addEventListener("scroll", handleScrollOrResize, true);
    window.addEventListener("resize", handleScrollOrResize);
    return () => {
      document.removeEventListener("pointerdown", handleOutside);
      window.removeEventListener("scroll", handleScrollOrResize, true);
      window.removeEventListener("resize", handleScrollOrResize);
    };
  }, [open, updatePosition, hide]);

  if (!description) {
    return children;
  }

  return (
    <div
      ref={wrapperRef}
      className="group/nav relative flex items-center gap-1"
      onMouseEnter={show}
      onMouseLeave={() => {
        if (!pinnedRef.current) hide();
      }}
      onFocus={show}
      onBlur={(e) => {
        if (!wrapperRef.current?.contains(e.relatedTarget)) {
          hide();
        }
      }}
    >
      <div className="min-w-0 flex-1" aria-describedby={open ? tooltipId : undefined}>
        {children}
      </div>

      {showInfoButton && (
        <button
          type="button"
          aria-label={`About ${title}`}
          aria-expanded={open}
          onClick={(e) => {
            e.preventDefault();
            e.stopPropagation();
            if (open && pinnedRef.current) {
              hide();
            } else {
              pinnedRef.current = true;
              show();
            }
          }}
          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-slate-400 transition hover:bg-blue-50 hover:text-blue-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 lg:opacity-0 lg:group-hover/nav:opacity-100 lg:focus-visible:opacity-100"
        >
          <Info className="h-3.5 w-3.5" />
        </button>
      )}

      {open &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            id={tooltipId}
            role="tooltip"
            style={{
              top: `${coords.top}px`,
              left: `${coords.left}px`,
              width: `${coords.width}px`,
            }}
            className="pointer-events-none fixed z-[200] rounded-xl border border-slate-200 bg-white p-3.5 text-left shadow-xl ring-1 ring-slate-900/5 transition-all duration-150"
          >
            <div className="mb-1 flex items-center gap-2">
              <span className="h-2 w-2 rounded-full bg-blue-700" aria-hidden="true" />
              <p className="text-xs font-bold text-slate-900">{title}</p>
            </div>
            <p className="text-xs leading-relaxed text-slate-600">{description}</p>
          </div>,
          document.body
        )}
    </div>
  );
}
