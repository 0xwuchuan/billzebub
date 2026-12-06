export function DueUndoToast({
  message,
  onUndo,
}: {
  message: string;
  onUndo: () => void;
}) {
  return (
    <div className="toast due-undo-toast" role="status">
      {message}{" "}
      <button className="toast-undo" type="button" onClick={onUndo}>
        Undo
      </button>
      <span className="due-undo-timer" aria-hidden="true" />
    </div>
  );
}
