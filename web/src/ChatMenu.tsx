import { useThreadList } from "@openuidev/react-headless";
import { useEffect, useId, useRef, useState } from "react";
import { useMeta } from "./meta";

type Props = { id: string; title: string };
type DialogProps = Props & { onClose: () => void };

/** A modal dialog that is open for as long as it is mounted. */
function useModal() {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => dialog.current?.showModal(), []);
  return dialog;
}

function RenameDialog({ id, title, onClose }: DialogProps) {
  const { act } = useMeta();
  const [name, setName] = useState(title);
  const next = name.trim();
  return (
    <dialog ref={useModal()} className="ks-dialog" aria-label="Rename chat" onClose={onClose}>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!next) return;
          if (next !== title) void act("PATCH", `/api/threads/update/${id}`, { title: next });
          onClose();
        }}
      >
        <h2>Rename chat</h2>
        <input
          className="ks-field"
          autoFocus
          value={name}
          maxLength={200}
          aria-label="Chat name"
          onFocus={(e) => e.target.select()}
          onChange={(e) => setName(e.target.value)}
        />
        <div className="ks-dialog-actions">
          <button type="button" className="ks-button" onClick={onClose}>
            Cancel
          </button>
          <button className="ks-button ks-primary" disabled={!next}>
            Save
          </button>
        </div>
      </form>
    </dialog>
  );
}

function DeleteDialog({ id, title, onClose }: DialogProps) {
  const deleteThread = useThreadList((s) => s.deleteThread);
  return (
    <dialog ref={useModal()} className="ks-dialog" aria-label="Delete chat" onClose={onClose}>
      <h2>Delete this chat?</h2>
      <p>“{title}” and its answers will be removed. This cannot be undone.</p>
      <div className="ks-dialog-actions">
        <button className="ks-button" autoFocus onClick={onClose}>
          Cancel
        </button>
        <button
          className="ks-button ks-destructive"
          onClick={() => {
            deleteThread(id);
            onClose();
          }}
        >
          Delete
        </button>
      </div>
    </dialog>
  );
}

/** The "…" menu of one chat. A popover, so the scrolling chat list cannot clip it. */
export function ChatMenu({ id, title }: Props) {
  const menuId = useId(); // the same chat has a menu in the list and in the header
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const [dialog, setDialog] = useState<"rename" | "delete" | null>(null);

  const place = () => {
    const at = trigger.current?.getBoundingClientRect();
    const panel = menu.current;
    if (!at || !panel) return;
    const { offsetWidth: width, offsetHeight: height } = panel;
    const below = at.bottom + 4;
    panel.style.left = `${Math.max(8, Math.min(at.left, innerWidth - width - 8))}px`;
    panel.style.top = `${below + height > innerHeight - 8 ? at.top - height - 4 : below}px`;
  };
  const choose = (next: "rename" | "delete") => {
    menu.current?.hidePopover();
    setDialog(next);
  };
  const props = { id, title, onClose: () => setDialog(null) };
  return (
    <>
      <button
        ref={trigger}
        className="ks-more"
        popoverTarget={menuId}
        aria-label={`Options for ${title}`}
        title="Options"
      >
        ⋯
      </button>
      <div
        ref={menu}
        id={menuId}
        className="ks-menu"
        popover="auto"
        onToggle={(e) => e.newState === "open" && place()}
      >
        <button onClick={() => choose("rename")}>Rename</button>
        <button className="ks-danger-text" onClick={() => choose("delete")}>
          Delete
        </button>
      </div>
      {dialog === "rename" && <RenameDialog {...props} />}
      {dialog === "delete" && <DeleteDialog {...props} />}
    </>
  );
}
