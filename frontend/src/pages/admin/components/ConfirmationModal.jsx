import React from "react";
import Modal from "../../../components/ui/Modal";

export function ConfirmationModal({
  isOpen,
  title,
  message,
  onConfirm,
  onCancel,
  confirmText = "Confirm",
  cancelText = "Cancel",
  isProcessing = false,
}) {
  return (
    <Modal
      isOpen={Boolean(isOpen)}
      onClose={() => {
        if (!isProcessing) onCancel?.();
      }}
      title={title}
      size="md"
      closeLabel={cancelText}
      footer={
        <div className="flex items-center justify-end gap-2.5">
          <button
            type="button"
            onClick={onCancel}
            disabled={isProcessing}
            className="px-4 py-2 border border-slate-200 text-xs font-bold text-slate-600 rounded-xl hover:bg-slate-50 transition-colors"
          >
            {cancelText}
          </button>
          <button
            type="button"
            onClick={onConfirm}
            disabled={isProcessing}
            className="px-4 py-2 bg-emerald-600 hover:bg-emerald-700 disabled:bg-emerald-400 text-white text-xs font-bold rounded-xl shadow-sm transition-colors"
          >
            {isProcessing ? "Processing..." : confirmText}
          </button>
        </div>
      }
    >
      <p className="text-xs text-slate-600 font-medium leading-relaxed">{message}</p>
    </Modal>
  );
}
