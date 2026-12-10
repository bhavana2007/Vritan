import Modal from "./ui/Modal";

function SecureFileViewer({ file, onClose }) {
  if (!file) return null;

  const isPdf =
    file.mimeType === "application/pdf" ||
    file.filename.toLowerCase().endsWith(".pdf");
  const isImage = file.mimeType.startsWith("image/");

  return (
    <Modal
      isOpen={Boolean(file)}
      onClose={onClose}
      title={file.filename}
      subtitle="Secure medical file viewer"
      size="4xl"
      closeLabel="Close file viewer"
      footer={
        <div className="flex justify-end gap-2">
          <a href={file.url} download={file.filename} className="med-button-secondary text-center">
            Download
          </a>
          <button type="button" onClick={onClose} className="med-button-danger">
            Close
          </button>
        </div>
      }
    >
      <div className="bg-slate-50 rounded-xl p-2 sm:p-4">
        {isPdf ? (
          <iframe
            title={file.filename}
            src={file.url}
            className="h-full min-h-[70vh] w-full rounded-lg border border-slate-200 bg-white"
          />
        ) : null}
        {isImage ? (
          <img
            src={file.url}
            alt={file.filename}
            className="mx-auto max-h-[72vh] max-w-full rounded-xl object-contain"
          />
        ) : null}
        {!isPdf && !isImage ? (
          <div className="med-alert med-alert-info">
            Preview is not available for this file type. Use Download to open it.
          </div>
        ) : null}
      </div>
    </Modal>
  );
}

export default SecureFileViewer;
