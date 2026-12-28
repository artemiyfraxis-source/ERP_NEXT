import { useEffect, useState } from "react";

// Отдельно от оболочки листа ЭТК: ширину спрашивают и очередь заданий, листа у них нет.

/** Уже ли окно браузера порога: на узком оглавление — выпадающий список, чтобы документ держал ширину. */
export function useNarrow(px: number): boolean {
  const query = `(max-width: ${px - 1}px)`;
  const read = () => typeof window.matchMedia === "function" && window.matchMedia(query).matches;
  const [narrow, setNarrow] = useState(read);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const media = window.matchMedia(query);
    const change = () => setNarrow(media.matches);
    change();
    media.addEventListener?.("change", change);
    return () => media.removeEventListener?.("change", change);
  }, [query]);
  return narrow;
}
