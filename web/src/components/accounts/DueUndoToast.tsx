export function DueUndoToast({
  message,
  onUndo,
}: {
  message: string;
  onUndo?: () => void;
}) {
  return (
    <div className="toast due-undo-toast" role="status">
      {message}
      {onUndo !== undefined ? (
        <>
          {" "}
          <button className="toast-undo" type="button" onClick={onUndo}>
            Undo
          </button>
        </>
      ) : null}
      {onUndo !== undefined ? (
        <span className="due-undo-timer" aria-hidden="true" />
      ) : null}
    </div>
  );
}
