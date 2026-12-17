/** Сколько страниц в выбранном файле — только чтобы решить, показывать ли «С двух сторон». Точное число считает сервер
 *  (он же решает, когда выбора не было): PDF с упакованными объектами даёт «неизвестно» (null), и флажок тогда виден. */
export function pdfPageCount(bytes: Uint8Array): number | null {
  let text = "";
  for (let at = 0; at < bytes.length; at += 32768) text += String.fromCharCode(...bytes.subarray(at, at + 32768));
  let counted = 0;
  for (const dict of text.matchAll(/<<[^<>]*?\/Type\s*\/Pages\b[^<>]*>>/g)) {
    const count = /\/Count\s+(\d+)/.exec(dict[0]);
    if (count) counted = Math.max(counted, Number(count[1]));
  }
  if (counted > 0) return counted;
  const leaves = text.match(/\/Type\s*\/Page(?![A-Za-z])/g)?.length ?? 0;
  return leaves > 0 ? leaves : null;
}

export async function filePageCount(file: File): Promise<number | null> {
  if (file.type.startsWith("image/") || /\.(jpe?g|png)$/i.test(file.name)) return 1;
  try { return pdfPageCount(new Uint8Array(await file.arrayBuffer())); } catch { return null; }
}
