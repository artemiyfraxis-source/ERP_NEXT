import { useRef, useState, type ReactNode } from "react";
import { SCAN_PAUSE_MS, ScanReader } from "./scanKeys";

/** Клавиша, за которой стоит слово человека: «снято с кабелей» сервер проверить не может. Поэтому её нажимает только рука: Enter, Tab и пробел,
 *  которыми кончается скан, — не нажатие, даже когда фокус остался на ней; сама после нажатия фокус отпускает, и удержанная клавиша её не
 *  повторяет. Enter и пробел без набора перед ними работают как всегда. */
export function HandKey({ className, disabled, onPress, children }: { className: string; disabled: boolean; onPress: () => void; children: ReactNode }) {
  const [keys] = useState(() => new ScanReader());
  const scanned = useRef(false);
  return <button type="button" className={className} disabled={disabled}
    onKeyDown={(event) => {
      const key = keys.read(event.nativeEvent);
      scanned.current = Boolean(key?.end && (key.typed || key.sinceEnd <= SCAN_PAUSE_MS));
      if (scanned.current) keys.take(event.nativeEvent);
      if (scanned.current || event.repeat) event.preventDefault();
    }}
    onKeyUp={(event) => { if (event.key === " " && scanned.current) event.preventDefault(); }}   // пробел нажимает кнопку, когда его отпускают
    onClick={(event) => { event.currentTarget.blur(); onPress(); }}>{children}</button>;
}
