import { ReactNode, useSyncExternalStore } from "react";

/** One value that the window follows. */
export function create<T>(first: T) {
  let value = first;
  const all = new Set<() => void>();
  return {
    get: () => value,
    set(next: T) {
      value = next;
      all.forEach((f) => f());
    },
    use: () => useSyncExternalStore((f) => (all.add(f), () => void all.delete(f)), () => value),
  };
}

export interface Question {
  title: string;
  body?: ReactNode;
  yes: string;
  danger?: boolean;
}

export const asked = create<{ q: Question; answer: (ok: boolean) => void } | null>(null);

/** Ask before something big. True: go on. */
export function askFirst(q: Question): Promise<boolean> {
  asked.get()?.answer(false);
  return new Promise((answer) => asked.set({ q, answer }));
}
