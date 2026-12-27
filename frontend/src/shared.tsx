import { useState, useEffect, type ReactNode, type FormEvent } from "react";
import { Dialog, Button, Spinner } from "@radix-ui/themes";
import { api } from "./api";

export function useRows<T>(url: string) {
  const [items, setItems] = useState<T[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    api<T[]>(url)
      .then((data) => {
        if (active) setItems(data);
      })
      .catch((e) => {
        if (active) setError(e.message);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [url]);
  return {
    items,
    setItems,
    state: loading ? (
      <Spinner mt="5" />
    ) : error ? (
      <div role="alert">{error}</div>
    ) : null,
  };
}

export function Modal({
  title,
  action,
  submit,
  close,
  disabled = false,
  children,
}: {
  title: string;
  action: string;
  submit: (data: FormData) => Promise<void>;
  close: () => void;
  disabled?: boolean;
  children: ReactNode;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function handle(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy || disabled) return;
    setBusy(true);
    setError("");
    try {
      await submit(new FormData(e.currentTarget));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog.Root
      open
      onOpenChange={(o) => {
        if (!o && !busy) close();
      }}
    >
      <Dialog.Content maxWidth="460px" aria-describedby={undefined}>
        <Dialog.Title>{title}</Dialog.Title>
        <form onSubmit={handle}>
          {children}
          {error && <div role="alert">{error}</div>}
          <div className="actions">
            <Button
              variant="soft"
              color="gray"
              disabled={busy}
              type="button"
              onClick={close}
            >
              取消
            </Button>
            <Button disabled={disabled} loading={busy}>
              {action}
            </Button>
          </div>
        </form>
      </Dialog.Content>
    </Dialog.Root>
  );
}
