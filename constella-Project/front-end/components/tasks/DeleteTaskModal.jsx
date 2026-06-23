"use client";

import { X } from "lucide-react";

export default function DeleteTaskModal({
  open,
  task,
  isDeleting = false,
  error = "",
  onCancel,
  onConfirm,
}) {
  if (!open) return null;

  return (
    <div className="task-editor-backdrop" onClick={onCancel}>
      <div
        className="task-delete-modal ws-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby="delete-task-title"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="task-editor-head">
          <div className="task-editor-head-copy">
            <p className="ws-kicker">Tasks</p>
            <h2 id="delete-task-title">Delete task?</h2>
            <p className="ws-subtitle">
              “{task?.title || "This task"}” will be removed from project “{task?.projectName || "Project"}”.
            </p>
          </div>
          <button
            type="button"
            className="ws-modal-close task-editor-close"
            onClick={onCancel}
            disabled={isDeleting}
            aria-label="Close delete confirmation"
          >
            <X size={16} />
          </button>
        </div>
        <div className="task-delete-body">
          <p>This action cannot be undone.</p>
          {error ? <div className="task-editor-error-banner">{error}</div> : null}
        </div>
        <div className="task-editor-actions">
          <button
            type="button"
            className="ws-btn ws-btn-ghost task-editor-action-btn"
            onClick={onCancel}
            disabled={isDeleting}
          >
            Cancel
          </button>
          <button
            type="button"
            className="ws-btn ws-btn-danger task-editor-action-btn task-editor-action-btn-primary"
            onClick={onConfirm}
            disabled={isDeleting}
          >
            {isDeleting ? "Deleting..." : "Delete Task"}
          </button>
        </div>
      </div>
    </div>
  );
}
